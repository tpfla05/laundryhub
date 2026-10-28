#include "detect.h"
#include "shared.h"
#include "events.h"
#include "ringbuf.h"
#include "sensor.h"
#include "spectral.h"
#include "tx.h"
#include <math.h>
#include <algorithm>

uint32_t computeUsMax = 0, ovfBlocks = 0;

// 판정
float    fsEst = FS_DEFAULT;
static uint32_t lastBlockT0 = 0;
float    baseRms = 0;                 // 기준선 (g)
static float idleHist[BASE_WIN_S];
int      idleN = 0;
static int idlePos = 0, sinceBase = 0;
static float smoothBuf[SMOOTH_S];
static int   smoothN = 0, smoothPos = 0;
static int   aboveCnt = 0;
static uint8_t spinRing[SPIN_WIN]; static int spinN = 0, spinPos = 0;
static uint8_t h60Ring[H60_WIN];   static int h60N = 0, h60Pos = 0;
static bool  spinSeen = false;
static int   lowSec = 0, quietSec = 0;
static uint32_t activeSinceMs = 0;
static float lastRms = 0, lastSm = 0, lastSpinProm = 0, lastH60Prom = 0;

// 1초 rms 기록 (생존 신호로 보냄 → 놓친 시작·대기 진동 확인용). 칸 번호 = 묶음 seq % RMS_HIST_N
uint16_t rmsHistRing[RMS_HIST_N];     // 단위 0.00001g (0.01mg), 최대 0.655g
volatile uint32_t hbFromSeq = 1;      // 다음 생존 신호에 넣을 첫 묶음
static int16_t prevBlk[REC_N * 3];
bool     havePrev = false;

// ---------------- 판정
static void updateBaseline() {
  if (idleN < 10) return;
  static float tmp[BASE_WIN_S];
  memcpy(tmp, idleHist, sizeof(float) * idleN);
  int k = (int)(idleN * BASE_PCT);
  std::nth_element(tmp, tmp + k, tmp + idleN);
  baseRms = tmp[k];
}
static float ringFrac(const uint8_t* r, int n, int cap, int pos, int lastK) {   // 최근 lastK개 비율
  if (n == 0) return 0;
  int k = std::min(n, lastK), s = 0;
  for (int i = 1; i <= k; i++) s += r[(pos - i + cap) % cap];
  return (float)s / k;
}

void goActive(uint8_t reason) {
  portENTER_CRITICAL(&mux);
  uint32_t oldest = oldestSeqLocked();
  uint32_t first = (wrSeq > PRE_S) ? wrSeq - PRE_S + 1 : 1;
  if (first < oldest) first = oldest;
  if (first <= lastSentSeq) first = lastSentSeq + 1;   // 앞 사이클 끝에 이미 보낸 부분은 건너뜀
  bool draining = sendSeq != 0;
  if (!draining) sendSeq = first;       // 아직 앞 사이클을 보내는 중이면 거기서 이어감
  state = ST_ACTIVE;
  uint32_t seqNow = wrSeq;
  portEXIT_CRITICAL(&mux);
  activeSinceMs = millis();
  cycles++;
  spinSeen = false; lowSec = 0; quietSec = 0; aboveCnt = 0;
  spinN = 0; spinPos = 0;               // 대기 때 쌓인 탈수 이력은 버림 (시작 후 2분치부터 새로 판단)
  // 첫 전송은 5분 뒤 (앞 사이클을 보내는 중이면 그 일정 유지)
  if (!draining && txState == TX_OFF) nextSendAt = millis() + SEND_INTERVAL_MS;
  pushEvent(EV_START, reason, seqNow);
}

void goIdle(uint8_t reason) {
  portENTER_CRITICAL(&mux);
  state = ST_IDLE;
  sendEnd = wrSeq;
  uint32_t seqNow = wrSeq;
  portEXIT_CRITICAL(&mux);
  aboveCnt = 0; h60N = 0; h60Pos = 0;
  if (txState == TX_OFF) nextSendAt = millis();   // 남은 것 바로 전송
  pushEvent(EV_END, reason, seqNow);
}

// 1초 묶음 하나 처리: 플래시 기록 → rms → (2초마다) 주파수 → 판정
void processBlock() {
  if (!readyFlag) return;
  uint32_t c0 = micros();
  int16_t* x = readyXYZ;
  uint32_t t0 = readyT0, t1 = readyT1;
  uint16_t ovf = readyOvf;
  uint8_t flags = readyFlags;
  if (ovf) ovfBlocks++;

  ringWrite(x, t0, t1, ovf, flags);

  // 샘플링 실측 (묶음 시작 간격)
  if (lastBlockT0) {
    uint32_t d = t0 - lastBlockT0;
    if (d > 900 && d < 1200) fsEst = 0.98f * fsEst + 0.02f * (REC_N * 1000.0f / d);
  }
  lastBlockT0 = t0;

  // rms (축별 평균 뺀 3축 크기, g)
  double mx = 0, my = 0, mz = 0;
  for (int i = 0; i < REC_N; i++) { mx += x[3 * i]; my += x[3 * i + 1]; mz += x[3 * i + 2]; }
  mx /= REC_N; my /= REC_N; mz /= REC_N;
  double ss = 0;
  for (int i = 0; i < REC_N; i++) {
    double dx = x[3 * i] - mx, dy = x[3 * i + 1] - my, dz = x[3 * i + 2] - mz;
    ss += dx * dx + dy * dy + dz * dz;
  }
  float rms = sqrtf(ss / REC_N) * G_PER_LSB;
  lastRms = rms;
  rmsHistRing[wrSeq % RMS_HIST_N] = (uint16_t)std::min(65535.0f, rms * 100000.0f);   // wrSeq = 방금 기록한 묶음
  smoothBuf[smoothPos] = rms; smoothPos = (smoothPos + 1) % SMOOTH_S;
  if (smoothN < SMOOTH_S) smoothN++;
  float sm = 0; for (int i = 0; i < smoothN; i++) sm += smoothBuf[i]; sm /= smoothN;
  lastSm = sm;

  // 2초 창 (겹치지 않게 묶음 2개씩)
  if (!havePrev) {
    memcpy(prevBlk, x, sizeof(prevBlk));
    havePrev = true;
  } else {
    float sp, hp;
    spectral(prevBlk, x, fsEst, sp, hp);
    lastSpinProm = sp; lastH60Prom = hp;
    spinRing[spinPos] = sp > SPIN_PROM; spinPos = (spinPos + 1) % SPIN_WIN; if (spinN < SPIN_WIN) spinN++;
    h60Ring[h60Pos] = hp > H60_PROM;    h60Pos = (h60Pos + 1) % H60_WIN;   if (h60N < H60_WIN) h60N++;
    havePrev = false;
  }
  readyFlag = false;   // 여기부터는 다음 묶음을 받아도 됨

  if (state == ST_IDLE) {
    idleHist[idlePos] = rms; idlePos = (idlePos + 1) % BASE_WIN_S;
    if (idleN < BASE_WIN_S) idleN++;
    if (++sinceBase >= 30 || baseRms == 0) { sinceBase = 0; updateBaseline(); }
    bool rmsReady = idleN >= BASE_MIN_S && baseRms > 0;
    aboveCnt = (rmsReady && sm >= baseRms * TRIG_RATIO) ? aboveCnt + 1 : 0;
    bool h60ok = h60N == H60_WIN && ringFrac(h60Ring, h60N, H60_WIN, h60Pos, H60_WIN) >= H60_FRAC;
    if (aboveCnt >= TRIG_HOLD_S) goActive(1);
    else if (h60ok) goActive(2);
  } else {
    uint32_t actS = (millis() - activeSinceMs) / 1000;
    bool full = actS >= SPIN_MIN_ACTIVE_S && spinN == SPIN_WIN && ringFrac(spinRing, spinN, SPIN_WIN, spinPos, SPIN_WIN) >= SPIN_FRAC;
    if (full) {
      if (!spinSeen) { portENTER_CRITICAL(&mux); uint32_t s = wrSeq; portEXIT_CRITICAL(&mux); pushEvent(EV_SPIN, 0, s); }
      spinSeen = true; lowSec = 0;
    } else if (spinSeen) {
      lowSec = (ringFrac(spinRing, spinN, SPIN_WIN, spinPos, SPIN_RECENT) < SPIN_LOW) ? lowSec + 1 : 0;
    }
    quietSec = (baseRms > 0 && sm < baseRms * TRIG_RATIO) ? quietSec + 1 : 0;
    if (USE_END1 && spinSeen && lowSec >= END1_S && actS >= END1_MIN_ACTIVE_S) goIdle(1);
    else if (quietSec >= END2_S) goIdle(2);
    else if (millis() - activeSinceMs >= END3_MS) goIdle(3);
  }

  uint32_t cu = micros() - c0;
  if (cu > computeUsMax) computeUsMax = cu;

#if LOG_STATUS_S > 0
  static int logCnt = 0;
  if (++logCnt >= LOG_STATUS_S) {
    logCnt = 0;
    Serial.printf("[%s] rms=%.4fg 기준선=%.4fg 비율=%.2f | 60Hz %.0f배 (30초중 %.0f%%) | 13.5Hz %.0f배 (2분중 %.0f%%)%s | 미전송 %lu\n",
                  state == ST_IDLE ? "대기" : "동작", sm, baseRms, baseRms > 0 ? sm / baseRms : 0,
                  lastH60Prom, ringFrac(h60Ring, h60N, H60_WIN, h60Pos, H60_WIN) * 100,
                  lastSpinProm, ringFrac(spinRing, spinN, SPIN_WIN, spinPos, SPIN_WIN) * 100,
                  spinSeen ? " 탈수판정됨" : "", (unsigned long)pendingCount());
  }
#endif
}
