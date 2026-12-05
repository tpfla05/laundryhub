#include "feat.h"
#include "shared.h"
#include "ringbuf.h"
#include <esp_partition.h>
#include <algorithm>

bool     featReady = false;
uint32_t featDropSec = 0, featDropTen = 0, featDropMin = 0, featBusyTen = 0, featBusyMin = 0, featFailMin = 0;
uint32_t featMinMsMax = 0, featTenMsMax = 0, featAllocFail = 0;

// ---------------- 대기열 (넣기: 메인 루프·특징 태스크, 빼기: 전송 태스크. mux로 보호)
static FeatSec qSec[FEAT_SEC_N]; static volatile int sHead = 0, sCount = 0;
static FeatTen qTen[FEAT_TEN_N]; static volatile int tHead = 0, tCount = 0;
static FeatMin qMin[FEAT_MIN_N]; static volatile int mHead = 0, mCount = 0;

template <typename T>
static bool qPush(T* q, int cap, volatile int& head, volatile int& count, const T& v) {
  bool ok;
  portENTER_CRITICAL(&mux);
  ok = count < cap;
  if (ok) { q[(head + count) % cap] = v; count++; }
  portEXIT_CRITICAL(&mux);
  return ok;
}

uint32_t featPending() {
  portENTER_CRITICAL(&mux);
  uint32_t n = sCount + tCount + mCount;
  portEXIT_CRITICAL(&mux);
  return n;
}

// ---------------- 계산
// 메모리: 창 관리(약 6KB)는 부팅 때 heap에. 계산 작업 공간(약 33KB)은 계산할 때만 잡고 바로 풀어 줌
// featLock: 전송 세션(HTTPS 연결이 메모리를 많이 씀)과 10초·1분 계산이 겹치지 않게 함
static FmPipe*   fmPipe = nullptr;    // 메인 루프 전용
static FmScratch scratch;             // 특징 태스크 전용
static SemaphoreHandle_t featLock = nullptr;
static FmTenJob  tenJob;              // 메인 루프 → 특징 태스크 (한 칸). 10초 창 원본도 플래시 링버퍼에서 다시 읽음
static FmMinJob minJob;
static volatile bool tenFull = false, minFull = false;
static TaskHandle_t featTask = nullptr;

// 1분 창 원본: 플래시 링버퍼에서 묶음을 읽음 (마지막으로 읽은 묶음 하나는 기억)
struct FlashSrc { uint32_t firstSeq; uint32_t cachedSeq; bool bad; uint8_t rec[REC_SIZE]; };
static FlashSrc src;
static void fetchFlash(void* ctx, int start, int count, int16_t* dst) {
  FlashSrc* s = (FlashSrc*)ctx;
  for (int i = 0; i < count; i++) {
    int idx = start + i;
    uint32_t seq = s->firstSeq + idx / REC_N;
    if (seq != s->cachedSeq) {
      if (esp_partition_read(rawPart, recAddr(seq), s->rec, REC_SIZE) != ESP_OK || ((RecHdr*)s->rec)->seq != seq) {
        s->bad = true;
        memset(s->rec + REC_HDR, 0, REC_N * 6);
      }
      s->cachedSeq = seq;
    }
    memcpy(dst + 3 * i, s->rec + REC_HDR + 6 * (idx % REC_N), 6);
  }
}
// 중력용 10초 창 (메인 루프에서 읽음 — 특징 태스크와 다른 캐시)
static FlashSrc medSrc;
static void fetchMed(void* ctx, uint32_t firstSeq, int start, int count, int16_t* dst) {
  FlashSrc* s = (FlashSrc*)ctx;
  if (s->firstSeq != firstSeq) { s->firstSeq = firstSeq; s->cachedSeq = 0; }
  fetchFlash(s, start, count, dst);
}

void featLockTake() { if (featLock) xSemaphoreTake(featLock, portMAX_DELAY); }
void featLockGive() { if (featLock) xSemaphoreGive(featLock); }

static void featTaskFn(void*) {
  for (;;) {
    ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    if (!tenFull && !minFull) continue;
    featLockTake();                       // 전송 세션 중이면 끝날 때까지 기다림
    if (!fmScratchAlloc(scratch)) {       // 메모리를 못 잡으면 이번 작업은 버림
      if (tenFull) { tenFull = false; featDropTen++; }
      if (minFull) { minFull = false; featFailMin++; }
      featAllocFail++;
      featLockGive();
      continue;
    }
    if (tenFull) {
      uint32_t c0 = millis();
      FeatTen r = {tenJob.firstSeq, tenJob.t0, tenJob.fs, 0, 0};
      src.firstSeq = tenJob.firstSeq; src.cachedSeq = 0; src.bad = false;
      bool ok = fmTen(fetchFlash, &src, FM_TEN_BLOCKS * FM_BLOCK_N, tenJob.fs, &r.spin, &r.rinse, scratch) && !src.bad;
      tenFull = false;
      if (ok && !qPush(qTen, FEAT_TEN_N, tHead, tCount, r)) featDropTen++;
      featTenMsMax = std::max(featTenMsMax, millis() - c0);
    }
    if (minFull) {
      uint32_t c0 = millis();
      FeatMin r;
      r.seq = minJob.firstSeq; r.t0 = minJob.t0; r.fs = minJob.fs;
      src.firstSeq = minJob.firstSeq; src.cachedSeq = 0; src.bad = false;
      bool ok = fmMinute(fetchFlash, &src, FM_MIN_BLOCKS * FM_BLOCK_N, minJob.fs, r.v, scratch) && !src.bad;
      minFull = false;
      if (!ok) featFailMin++;
      else if (!qPush(qMin, FEAT_MIN_N, mHead, mCount, r)) featDropMin++;
      featMinMsMax = std::max(featMinMsMax, millis() - c0);
    }
    fmScratchFree(scratch);
    featLockGive();
    if (tenFull || minFull) xTaskNotifyGive(featTask);   // 계산하는 동안 새 작업이 들어왔으면 이어서
  }
}

void featInit() {
  fmPipe = (FmPipe*)malloc(sizeof(FmPipe));
  if (!fmPipe) { Serial.println("[특징] 메모리를 못 잡음 - 특징값 꺼짐 (원본만 보냄)"); return; }
  medSrc.firstSeq = 0; medSrc.cachedSeq = 0;
  fmPipe->medFetch = fetchMed;
  fmPipe->medCtx = &medSrc;
  fmPipe->reset();
  featLock = xSemaphoreCreateMutex();
  featReady = featLock != nullptr;
  if (!featReady) { Serial.println("[특징] 잠금을 못 만듦 - 10초·1분 특징 꺼짐 (1초만 보냄)"); return; }
  xTaskCreatePinnedToCore(featTaskFn, "feat", 6144, nullptr, 1, &featTask, 0);
  Serial.printf("[특징] 준비됨 (남은 메모리 %lu)\n", (unsigned long)ESP.getFreeHeap());
}

void featOnBlock(uint32_t seq, uint32_t t0, const int16_t* xyz) {
  if (!fmPipe || t0 < FEAT_WARMUP_MS) return;   // 부팅 후 30초는 건너뜀
  FeatSec r = {seq, t0, 0, 0};
  bool tenFree = featReady && !tenFull, minFree = featReady && !minFull;
  static FmMinJob mj;
  int jobs = fmPipe->push(seq, t0, xyz, &r.rms, &r.peak, tenFree ? &tenJob : nullptr, &mj);
  if (!qPush(qSec, FEAT_SEC_N, sHead, sCount, r)) featDropSec++;
  bool notify = false;
  __sync_synchronize();                // 작업 내용을 다 쓴 뒤에 표시를 켬 (다른 코어가 읽음)
  if (jobs & FM_JOB_TEN) { tenFull = true; notify = true; }
  else if (featReady && !tenFree && seq % FM_TEN_BLOCKS == 0) featBusyTen++;
  if (jobs & FM_JOB_MIN) {
    if (minFree) { minJob = mj; __sync_synchronize(); minFull = true; notify = true; }
    else featBusyMin++;
  }
  if (notify && featTask) xTaskNotifyGive(featTask);
}

// ---------------- 전송
void featSnapshot(FeatCtx& c) {
  portENTER_CRITICAL(&mux);
  c.nSec = std::min<int>((int)sCount, FEAT_POST_SEC);
  c.nTen = std::min<int>((int)tCount, FEAT_POST_TEN);
  c.nMin = std::min<int>((int)mCount, FEAT_POST_MIN);
  portEXIT_CRITICAL(&mux);
  c.nowMs = millis();
  uint32_t d[6] = {featDropSec, featDropTen, featDropMin, featBusyTen, featBusyMin, featFailMin};
  memcpy(c.drop, d, sizeof(d));
  c.msMax[0] = featTenMsMax; c.msMax[1] = featMinMsMax;
}

void featAck(const FeatCtx& c) {
  portENTER_CRITICAL(&mux);
  sHead = (sHead + c.nSec) % FEAT_SEC_N; sCount -= c.nSec;
  tHead = (tHead + c.nTen) % FEAT_TEN_N; tCount -= c.nTen;
  mHead = (mHead + c.nMin) % FEAT_MIN_N; mCount -= c.nMin;
  portEXIT_CRITICAL(&mux);
}

// 숫자는 %.7g (float 정밀도). 보내는 동안 대기열 앞부분은 바뀌지 않음 (넣기는 뒤에만, 빼기는 featAck에서만)
void emitFeat(Out& o, void* p) {
  FeatCtx* c = (FeatCtx*)p;
  char t[256];
  int k = snprintf(t, sizeof(t),
                   "{\"device\":\"%s\",\"fw\":\"%s\",\"boot_id\":\"%08lX\",\"now_ms\":%lu,"
                   "\"drop\":[%lu,%lu,%lu,%lu,%lu,%lu],\"ms_max\":[%lu,%lu],\"sec\":[",
                   DEVICE_NAME, FW_VERSION, (unsigned long)bootId, (unsigned long)c->nowMs,
                   (unsigned long)c->drop[0], (unsigned long)c->drop[1], (unsigned long)c->drop[2],
                   (unsigned long)c->drop[3], (unsigned long)c->drop[4], (unsigned long)c->drop[5],
                   (unsigned long)c->msMax[0], (unsigned long)c->msMax[1]);
  o.put(t, k);
  for (int i = 0; i < c->nSec; i++) {
    const FeatSec& r = qSec[(sHead + i) % FEAT_SEC_N];
    k = snprintf(t, sizeof(t), "%s[%lu,%lu,%.7g,%.7g]", i ? "," : "", (unsigned long)r.seq, (unsigned long)r.t0, r.rms, r.peak);
    o.put(t, k);
  }
  o.put("],\"ten\":[", 9);
  for (int i = 0; i < c->nTen; i++) {
    const FeatTen& r = qTen[(tHead + i) % FEAT_TEN_N];
    k = snprintf(t, sizeof(t), "%s[%lu,%lu,%.7g,%.7g,%.7g]", i ? "," : "", (unsigned long)r.seq, (unsigned long)r.t0,
                 r.fs, r.spin, r.rinse);
    o.put(t, k);
  }
  o.put("],\"min\":[", 9);
  for (int i = 0; i < c->nMin; i++) {
    const FeatMin& r = qMin[(mHead + i) % FEAT_MIN_N];
    k = snprintf(t, sizeof(t), "%s[%lu,%lu,%.7g", i ? "," : "", (unsigned long)r.seq, (unsigned long)r.t0, r.fs);
    o.put(t, k);
    for (int j = 0; j < FM_N_MINUTE; j++) { k = snprintf(t, sizeof(t), ",%.7g", r.v[j]); o.put(t, k); }
    o.put("]", 1);
  }
  o.put("]}", 2);
}
