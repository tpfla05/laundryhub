/*
  런드리허브 — 진동 센서 펌웨어 lh-5.1 (데이터 수집 단계, 원본 전송)

  lh-4.0과 달라진 점
    - 1초 요약값 대신 원본(200샘플 x,y,z)을 바이너리로 보냄 → server.py v6 /raw
    - 원본은 플래시 링버퍼(partitions.csv의 rawbuf, 약 30분치)에 계속 기록
    - 세탁기가 동작할 때만 전송 (시작 직전 2분 포함). 대기 중엔 생존 신호만
    - 시작/종료는 ESP가 판단 (아래 '판정 규칙', 2026-10-26 기존 6사이클 시뮬레이션으로 정한 값)

  동작 (lh-4.0과 같은 뼈대)
    메인 루프(코어 1): 깨어남 → FIFO 비우기 → 1초 묶음이 차면 플래시 기록 + 판정 → 전송 일정 → 라이트슬립
    전송 태스크(코어 0): WiFi 연결 이후의 TLS + POST만 맡음
    라이트슬립은 WiFi가 꺼져 있을 때 항상 (대기 중, 그리고 동작 중 전송과 전송 사이)

  판정 규칙
    기준선 = 대기 중 최근 15분 1초 rms의 하위 20%
    시작 : 5초 평균 rms ≥ 기준선×1.2 가 20초 유지
           또는 60Hz(59.5~61Hz) 성분이 노이즈의 20배 이상인 2초 창이 최근 30초 중 80% 이상
           → 시작 2분 전 원본부터 전송
    탈수 : 13.5Hz(12.8~14.2Hz) 성분이 노이즈의 20배 이상인 2초 창이 최근 2분 중 90% 이상
    종료①: 탈수 판정 후, 최근 30초 13.5Hz 비율 < 20% 상태가 5분 지속
    종료②: 5초 평균 rms < 기준선×1.2 상태가 30분 지속
    종료③: 시작 후 2시간
    노이즈 = 3~95Hz 칸 중 4칸마다 하나씩 고른 칸들의 중앙값
    주파수 칸은 실제 샘플 간격으로 계산 (센서 실측 약 194Hz, 200Hz 아님)

  전송 (POST /raw, application/octet-stream)
    본문 = 머리(16) + 이벤트 nev개(각 12) + 원본 묶음 nrec개(각 1224)
      머리   : "LHR1", boot_id(u32), now_ms(u32), nrec(u16), nev(u16)
      이벤트 : type(u8) code(u8) 0(u16) seq(u32) ms(u32)
               type 1=START(code 1 rms, 2 60Hz, 9 수동) 2=SPIN 3=END(code 1~3 종료①~③, 9 수동) 4=BOOT
      묶음   : magic 0x484C, ver 1, flags, seq, t0_ms, t1_ms, n=200, ovf, crc32 + x,y,z int16 x200
               crc32 = zlib crc32 (crc 칸을 0으로 두고 머리+데이터 전체)
    한 번에 최대 120묶음(약 147KB)씩 나눠 보냄. 5분마다 WiFi 켜서 쌓인 것 전송
    종료 판정 직후에는 바로 남은 것 전송
    생존 신호: 30분마다 POST /heartbeat (JSON, server.py v5와 같은 형식 + 몇 칸 추가)
               + 지난 신호 이후 1초 rms 기록 전체(대기·동작 모두, 최대 30분치)
                 rms_from(첫 묶음 seq), rms_unit_g(0.00001), rms_hex(묶음마다 16진수 4자리)
                 → 원본을 안 보낸 대기 구간도 진동 크기가 남음 (놓친 시작 확인용)

  업로드 전 확인
    - partitions.csv가 이 .ino와 같은 폴더에 있어야 함 (Arduino IDE가 자동으로 사용)
      부팅 메시지에 "링버퍼 ... 묶음"이 나와야 정상. "rawbuf 파티션 없음"이면 파티션이 안 들어간 것
    - 보드: NodeMCU-32S 또는 ESP32 Dev Module, Flash Size 4MB
    - ADXL345 INT1 → D33 연결 (없어도 140ms 타이머로 동작하지만 배선 경고가 나옴)

  시리얼 (115200bps, 줄 끝 Enter)
    show   상태      flush  지금 전송
    start  강제 시작 end    강제 종료 (테스트용)

  코어: ESP32 Arduino 3.3.x
*/

// ================== 기기별·비밀 설정 → 같은 폴더의 secrets.h ==================
// DEVICE_NAME, SERVER_BASE, WIFI_SSID, WIFI_PASS, TOKEN 을 secrets.h에서 정의함 (깃에 올리지 않는 파일).
// 없으면 secrets.example.h를 secrets.h로 복사해서 값을 채울 것. 기기(washer-1~4)마다 DEVICE_NAME·SERVER_BASE만 바꿔서 업로드
#include "secrets.h"
#if !defined(DEVICE_NAME) || !defined(SERVER_BASE) || !defined(WIFI_SSID) || !defined(WIFI_PASS) || !defined(TOKEN)
#error "secrets.h에 DEVICE_NAME, SERVER_BASE, WIFI_SSID, WIFI_PASS, TOKEN 다섯 개가 모두 있어야 해요 (secrets.example.h 참고)"
#endif

// ================== 동작 설정 ==================
#define SEND_INTERVAL_MS  300000UL          // 동작 중 전송 주기 (5분)
#define HEARTBEAT_MS      (30UL * 60 * 1000) // 생존 신호 주기 (30분)
#define USE_LIGHT_SLEEP   1                 // 0이면 라이트슬립 안 함 (문제 생길 때 비교용)
#define LOG_STATUS_S      10                // 이 초마다 시리얼에 판정 상태 한 줄 (0이면 끔)

#define FW_VERSION "lh-5.1"

// ================== 판정 규칙 (위 설명과 같음) ==================
#define PRE_S          120      // 시작 직전 보낼 원본 (초)
#define TRIG_RATIO     1.2f
#define TRIG_HOLD_S    20
#define SMOOTH_S       5
#define BASE_WIN_S     900      // 기준선 계산 창 (15분)
#define BASE_MIN_S     60       // 부팅 후 대기 기록이 이만큼 쌓여야 rms 시작 판정
#define BASE_PCT       0.20f
#define H60_LO         59.5f
#define H60_HI         61.0f
#define H60_PROM       20.0f
#define H60_WIN        15       // 2초 창 15개 = 30초
#define H60_FRAC       0.8f
#define SPIN_LO        12.8f
#define SPIN_HI        14.2f
#define SPIN_PROM      20.0f
#define SPIN_WIN       60       // 2초 창 60개 = 2분
#define SPIN_FRAC      0.9f
#define SPIN_RECENT    15       // 최근 30초
#define SPIN_LOW       0.2f
#define END1_S         300
// lh-5.1: 이 센서는 라이트슬립 읽기 주기(30샘플)와 같은 주기 잡음(6.45Hz 배수)이 있어 대기·조용한 구간에서도
//         12.9Hz 부근이 20배를 넘을 수 있음 → 시작 직후엔 탈수 판정을 하지 않고, 종료①은 충분히 지난 뒤에만 허용
#define SPIN_MIN_ACTIVE_S 900   // 시작 후 15분까지는 탈수 판정 안 함 (지금까지 가장 짧은 사이클도 탈수는 20분 이후)
#define END1_MIN_ACTIVE_S 1500  // 종료①(탈수 후 5분)은 시작 후 25분 이전엔 안 함
#define USE_END1          0     // 0이면 종료①을 쓰지 않음 (종료②·③만). 2026-10-26: 12.9Hz 주기 잡음이 실제 탈수와 같은 크기라 판정을 믿을 수 없음.
                                //   잡음 원인을 없앤 뒤 1로 되돌려 다시 검증할 것. 탈수 판정(SPIN 이벤트)은 기록용으로만 남음
#define END2_S         1800
#define END3_MS        (2UL * 3600 * 1000)
#define REF_LO_HZ      3.0f
#define REF_HI_HZ      95.0f
#define REF_STEP       4
#define FS_DEFAULT     194.17f  // 실측 샘플링 (처음 값. 이후 묶음 간격으로 계속 보정)

#include <Arduino.h>
#include <Wire.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <esp_sleep.h>
#include <esp_task_wdt.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <esp_partition.h>
#include <driver/gpio.h>
#include <math.h>
#include <algorithm>

// ---------------- 핀 / 센서 (lh-4.0과 같음)
#define PIN_SDA   21
#define PIN_SCL   22
#define PIN_INT1  33
#define PIN_LED   2
#define I2C_HZ    100000
#define ADXL_ADDR 0x53
#define G_PER_LSB 0.0039f
#define FIFO_WATERMARK    24
#define WAKE_TIMER_MS     140
#define NO_DATA_MS        2000
#define CHECK_INTERVAL_MS 10000
#define INT1_SILENT_MS    2000

#define REG_DEVID       0x00
#define REG_BW_RATE     0x2C
#define REG_POWER_CTL   0x2D
#define REG_INT_ENABLE  0x2E
#define REG_INT_MAP     0x2F
#define REG_INT_SOURCE  0x30
#define REG_DATA_FORMAT 0x31
#define REG_DATAX0      0x32
#define REG_FIFO_CTL    0x38
#define REG_FIFO_STATUS 0x39
#define VAL_BW_RATE     0x0B
#define VAL_DATA_FORMAT 0x0A
#define VAL_POWER_CTL   0x08

// ---------------- 원본 묶음 / 링버퍼
#define REC_N        200
#define REC_HDR      24
#define REC_SIZE     (REC_HDR + REC_N * 6)   // 1224
#define SECTOR       4096
#define RECS_PER_SEC 3                        // 4KB 칸 하나에 묶음 3개
#define REC_MAGIC    0x484C
#define FLAG_OVERFLOW  8
#define FLAG_RECOVERED 16
#define SEND_SAFE    40     // 덮어쓰기 직전 묶음은 건너뜀 (전송 중 덮어쓰지 않게)

// ---------------- 전송
#define BATCH_REC    120
#define EVQ_N        24
#define CPU_MHZ_IDLE 80
#define CPU_MHZ_TX   240
static const uint32_t RETRY_STEPS_MS[] = {30000, 60000, 120000, 300000};
#define RETRY_STEPS_N (sizeof(RETRY_STEPS_MS) / sizeof(RETRY_STEPS_MS[0]))
#define WDT_TIMEOUT_MS           60000
#define WIFI_CONNECT_TIMEOUT_MS  15000
#define TCP_CONNECT_TIMEOUT_MS    8000
#define TLS_HANDSHAKE_TIMEOUT_S     10
#define HTTP_POST_TIMEOUT_MS     30000
static_assert(TCP_CONNECT_TIMEOUT_MS + TLS_HANDSHAKE_TIMEOUT_S * 1000 + HTTP_POST_TIMEOUT_MS < WDT_TIMEOUT_MS,
              "POST 한 번의 시간 합이 워치독보다 커요");

// ---------------- 타입
struct __attribute__((packed)) RecHdr {
  uint16_t magic; uint8_t ver; uint8_t flags;
  uint32_t seq, t0, t1;
  uint16_t n, ovf;
  uint32_t crc;
};
static_assert(sizeof(RecHdr) == REC_HDR, "묶음 머리 크기 오류");

struct Event { uint8_t type, code; uint16_t rsv; uint32_t seq, ms; uint32_t id; };
enum { EV_START = 1, EV_SPIN = 2, EV_END = 3, EV_BOOT = 4 };
enum State : uint8_t { ST_IDLE = 0, ST_ACTIVE = 1 };
enum TxState { TX_OFF, TX_CONNECTING, TX_SENDING };

// 본문을 조각내 TLS로 보내는 출력기 (lh-4.0과 같음). c가 nullptr이면 길이만 셈
struct Out {
  WiFiClientSecure* c;
  size_t total, used;
  bool ok;
  uint32_t deadline;
  uint8_t buf[1400];
  void begin(WiFiClientSecure* client, uint32_t dl) { c = client; total = 0; used = 0; ok = true; deadline = dl; }
  void put(const void* p, size_t n) {
    const uint8_t* s = (const uint8_t*)p;
    total += n;
    if (!c) return;
    while (n && ok) {
      size_t k = sizeof(buf) - used;
      if (k > n) k = n;
      memcpy(buf + used, s, k);
      used += k; s += k; n -= k;
      if (used == sizeof(buf)) flush();
    }
  }
  void flush() {
    if (!c || !ok || !used) { used = 0; return; }
    if ((int32_t)(millis() - deadline) > 0 || c->write(buf, used) != used) ok = false;
    used = 0;
  }
};

// 함수 인자에 쓰는 타입은 모두 여기(첫 함수보다 앞)에 둠
// (Arduino IDE가 함수 선언을 첫 함수 바로 앞에 자동으로 넣기 때문에, 뒤에 정의하면 컴파일 오류)
typedef void (*EmitFn)(Out&, void*);
struct RawCtx { uint32_t seq0; uint16_t nrec; uint16_t nev; Event ev[EVQ_N]; uint32_t nowMs; };
struct HbCtx { uint32_t from, to; };

// ---------------- 공용 상태
uint32_t bootId;
portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;   // 아래 volatile 값들은 mux 안에서만 바꿈

const esp_partition_t* rawPart = nullptr;
uint32_t ringCap = 0;                 // 링버퍼 묶음 수
volatile uint32_t wrSeq = 0;          // 마지막으로 기록한 묶음 번호 (1부터)
volatile uint32_t sendSeq = 0;        // 다음에 보낼 묶음 (0 = 보낼 것 없음)
volatile uint32_t sendEnd = 0;        // 대기 상태에서 여기까지 보내면 끝
volatile State    state = ST_IDLE;
volatile uint32_t droppedRec = 0;     // 못 보내고 덮어쓴 묶음 수
volatile uint32_t lastSentSeq = 0;    // 서버가 받은 마지막 묶음 (같은 묶음을 두 번 보내지 않게)
uint32_t cycles = 0;                  // 시작 판정 횟수

// 이벤트 대기열
Event evq[EVQ_N];
volatile int evHead = 0, evCount = 0;
volatile uint32_t evNextId = 1;
uint32_t evLost = 0;

// 측정 (메인 루프만 씀)
bool     sensorOk = false;
uint32_t gpioWakes = 0, timerWakes = 0;
uint64_t sleepUs = 0;
uint32_t lastInt1HighMs = 0;
bool     int1Warned = false;
uint32_t computeUsMax = 0, eraseUsMax = 0, writeFails = 0, ovfBlocks = 0, lateBlocks = 0;

// 1초 묶음 넘겨받기 (센서 읽기 → 처리)
static int16_t  readyXYZ[REC_N * 3];
static uint32_t readyT0, readyT1;
static uint16_t readyOvf;
static uint8_t  readyFlags;
static bool     readyFlag = false;

// 판정
float    fsEst = FS_DEFAULT;
uint32_t lastBlockT0 = 0;
float    baseRms = 0;                 // 기준선 (g)
static float idleHist[BASE_WIN_S];
int      idleN = 0, idlePos = 0, sinceBase = 0;
float    smoothBuf[SMOOTH_S];
int      smoothN = 0, smoothPos = 0;
int      aboveCnt = 0;
uint8_t  spinRing[SPIN_WIN]; int spinN = 0, spinPos = 0;
uint8_t  h60Ring[H60_WIN];   int h60N = 0, h60Pos = 0;
bool     spinSeen = false;
int      lowSec = 0, quietSec = 0;
uint32_t activeSinceMs = 0;
bool     useSleep = USE_LIGHT_SLEEP;   // 시리얼 'sleep on/off'로 바꿔 볼 수 있음 (잡음 원인 확인용, 재부팅하면 원래대로)
float    lastRms = 0, lastSm = 0, lastSpinProm = 0, lastH60Prom = 0;

// 1초 rms 기록 (생존 신호로 보냄 → 놓친 시작·대기 진동 확인용). 칸 번호 = 묶음 seq % RMS_HIST_N
#define RMS_HIST_N 1800                 // 30분 (생존 신호 주기와 같게)
static uint16_t rmsHistRing[RMS_HIST_N]; // 단위 0.00001g (0.01mg), 최대 0.655g
volatile uint32_t hbFromSeq = 1;        // 다음 생존 신호에 넣을 첫 묶음
static int16_t prevBlk[REC_N * 3];
bool     havePrev = false;

// 전송 일정 (메인 루프만 씀)
TxState  txState = TX_OFF;
uint32_t nextSendAt = 0, txStartMs = 0, failStreak = 0;
volatile uint32_t lastHbMs = 0;       // 전송 태스크가 씀

// 메인 루프 ↔ 전송 태스크
TaskHandle_t sendTaskHandle = nullptr;
volatile int      txResult = -1;
volatile uint32_t txTargetSeq = 0;
volatile bool     txDoHb = false;
uint32_t sentRec = 0, reqCnt = 0, okReqCnt = 0;

char urlHost[96];
uint16_t urlPort = 443;
bool urlOk = false;

WiFiClientSecure tls;
static Out out;
static uint8_t recBuf[REC_SIZE];      // 전송 태스크 전용
static uint8_t wrBuf[REC_SIZE];       // 메인 루프 전용

// ---------------- CRC32 (zlib과 같은 값)
static uint32_t crcTable[256];
void crcInit() {
  for (uint32_t i = 0; i < 256; i++) {
    uint32_t c = i;
    for (int k = 0; k < 8; k++) c = (c & 1) ? 0xEDB88320u ^ (c >> 1) : c >> 1;
    crcTable[i] = c;
  }
}
uint32_t crc32(const uint8_t* p, size_t n) {
  uint32_t c = 0xFFFFFFFFu;
  while (n--) c = crcTable[(c ^ *p++) & 0xFF] ^ (c >> 8);
  return c ^ 0xFFFFFFFFu;
}

// ---------------- 이벤트
void pushEvent(uint8_t type, uint8_t code, uint32_t seq) {
  portENTER_CRITICAL(&mux);
  if (evCount == EVQ_N) { evHead = (evHead + 1) % EVQ_N; evCount--; evLost++; }
  Event& e = evq[(evHead + evCount) % EVQ_N];
  e.type = type; e.code = code; e.rsv = 0; e.seq = seq; e.ms = millis(); e.id = evNextId++;
  evCount++;
  portEXIT_CRITICAL(&mux);
  static const char* names[] = {"", "시작", "탈수판정", "종료", "부팅"};
  Serial.printf("[이벤트] %s code=%u seq=%lu\n", names[type], (unsigned)code, (unsigned long)seq);
}
int copyEvents(Event* dst, int maxN) {
  portENTER_CRITICAL(&mux);
  int n = std::min((int)evCount, maxN);
  for (int i = 0; i < n; i++) dst[i] = evq[(evHead + i) % EVQ_N];
  portEXIT_CRITICAL(&mux);
  return n;
}
void ackEvents(uint32_t lastId) {   // id <= lastId 인 이벤트 제거
  portENTER_CRITICAL(&mux);
  while (evCount > 0 && evq[evHead].id <= lastId) { evHead = (evHead + 1) % EVQ_N; evCount--; }
  portEXIT_CRITICAL(&mux);
}

// ---------------- 링버퍼
uint32_t recAddr(uint32_t seq) {
  uint32_t slot = (seq - 1) % ringCap;
  return (slot / RECS_PER_SEC) * SECTOR + (slot % RECS_PER_SEC) * REC_SIZE;
}
// 아직 덮어쓰지 않은 가장 오래된 묶음 (mux 안에서 호출)
uint32_t oldestSeqLocked() {
  return (wrSeq + 4 > ringCap) ? (wrSeq + 4 - ringCap) : 1;
}
uint32_t pendingCount() {
  portENTER_CRITICAL(&mux);
  uint32_t lim = (state == ST_ACTIVE) ? wrSeq : sendEnd;
  uint32_t n = (sendSeq && lim >= sendSeq) ? lim - sendSeq + 1 : 0;
  portEXIT_CRITICAL(&mux);
  return n;
}

bool ringWrite(const int16_t* xyz, uint32_t t0, uint32_t t1, uint16_t ovf, uint8_t flags) {
  uint32_t seq = wrSeq + 1;
  RecHdr* h = (RecHdr*)wrBuf;
  h->magic = REC_MAGIC; h->ver = 1; h->flags = flags;
  h->seq = seq; h->t0 = t0; h->t1 = t1; h->n = REC_N; h->ovf = ovf; h->crc = 0;
  memcpy(wrBuf + REC_HDR, xyz, REC_N * 6);
  h->crc = crc32(wrBuf, REC_SIZE);

  uint32_t addr = recAddr(seq);
  bool ok = true;
  if ((addr % SECTOR) == 0) {          // 칸의 첫 묶음 → 칸 지우기 (가장 오래된 묶음 3개가 사라짐)
    uint32_t e0 = micros();
    ok = esp_partition_erase_range(rawPart, addr, SECTOR) == ESP_OK;
    uint32_t eu = micros() - e0;
    if (eu > eraseUsMax) eraseUsMax = eu;
  }
  if (ok) ok = esp_partition_write(rawPart, addr, wrBuf, REC_SIZE) == ESP_OK;
  if (!ok) { writeFails++; Serial.println("[플래시] 쓰기 실패"); }

  portENTER_CRITICAL(&mux);
  wrSeq = seq;                          // 실패해도 번호는 넘김 (서버가 CRC로 걸러냄)
  uint32_t oldest = oldestSeqLocked();
  if (sendSeq && sendSeq < oldest) { droppedRec += oldest - sendSeq; sendSeq = oldest; }
  portEXIT_CRITICAL(&mux);
  return ok;
}

// ---------------- ADXL345 (lh-4.0 그대로)
bool wr(uint8_t reg, uint8_t val) {
  Wire.beginTransmission(ADXL_ADDR); Wire.write(reg); Wire.write(val);
  return Wire.endTransmission() == 0;
}
int rd(uint8_t reg) {
  Wire.beginTransmission(ADXL_ADDR); Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return -1;
  if (Wire.requestFrom((int)ADXL_ADDR, 1) != 1) return -1;
  return Wire.read();
}
bool rdXYZ(int16_t* o) {
  Wire.beginTransmission(ADXL_ADDR); Wire.write(REG_DATAX0);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((int)ADXL_ADDR, 6) != 6) return false;
  uint8_t b[6];
  for (int i = 0; i < 6; i++) b[i] = Wire.read();
  o[0] = (int16_t)((b[1] << 8) | b[0]);
  o[1] = (int16_t)((b[3] << 8) | b[2]);
  o[2] = (int16_t)((b[5] << 8) | b[4]);
  return true;
}
bool adxlInit() {
  if (rd(REG_DEVID) != 0xE5) return false;
  bool ok = true;
  ok &= wr(REG_POWER_CTL, 0x00);
  ok &= wr(REG_BW_RATE, VAL_BW_RATE);
  ok &= wr(REG_DATA_FORMAT, VAL_DATA_FORMAT);
  ok &= wr(REG_FIFO_CTL, 0x00);
  ok &= wr(REG_FIFO_CTL, 0x80 | FIFO_WATERMARK);
  ok &= wr(REG_INT_MAP, 0x00);
  ok &= wr(REG_INT_ENABLE, 0x02);
  ok &= wr(REG_POWER_CTL, VAL_POWER_CTL);
  return ok;
}
bool sensorStillConfigured(const char*& why) {
  int v = rd(REG_DEVID);
  if (v < 0)     { why = "ID 읽기 실패"; return false; }
  if (v != 0xE5) { why = "ID 틀림"; return false; }
  if (rd(REG_POWER_CTL) != VAL_POWER_CTL)     { why = "측정 모드 꺼짐(설정 초기화)"; return false; }
  if (rd(REG_BW_RATE) != VAL_BW_RATE)         { why = "측정 속도 설정 바뀜"; return false; }
  if (rd(REG_DATA_FORMAT) != VAL_DATA_FORMAT) { why = "범위 설정 바뀜"; return false; }
  return true;
}

// ---------------- 센서 읽기 (FIFO 비우기만. 무거운 처리는 processBlock에서)
void serviceSensor() {
  static int16_t cur[REC_N * 3];
  static int cnt = 0;
  static uint32_t t0 = 0;
  static uint16_t fifoFull = 0;
  static bool recovered = false;
  static uint32_t lastSampleMs = 0, lastCheckMs = 0, lastTryMs = 0, lastErrMsgMs = 0;
  static bool firstTry = true;
  uint32_t now = millis();

  if (!sensorOk) {
    if (!firstTry && now - lastTryMs < 1000) return;
    firstTry = false;
    lastTryMs = now;
    Wire.end();
    Wire.begin(PIN_SDA, PIN_SCL, I2C_HZ);
    Wire.setTimeOut(20);
    if (!adxlInit()) {
      if (lastErrMsgMs == 0 || now - lastErrMsgMs > 5000) {
        lastErrMsgMs = now;
        Serial.println("[센서] 응답 없음 - 점퍼선(3V3, GND, SDA, SCL) 확인. 1초마다 재시도");
      }
      return;
    }
    sensorOk = true;
    cnt = 0; fifoFull = 0;
    recovered = (lastErrMsgMs != 0 || lastCheckMs != 0);
    havePrev = false;                    // 끊긴 앞뒤를 한 창으로 묶지 않음
    lastSampleMs = lastCheckMs = lastInt1HighMs = now;
    Serial.println("[센서] ADXL345 확인 - 측정 시작");
  }

  const char* why = nullptr;
  if (now - lastCheckMs >= CHECK_INTERVAL_MS) {
    lastCheckMs = now;
    const char* w = "";
    if (!sensorStillConfigured(w)) why = w;
  }

  for (int round = 0; !why && round < 4; round++) {
    int src = rd(REG_INT_SOURCE);
    int st = rd(REG_FIFO_STATUS);
    if (src < 0 || st < 0) { why = "버퍼 상태 읽기 실패"; break; }
    int n = st & 0x3F;
    if (n > 32) { why = "버퍼 개수 이상"; break; }
    if ((src & 0x01) || n >= 32) fifoFull++;
    if (n == 0) break;

    uint32_t tnow = millis();
    for (int k = 0; k < n; k++) {
      int16_t xyz[3];
      if (!rdXYZ(xyz)) { why = "샘플 읽기 실패"; break; }
      if (cnt == 0) t0 = tnow - (uint32_t)(n - 1 - k) * 5;
      cur[3 * cnt] = xyz[0]; cur[3 * cnt + 1] = xyz[1]; cur[3 * cnt + 2] = xyz[2];
      cnt++;
      lastSampleMs = tnow;
      if (cnt == REC_N) {
        if (readyFlag) lateBlocks++;     // 처리가 밀림 (정상이면 0)
        memcpy(readyXYZ, cur, sizeof(cur));
        readyT0 = t0; readyT1 = tnow; readyOvf = fifoFull;
        readyFlags = (fifoFull ? FLAG_OVERFLOW : 0) | (recovered ? FLAG_RECOVERED : 0);
        readyFlag = true;
        cnt = 0; fifoFull = 0; recovered = false;
      }
    }
    if (n < FIFO_WATERMARK) break;
  }

  if (!why && millis() - lastSampleMs > NO_DATA_MS) why = "새 샘플 없음";
  if (why) {
    Serial.printf("[센서] 오류: %s (덜 찬 묶음 %d개 버림) - 재연결 시도\n", why, cnt);
    cnt = 0; fifoFull = 0; sensorOk = false;
  }
}

void checkInt1() {
  if (!sensorOk) return;
  bool silent = millis() - lastInt1HighMs > INT1_SILENT_MS;
  if (silent && !int1Warned) {
    int1Warned = true;
    Serial.println("[센서] INT1 신호 없음 - 140ms 타이머로만 깨어남 (D33 배선 확인, 측정은 정상)");
  } else if (!silent && int1Warned) {
    int1Warned = false;
    Serial.println("[센서] INT1 감지 - 정상");
  }
}

// ---------------- 주파수 분석 (2초 창 = 묶음 2개, 400샘플)
#define WN (REC_N * 2)
static float cosT[WN], sinT[WN], hannW[WN];
static float wx[WN], wy[WN], wz[WN];
void initTables() {
  for (int i = 0; i < WN; i++) {
    float a = 2.0f * (float)M_PI * i / WN;
    cosT[i] = cosf(a); sinT[i] = sinf(a);
    hannW[i] = 0.5f - 0.5f * cosf(a);
  }
}
float binPower(int k) {
  float rx = 0, ix = 0, ry = 0, iy = 0, rz = 0, iz = 0;
  int idx = 0;
  for (int i = 0; i < WN; i++) {
    float c = cosT[idx], s = sinT[idx];
    rx += wx[i] * c; ix -= wx[i] * s;
    ry += wy[i] * c; iy -= wy[i] * s;
    rz += wz[i] * c; iz -= wz[i] * s;
    idx += k; if (idx >= WN) idx -= WN;
  }
  return rx * rx + ix * ix + ry * ry + iy * iy + rz * rz + iz * iz;
}
float bandMax(float lo, float hi, float df) {
  int k0 = (int)ceilf(lo / df), k1 = (int)floorf(hi / df);
  float m = 0;
  for (int k = k0; k <= k1; k++) m = std::max(m, binPower(k));
  return m;
}
// a = 앞 1초, b = 뒤 1초 → 13.5Hz, 60Hz 두드러짐 (노이즈 중앙값 대비 배수)
void spectral(const int16_t* a, const int16_t* b, float& spinProm, float& h60Prom) {
  float mx = 0, my = 0, mz = 0;
  for (int i = 0; i < WN; i++) {
    const int16_t* p = (i < REC_N) ? a + 3 * i : b + 3 * (i - REC_N);
    wx[i] = p[0]; wy[i] = p[1]; wz[i] = p[2];
    mx += wx[i]; my += wy[i]; mz += wz[i];
  }
  mx /= WN; my /= WN; mz /= WN;
  for (int i = 0; i < WN; i++) {
    wx[i] = (wx[i] - mx) * hannW[i]; wy[i] = (wy[i] - my) * hannW[i]; wz[i] = (wz[i] - mz) * hannW[i];
  }
  float df = fsEst / WN;
  static float ref[64];
  int nr = 0;
  int k0 = (int)ceilf(REF_LO_HZ / df), k1 = (int)floorf(REF_HI_HZ / df);
  for (int k = k0; k <= k1 && nr < 64; k += REF_STEP) ref[nr++] = binPower(k);
  std::nth_element(ref, ref + nr / 2, ref + nr);
  float med = ref[nr / 2];
  if (nr % 2 == 0) { float lo = *std::max_element(ref, ref + nr / 2); med = 0.5f * (med + lo); }
  if (med <= 0) med = 1e-9f;
  spinProm = bandMax(SPIN_LO, SPIN_HI, df) / med;
  h60Prom  = bandMax(H60_LO, H60_HI, df) / med;
}

// ---------------- 판정
void updateBaseline() {
  if (idleN < 10) return;
  static float tmp[BASE_WIN_S];
  memcpy(tmp, idleHist, sizeof(float) * idleN);
  int k = (int)(idleN * BASE_PCT);
  std::nth_element(tmp, tmp + k, tmp + idleN);
  baseRms = tmp[k];
}
float ringFrac(const uint8_t* r, int n, int cap, int pos, int lastK) {   // 최근 lastK개 비율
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
    spectral(prevBlk, x, sp, hp);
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

// ---------------- 서버 주소 (https://호스트[:포트])
bool parseUrl() {
  const char* u = SERVER_BASE;
  if (strncmp(u, "https://", 8) != 0) return false;
  u += 8;
  const char* end = u + strcspn(u, "/");
  const char* colon = (const char*)memchr(u, ':', end - u);
  size_t hl = (colon ? colon : end) - u;
  if (hl == 0 || hl >= sizeof(urlHost)) return false;
  memcpy(urlHost, u, hl); urlHost[hl] = 0;
  urlPort = colon ? (uint16_t)atoi(colon + 1) : 443;
  return urlPort != 0;
}

// ---------------- HTTP POST (전송 태스크 전용)
int readStatus(uint32_t deadline) {
  char line[48];
  int len = 0;
  while ((int32_t)(millis() - deadline) < 0) {
    if (!tls.available()) {
      if (!tls.connected()) break;
      vTaskDelay(pdMS_TO_TICKS(10));
      continue;
    }
    int c = tls.read();
    if (c < 0) continue;
    if (c == '\n') break;
    if (c != '\r' && len < (int)sizeof(line) - 1) line[len++] = (char)c;
  }
  line[len] = 0;
  const char* sp = strchr(line, ' ');
  if (strncmp(line, "HTTP/", 5) != 0 || !sp) return -1;
  return atoi(sp + 1);
}


// 본문은 emit으로 두 번 만듦 (한 번은 길이 세기, 한 번은 보내기). 결과: HTTP 코드, -1 응답 없음, -2 연결 실패
int httpPost(const char* path, const char* ctype, EmitFn emit, void* ctx, size_t* outLen) {
  out.begin(nullptr, 0);
  emit(out, ctx);
  size_t bodyLen = out.total;
  if (outLen) *outLen = bodyLen;

  tls.stop();
  tls.setInsecure();
  tls.setHandshakeTimeout(TLS_HANDSHAKE_TIMEOUT_S);
  if (!tls.connect(urlHost, urlPort, TCP_CONNECT_TIMEOUT_MS)) {
    Serial.printf("[전송] 서버 연결 실패 (%s:%u)\n", urlHost, (unsigned)urlPort);
    tls.stop();
    return -2;
  }
  reqCnt++;
  out.begin(&tls, millis() + HTTP_POST_TIMEOUT_MS);
  char h[420];
  int k = snprintf(h, sizeof(h), "POST %s HTTP/1.1\r\nHost: %s", path, urlHost);
  if (urlPort != 443) k += snprintf(h + k, sizeof(h) - k, ":%u", (unsigned)urlPort);
  k += snprintf(h + k, sizeof(h) - k,
                "\r\nUser-Agent: laundryhub/%s\r\nContent-Type: %s\r\nngrok-skip-browser-warning: 1\r\n"
                "X-Device: %s\r\nX-Fw: %s\r\n", FW_VERSION, ctype, DEVICE_NAME, FW_VERSION);
  if (strlen(TOKEN)) k += snprintf(h + k, sizeof(h) - k, "X-Token: %s\r\n", TOKEN);
  k += snprintf(h + k, sizeof(h) - k, "Content-Length: %u\r\nConnection: close\r\n\r\n", (unsigned)bodyLen);
  out.put(h, k);
  emit(out, ctx);
  out.flush();
  if (!out.ok) {
    Serial.println("[전송] 본문 보내기 실패 또는 시간 초과");
    tls.stop();
    return -1;
  }
  int code = readStatus(out.deadline);
  tls.stop();
  return code;
}

// 원본 본문
static RawCtx rawCtx;

void emitRaw(Out& o, void* p) {
  RawCtx* c = (RawCtx*)p;
  uint8_t hd[16];
  memcpy(hd, "LHR1", 4);
  memcpy(hd + 4, &bootId, 4);
  memcpy(hd + 8, &c->nowMs, 4);
  memcpy(hd + 12, &c->nrec, 2);
  memcpy(hd + 14, &c->nev, 2);
  o.put(hd, 16);
  for (int i = 0; i < c->nev; i++) {
    uint8_t e[12];
    e[0] = c->ev[i].type; e[1] = c->ev[i].code; e[2] = 0; e[3] = 0;
    memcpy(e + 4, &c->ev[i].seq, 4);
    memcpy(e + 8, &c->ev[i].ms, 4);
    o.put(e, 12);
  }
  for (uint32_t i = 0; i < c->nrec; i++) {
    if (!o.c) { o.total += REC_SIZE; continue; }       // 길이만 셀 때는 읽지 않음
    if (!o.ok) return;
    if (esp_partition_read(rawPart, recAddr(c->seq0 + i), recBuf, REC_SIZE) != ESP_OK) memset(recBuf, 0, REC_SIZE);
    o.put(recBuf, REC_SIZE);
    if ((i & 15) == 15) esp_task_wdt_reset();
  }
}

// 하트비트 본문 = 상태 JSON + 지난 신호 이후 1초 rms 기록 (16진수 4자리씩)
static char hbBody[640];
static HbCtx hbCtx;
void emitHb(Out& o, void* p) {
  HbCtx* c = (HbCtx*)p;
  o.put(hbBody, strlen(hbBody));                       // '{ ... ,' 까지
  char t[64];
  int k = snprintf(t, sizeof(t), "\"rms_from\":%lu,\"rms_unit_g\":0.00001,\"rms_hex\":\"", (unsigned long)c->from);
  o.put(t, k);
  static const char HX[] = "0123456789ABCDEF";
  char q[4];
  for (uint32_t s = c->from; c->from && s <= c->to; s++) {
    uint16_t v = rmsHistRing[s % RMS_HIST_N];
    q[0] = HX[v >> 12]; q[1] = HX[(v >> 8) & 15]; q[2] = HX[(v >> 4) & 15]; q[3] = HX[v & 15];
    o.put(q, 4);
  }
  o.put("\"}", 2);
}

const char* resetReasonStr() {
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON:   return "poweron";
    case ESP_RST_EXT:       return "ext";
    case ESP_RST_SW:        return "sw";
    case ESP_RST_PANIC:     return "panic";
    case ESP_RST_INT_WDT:   return "int_wdt";
    case ESP_RST_TASK_WDT:  return "task_wdt";
    case ESP_RST_WDT:       return "wdt";
    case ESP_RST_DEEPSLEEP: return "deepsleep";
    case ESP_RST_BROWNOUT:  return "brownout";
    case ESP_RST_SDIO:      return "sdio";
    default:                return "unknown";
  }
}

bool postHeartbeat() {
  snprintf(hbBody, sizeof(hbBody),
           "{\"device\":\"%s\",\"fw\":\"%s\",\"boot_id\":\"%08lX\",\"uptime_ms\":%lu,\"state\":\"%s\","
           "\"pending\":%lu,\"dropped\":%lu,\"rssi\":%d,\"free_heap\":%lu,\"sensor_ok\":%s,"
           "\"reset_reason\":\"%s\",\"base_mg\":%.2f,\"cycles\":%lu,\"wr_seq\":%lu,\"ovf_blocks\":%lu,"
           "\"fs\":%.2f,\"erase_ms_max\":%.1f,\"compute_ms_max\":%.1f,",
           DEVICE_NAME, FW_VERSION, (unsigned long)bootId, (unsigned long)millis(),
           state == ST_IDLE ? "idle" : "active", (unsigned long)pendingCount(), (unsigned long)droppedRec,
           (int)WiFi.RSSI(), (unsigned long)ESP.getFreeHeap(), sensorOk ? "true" : "false",
           resetReasonStr(), baseRms * 1000.0f, (unsigned long)cycles, (unsigned long)wrSeq,
           (unsigned long)ovfBlocks, fsEst, eraseUsMax / 1000.0f, computeUsMax / 1000.0f);
  // rms 기록 범위: 지난번 보낸 다음 묶음 ~ 지금 (최대 RMS_HIST_N개, 넘친 앞부분은 버림)
  portENTER_CRITICAL(&mux);
  uint32_t to = wrSeq;
  portEXIT_CRITICAL(&mux);
  uint32_t from = hbFromSeq;
  if (to >= RMS_HIST_N && from < to - RMS_HIST_N + 1) from = to - RMS_HIST_N + 1;
  if (from > to) from = 0;                               // 보낼 기록 없음
  hbCtx.from = from; hbCtx.to = to;
  size_t len = 0;
  int code = httpPost("/heartbeat", "application/json", emitHb, &hbCtx, &len);
  if (code == 200) {
    if (from) hbFromSeq = to + 1;
    Serial.printf("[전송] 생존 신호 보냄 (rms 기록 %lu초, %u바이트)\n", from ? (unsigned long)(to - from + 1) : 0UL, (unsigned)len);
    return true;
  }
  Serial.printf("[전송] 생존 신호 실패 (%d)\n", code);
  return false;
}

// 원본 + 이벤트 한 번 보내기. 결과: 1 성공, 0 재시도 필요, 2 이번 묶음은 버림(400)
int postRawOnce(uint32_t s, uint16_t n) {
  rawCtx.seq0 = s; rawCtx.nrec = n;
  rawCtx.nev = copyEvents(rawCtx.ev, EVQ_N);
  rawCtx.nowMs = millis();
  size_t len = 0;
  uint32_t t0 = millis();
  int code = httpPost("/raw", "application/octet-stream", emitRaw, &rawCtx, &len);
  if (code == 200) {
    if (rawCtx.nev) ackEvents(rawCtx.ev[rawCtx.nev - 1].id);
    Serial.printf("[전송] 원본 %u묶음 #%lu~#%lu + 이벤트 %u개 (%u바이트, %.1f초)\n", n, (unsigned long)s,
                  (unsigned long)(s + n - 1), rawCtx.nev, (unsigned)len, (millis() - t0) / 1000.0f);
    return 1;
  }
  if (code == 400) {             // 다시 보내도 같은 결과 → 묶음과 이벤트 모두 버림
    if (rawCtx.nev) ackEvents(rawCtx.ev[rawCtx.nev - 1].id);
    Serial.println("[전송] 400 잘못된 데이터 - 이 묶음은 버림");
    return 2;
  }
  if (code == -1)       Serial.println("[전송] 응답 없음 (시간 초과 또는 연결 끊김)");
  else if (code == 403) Serial.println("[전송] 403 토큰 불일치 - TOKEN 확인");
  else if (code > 0)    Serial.printf("[전송] 응답 %d - 서버·ngrok 실행 확인\n", code);
  return 0;
}

void sendTask(void*) {
  for (;;) {
    ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    esp_task_wdt_add(nullptr);
    uint32_t target = txTargetSeq;
    bool ok = true;

    for (;;) {
      // 보낼 범위 정하기
      portENTER_CRITICAL(&mux);
      uint32_t lim = (state == ST_ACTIVE) ? target : sendEnd;
      if (state == ST_IDLE && sendSeq && sendSeq > sendEnd) sendSeq = 0;
      uint32_t s = sendSeq;
      bool wrapped = wrSeq + 4 > ringCap;
      uint32_t safeFrom = wrapped ? oldestSeqLocked() + SEND_SAFE : 1;
      if (s && s < safeFrom && safeFrom <= lim) { droppedRec += safeFrom - s; sendSeq = safeFrom; s = safeFrom; }
      int evn = evCount;
      portEXIT_CRITICAL(&mux);

      if (s == 0 || s > lim) {
        if (evn > 0) {                       // 원본 없이 이벤트만 남았으면 보냄
          if (postRawOnce(1, 0) == 0) ok = false;
          esp_task_wdt_reset();
        }
        break;
      }
      uint16_t n = (uint16_t)std::min<uint32_t>(BATCH_REC, lim - s + 1);
      int r = postRawOnce(s, n);
      esp_task_wdt_reset();
      if (r == 0) { ok = false; break; }
      portENTER_CRITICAL(&mux);
      if (sendSeq == s) sendSeq = s + n;
      if (s + n - 1 > lastSentSeq) lastSentSeq = s + n - 1;
      if (state == ST_IDLE && sendSeq > sendEnd) sendSeq = 0;
      portEXIT_CRITICAL(&mux);
      if (r == 1) { sentRec += n; okReqCnt++; }
    }

    if (txDoHb) {
      if (postHeartbeat()) { lastHbMs = millis(); okReqCnt++; }
      esp_task_wdt_reset();
    }
    esp_task_wdt_delete(nullptr);
    txResult = ok ? 1 : 0;
  }
}

// ---------------- 전송 일정 (메인 루프)
void wifiOff() { WiFi.disconnect(true); WiFi.mode(WIFI_OFF); }

void finishTx(bool ok) {
  wifiOff();
  setCpuFrequencyMhz(CPU_MHZ_IDLE);
  uint32_t now = millis(), onMs = now - txStartMs;
  txState = TX_OFF;
  if (ok) {
    failStreak = 0;
    nextSendAt = now + SEND_INTERVAL_MS;
    Serial.printf("[전송] 완료 - WiFi 켜진 시간 %.1f초, 미전송 %lu묶음\n", onMs / 1000.0f, (unsigned long)pendingCount());
  } else {
    uint32_t i = failStreak < RETRY_STEPS_N ? failStreak : RETRY_STEPS_N - 1;
    uint32_t wait = RETRY_STEPS_MS[i];
    failStreak++;
    nextSendAt = now + wait;
    Serial.printf("[전송] 실패 %lu회째 - 미전송 %lu묶음 유지, %lu초 뒤 다시 (WiFi %.1f초)\n", (unsigned long)failStreak,
                  (unsigned long)pendingCount(), (unsigned long)(wait / 1000), onMs / 1000.0f);
  }
}

void serviceTx() {
  uint32_t now = millis();
  switch (txState) {
    case TX_OFF: {
      bool due = (int32_t)(now - nextSendAt) >= 0;
      bool wantData = due && (pendingCount() > 0 || evCount > 0);
      bool wantHb = now - lastHbMs >= HEARTBEAT_MS;
      if (!wantData && !wantHb) return;
      if (!urlOk || strlen(WIFI_SSID) == 0) {
        Serial.println("[전송] WIFI_SSID 또는 SERVER_BASE 설정이 없어 전송 안 함");
        nextSendAt = now + SEND_INTERVAL_MS; lastHbMs = now;
        return;
      }
      txDoHb = wantHb;
      setCpuFrequencyMhz(CPU_MHZ_TX);
      WiFi.mode(WIFI_STA);
      WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
      WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
      WiFi.begin(WIFI_SSID, WIFI_PASS);
      txStartMs = millis();
      txState = TX_CONNECTING;
      Serial.printf("[WiFi] %s 연결 중... (미전송 %lu묶음%s)\n", WIFI_SSID, (unsigned long)pendingCount(),
                    wantHb ? ", 생존 신호" : "");
      break;
    }
    case TX_CONNECTING:
      if (WiFi.status() == WL_CONNECTED) {
        Serial.printf("[WiFi] 연결됨 %.1f초 / RSSI %d\n", (now - txStartMs) / 1000.0f, WiFi.RSSI());
        portENTER_CRITICAL(&mux); txTargetSeq = wrSeq; portEXIT_CRITICAL(&mux);
        txResult = -1;
        txState = TX_SENDING;
        xTaskNotifyGive(sendTaskHandle);
      } else if (now - txStartMs > WIFI_CONNECT_TIMEOUT_MS) {
        Serial.printf("[WiFi] %d초 안에 연결 못 함 (상태 %d)\n", WIFI_CONNECT_TIMEOUT_MS / 1000, (int)WiFi.status());
        if (txDoHb) lastHbMs = now - HEARTBEAT_MS + RETRY_STEPS_MS[0];   // 생존 신호도 30초 뒤 다시
        finishTx(false);
      }
      break;
    case TX_SENDING:
      if (txResult >= 0) finishTx(txResult == 1);
      break;
  }
}

// ---------------- 대기 (lh-4.0과 같음)
void waitForNext() {
  if (readyFlag) return;                       // 처리할 묶음이 남아 있으면 바로
  bool int1High = digitalRead(PIN_INT1) == HIGH;
  if (int1High) lastInt1HighMs = millis();
  if (int1High && sensorOk) return;

  if (USE_LIGHT_SLEEP && useSleep && txState == TX_OFF && !int1High) {
    Serial.flush();
    int64_t t = esp_timer_get_time();
    esp_light_sleep_start();
    sleepUs += esp_timer_get_time() - t;
    if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_GPIO) { gpioWakes++; lastInt1HighMs = millis(); }
    else timerWakes++;
    return;
  }
  uint32_t t0 = millis();
  while (millis() - t0 < WAKE_TIMER_MS) {
    vTaskDelay(1);
    if (sensorOk && digitalRead(PIN_INT1) == HIGH) { gpioWakes++; lastInt1HighMs = millis(); return; }
  }
  timerWakes++;
}

// ---------------- 시리얼 명령
void showStatus() {
  uint32_t now = millis();
  double ratio = 100.0 * (double)sleepUs / (double)esp_timer_get_time();
  portENTER_CRITICAL(&mux);
  uint32_t w = wrSeq, ss = sendSeq, se = sendEnd, od = oldestSeqLocked();
  portEXIT_CRITICAL(&mux);
  Serial.printf("장치 %s / FW %s / boot_id %08lX / 재부팅 원인 %s / 가동 %lu초\n", DEVICE_NAME, FW_VERSION,
                (unsigned long)bootId, resetReasonStr(), (unsigned long)(now / 1000));
  Serial.printf("상태 %s / 시작 %lu회 / 기준선 %.4fg (대기 기록 %d초) / 샘플링 %.2fHz\n",
                state == ST_IDLE ? "대기" : "동작", (unsigned long)cycles, baseRms, idleN, fsEst);
  Serial.printf("링버퍼 %lu묶음 / 기록 #%lu / 가장 오래된 #%lu / 다음 전송 #%lu (대기 시 끝 #%lu) / 미전송 %lu / 덮어써 버림 %lu\n",
                (unsigned long)ringCap, (unsigned long)w, (unsigned long)od, (unsigned long)ss, (unsigned long)se,
                (unsigned long)pendingCount(), (unsigned long)droppedRec);
  Serial.printf("WiFi %s / 요청 %lu회(성공 %lu) / 보낸 묶음 %lu / 이벤트 대기 %d (잃음 %lu)\n",
                txState == TX_OFF ? "꺼짐" : txState == TX_CONNECTING ? "연결 중" : "전송 중",
                (unsigned long)reqCnt, (unsigned long)okReqCnt, (unsigned long)sentRec, evCount, (unsigned long)evLost);
  Serial.printf("센서 %s / 버퍼넘침 묶음 %lu / 처리 밀림 %lu / 플래시 지우기 최대 %.1fms / 처리 최대 %.1fms / 쓰기 실패 %lu\n",
                sensorOk ? "정상" : "오류", (unsigned long)ovfBlocks, (unsigned long)lateBlocks, eraseUsMax / 1000.0f,
                computeUsMax / 1000.0f, (unsigned long)writeFails);
  Serial.printf("라이트슬립 %s / 깨움 INT1 %lu / 타이머 %lu / 슬립 비율 %.1f%% / CPU %luMHz / 남은 메모리 %lu (최저 %lu)\n",
                useSleep ? "켬" : "끔", (unsigned long)gpioWakes, (unsigned long)timerWakes, ratio, (unsigned long)getCpuFrequencyMhz(),
                (unsigned long)ESP.getFreeHeap(), (unsigned long)ESP.getMinFreeHeap());
}

void handleCmd(String s) {
  s.trim(); s.toLowerCase();
  if (!s.length()) return;
  if (s == "show") showStatus();
  else if (s == "flush") { if (txState == TX_OFF) { nextSendAt = millis(); lastHbMs = millis() - HEARTBEAT_MS; Serial.println("지금 전송 시도"); } else Serial.println("이미 전송 중"); }
  else if (s == "start") { if (state == ST_IDLE) goActive(9); else Serial.println("이미 동작 중"); }
  else if (s == "end")   { if (state == ST_ACTIVE) goIdle(9); else Serial.println("이미 대기 중"); }
  else if (s == "sleep off") { useSleep = false; Serial.println("라이트슬립 끔 (재부팅하면 원래대로)"); }
  else if (s == "sleep on")  { useSleep = USE_LIGHT_SLEEP; Serial.println(USE_LIGHT_SLEEP ? "라이트슬립 켬" : "이 펌웨어는 라이트슬립이 꺼진 설정이에요"); }
  else Serial.println("명령: show, flush, start, end, sleep on, sleep off");
}

void serviceSerial() {
  static String line;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') { handleCmd(line); line = ""; }
    else if (line.length() < 64) line += c;
  }
}

// ---------------- setup / loop
void setup() {
  setCpuFrequencyMhz(CPU_MHZ_IDLE);
  btStop();
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, LOW);
  Serial.setTxBufferSize(1024);
  Serial.begin(115200);
  delay(200);

  bootId = esp_random();
  crcInit();
  initTables();
  Serial.println();
  Serial.println("==== 런드리허브 진동 센서 (원본 수집) ====");
  Serial.printf("장치 %s / 서버 %s / 펌웨어 %s\n", DEVICE_NAME, SERVER_BASE, FW_VERSION);
  Serial.printf("boot_id %08lX / 재부팅 원인 %s / 라이트슬립 %s\n", (unsigned long)bootId, resetReasonStr(),
                USE_LIGHT_SLEEP ? "켬" : "끔");

  rawPart = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, (esp_partition_subtype_t)0x40, "rawbuf");
  if (!rawPart) {
    Serial.println("rawbuf 파티션 없음 - partitions.csv가 .ino와 같은 폴더에 있는지, Flash Size 4MB인지 확인");
    for (;;) delay(1000);
  }
  ringCap = (rawPart->size / SECTOR) * RECS_PER_SEC;
  Serial.printf("링버퍼 %lu묶음 (약 %lu분)\n", (unsigned long)ringCap, (unsigned long)(ringCap / 60));

  urlOk = parseUrl();
  if (!urlOk) Serial.println("SERVER_BASE 형식 오류 - https://호스트 형태여야 해요");

  esp_task_wdt_config_t wdt = { .timeout_ms = WDT_TIMEOUT_MS, .idle_core_mask = 0, .trigger_panic = true };
  if (esp_task_wdt_reconfigure(&wdt) != ESP_OK) esp_task_wdt_init(&wdt);
  esp_task_wdt_add(nullptr);

  pinMode(PIN_INT1, INPUT_PULLDOWN);
#if USE_LIGHT_SLEEP
  gpio_wakeup_enable((gpio_num_t)PIN_INT1, GPIO_INTR_HIGH_LEVEL);
  esp_sleep_enable_gpio_wakeup();
  esp_sleep_enable_timer_wakeup((uint64_t)WAKE_TIMER_MS * 1000ULL);
#endif

  WiFi.persistent(false);
  WiFi.setAutoReconnect(false);
  WiFi.mode(WIFI_OFF);

  xTaskCreatePinnedToCore(sendTask, "send", 16384, nullptr, 1, &sendTaskHandle, 0);

  pushEvent(EV_BOOT, 0, 0);
  nextSendAt = millis() + SEND_INTERVAL_MS;
  lastHbMs = millis() - HEARTBEAT_MS + 60000;   // 부팅 1분 뒤 첫 생존 신호 (설정 확인용)
}

void loop() {
  esp_task_wdt_reset();
  serviceSensor();     // FIFO 비우기
  processBlock();      // 1초 묶음: 플래시 기록 + 판정 (FIFO가 비어 있을 때 하므로 여유 약 160ms)
  serviceTx();         // 전송 일정
  serviceSerial();
  checkInt1();
  waitForNext();       // 라이트슬립은 여기 한 곳에서만
}
