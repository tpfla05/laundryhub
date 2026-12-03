// 설정값 모음 — 동작 설정, 판정 규칙, 핀/센서, 링버퍼, 전송 상수
// 판정 규칙을 조정할 때는 이 파일과 detect.cpp만 보면 됨
#pragma once
#include <stdint.h>

// ================== 기기별·비밀 설정 → 같은 폴더의 secrets.h ==================
// DEVICE_NAME, SERVER_BASE, WIFI_SSID, WIFI_PASS, TOKEN 을 secrets.h에서 정의함 (깃에 올리지 않는 파일).
// 없으면 secrets.example.h를 secrets.h로 복사해서 값을 채울 것. 기기(washer-1~4)마다 DEVICE_NAME·SERVER_BASE만 바꿔서 업로드
#include "secrets.h"
#if !defined(DEVICE_NAME) || !defined(SERVER_BASE) || !defined(WIFI_SSID) || !defined(WIFI_PASS) || !defined(TOKEN)
#error "secrets.h에 DEVICE_NAME, SERVER_BASE, WIFI_SSID, WIFI_PASS, TOKEN 다섯 개가 모두 있어야 해요 (secrets.example.h 참고)"
#endif

// ================== 동작 설정 ==================
#define SEND_INTERVAL_MS  30000UL           // 전송 주기 (30초 — 서버에서 실시간 판정하려고 5분에서 줄임, fs-1.0)
#define KEEP_WIFI         0                 // 1이면 전송이 끝나도 WiFi를 끄지 않음 (30초마다 다시 연결하지 않게)
#define HEARTBEAT_MS      (30UL * 60 * 1000) // 생존 신호 주기 (30분)
#define USE_LIGHT_SLEEP   0                 // 0이면 라이트슬립 안 함 (2026-11-02 연속 수집용으로 끔. 다시 켜려면 1)
#define ALWAYS_REC        1                 // 1이면 판정과 상관없이 원본을 항상 전송 (START/SPIN/END는 이벤트로만 기록). 0이면 예전처럼 시작~종료만
#define LOG_STATUS_S      10                // 이 초마다 시리얼에 판정 상태 한 줄 (0이면 끔)

#define FW_VERSION "fs-1.3-feat"   // fs-1.3: 재시도 대기 최대 30초, WiFi는 세션마다 껐다 켬(KEEP_WIFI 0), 특징 POST는 세션당 한 번(밀렸을 때만 더). fs-1.2: 부팅 후 30초는 특징 계산 안 함. feature_only: 특징값만 보냄 (원본은 링버퍼에 기록만 — 특징 계산용). 원본까지 보내는 판은 feature_sensor (fs-1.1).
// 아래 설명은 feature_sensor와 같음: feature_sensor (raw_data_collect rc-1.2에서 갈라져 나옴). 특징값 계산·/feat 전송 추가, 원본 전송은 그대로. fs-1.1: 메모리 줄임(HTTPS 연결 실패 해결). 원본 없는 판은 feature_only (fs-1.1-feat)

// ================== 판정 규칙 ==================
//   기준선 = 대기 중 최근 15분 1초 rms의 하위 20%
//   시작 : 5초 평균 rms ≥ 기준선×1.2 가 20초 유지
//          → 시작 2분 전 원본부터 전송
//   탈수 : 26.7Hz(26.3~27.3Hz) 성분이 노이즈의 20배 이상인 2초 창이 최근 2분 중 90% 이상
//   종료①: 탈수 판정 후, 5초 평균 rms < 기준선×1.2 상태가 2분 지속 → 녹화는 계속, 이벤트(SPIN code 1)만 기록 (조용 구간마다 1번)
//   종료②: 5초 평균 rms < 기준선×1.2 상태가 30분 지속 → 녹화 종료
//   종료③: 시작 후 2시간 → 녹화 종료
//   노이즈 = 3~95Hz 칸 중 4칸마다 하나씩 고른 칸들의 중앙값
//   주파수 칸은 실제 샘플 간격으로 계산 (센서 실측 약 194Hz, 200Hz 아님)
//   (2026-10-26 기존 6사이클 시뮬레이션으로 정한 값)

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
#define SPIN_LO        26.3f
#define SPIN_HI        27.3f
#define SPIN_PROM      20.0f
#define SPIN_WIN       60       // 2초 창 60개 = 2분
#define SPIN_FRAC      0.9f
#define SPIN_RECENT    15       // 최근 30초
#define SPIN_LOW       0.2f
#define END1_S         120
// 이 센서는 라이트슬립 읽기 주기(30샘플)와 같은 주기 잡음(6.45Hz 배수)이 있어 대기·조용한 구간에서도
//         12.9Hz 부근이 20배를 넘을 수 있음 → 시작 직후엔 탈수 판정을 하지 않고, 종료①은 충분히 지난 뒤에만 허용
#define SPIN_MIN_ACTIVE_S 900   // 시작 후 15분까지는 탈수 판정 안 함 (지금까지 가장 짧은 사이클도 탈수는 20분 이후)
#define END1_MIN_ACTIVE_S 900   // 종료①은 시작 후 15분 이전엔 안 함
#define USE_END1          1     // 0이면 종료① 이벤트를 기록하지 않음
#define END2_S         1800
#define END3_MS        (2UL * 3600 * 1000)
#define REF_LO_HZ      3.0f
#define REF_HI_HZ      95.0f
#define REF_STEP       4
#define FS_DEFAULT     194.17f  // 실측 샘플링 (처음 값. 이후 묶음 간격으로 계속 보정)

// ---------------- 핀 / 센서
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

// 1초 rms 기록 (생존 신호로 보냄 → 놓친 시작·대기 진동 확인용). 칸 번호 = 묶음 seq % RMS_HIST_N
#define RMS_HIST_N 1800                 // 30분 (생존 신호 주기와 같게)

// ---------------- 전송
#define BATCH_REC    30     // POST 하나 약 37KB. 120(약 147KB)은 업로드가 느린 센서에서 30초 시간 초과로 계속 실패해 줄임 (rc-1.0)
#define EVQ_N        24
#define CPU_MHZ_IDLE 240    // 특징 계산(1분 창) 때문에 항상 240MHz (fs-1.0)
#define CPU_MHZ_TX   240
static const uint32_t RETRY_STEPS_MS[] = {10000, 20000, 30000};   // fs-1.3-feat: 실시간 판정용으로 최대 30초 (예전 최대 300초)
#define RETRY_STEPS_N (sizeof(RETRY_STEPS_MS) / sizeof(RETRY_STEPS_MS[0]))
#define WDT_TIMEOUT_MS           60000
#define WIFI_CONNECT_TIMEOUT_MS  15000
#define TCP_CONNECT_TIMEOUT_MS    8000
#define TLS_HANDSHAKE_TIMEOUT_S     10
#define HTTP_POST_TIMEOUT_MS     30000
#define POST_RETRY_N                3   // 원본 POST 실패 시 같은 세션 안에서 다시 보내는 횟수 (rc-1.2). 다 실패하면 세션 종료 → RETRY_STEPS_MS 대기
#define POST_RETRY_GAP_MS        2000   // 세션 안 재시도 사이 쉬는 시간
static_assert(TCP_CONNECT_TIMEOUT_MS + TLS_HANDSHAKE_TIMEOUT_S * 1000 + HTTP_POST_TIMEOUT_MS < WDT_TIMEOUT_MS,
              "POST 한 번의 시간 합이 워치독보다 커요");
