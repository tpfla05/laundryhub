// 특징값 계산 (순수 C++ — 아두이노 없이도 컴파일됨. PC에서 파이썬 fw_features.py와 같은지 시험할 수 있게)
//
// 창 나누기 (묶음 번호 seq 기준, 묶음 = 200샘플 ≈ 1초)
//   1초  : 묶음마다           → rms(3축 크기의 표준편차), 최대 충격(중력 기준 수평·수직 편차의 최대)
//   10초 : seq % 10 == 0 에서 끝나는 10묶음 → 수평 26.8Hz 세기(잡음 바닥 대비), 수직 40~70Hz 에너지(잡음선 제외)
//   1분  : seq % 60 == 0 에서 끝나는 60묶음 → 단계 모델 특징 21개
//   10초·1분은 묶음 시작 시각 간격이 모두 900~1200ms일 때만 계산
//   샘플링 = 200 × (묶음 수 - 1) ÷ (마지막 t0 - 첫 t0)
// 주파수 계산은 scipy.signal.welch 기본값과 같게: 주기 hann 창, 50% 겹침, 구간마다 평균 빼기, 밀도 단위, 한쪽 스펙트럼
// 필요한 주파수 칸만 직접 DFT로 계산 (구간 길이가 2의 거듭제곱이 아니라서)
#pragma once
#include <stdint.h>

#define FM_BLOCK_N     200
#define FM_TEN_BLOCKS  10
#define FM_MIN_BLOCKS  60
#define FM_GRAV_KEEP   60
#define FM_N_MINUTE    21
#define FM_MAX_M       1700                       // 8초 구간 최대 길이 (샘플링 212Hz까지)
#define FM_MAX_SAMPLES (FM_MIN_BLOCKS * FM_BLOCK_N)
#define FM_MAX_BINS    900

// 1분 특징 순서 (fw_features.MINUTE_COLUMNS와 같음)
extern const char* const FM_MINUTE_NAMES[FM_N_MINUTE];

// 원본 샘플 가져오기: 창 안 start번째 샘플부터 count개를 dst에 x,y,z 순서로 (int16 count*3개)
typedef void (*FmFetch)(void* ctx, int start, int count, int16_t* dst);

// 계산용 작업 공간 (약 33KB). 펌웨어는 계산할 때만 잡고 끝나면 풀어 줌 (HTTPS 연결에 메모리를 비켜 주려고)
// 메모리를 아끼려고: 주파수 계산은 채널(축)을 하나씩 따로 계산하고(원본을 채널 수만큼 다시 읽음),
// IQR은 1분치를 정렬해 두지 않고 원본을 여러 번 훑어 순위값을 찾음(기수 선택, 결과는 정렬과 같음)
#define FM_CHUNK 256
#define FM_HIST_BITS 11
struct FmScratch {
  float*    seg;      // FM_MAX_M        (한 채널 한 구간)
  float*    cosT;     // FM_MAX_M
  float*    sinT;     // FM_MAX_M
  int16_t*  chunk;    // FM_CHUNK * 3
  uint16_t* hist;     // 1 << FM_HIST_BITS
  float*    psd;      // FM_MAX_BINS
  float*    tmp;      // FM_MAX_BINS
  int       tableM;   // cos/sin 표가 만들어진 구간 길이 (0 = 없음)
  void*     block;    // 한 덩어리로 잡은 메모리
};
bool fmScratchAlloc(FmScratch& s);   // 실패하면 false (한 덩어리 약 33KB)
void fmScratchFree(FmScratch& s);

// 1초
void fmSecond(const int16_t* xyz, const float g[3], float* rms, float* peak);

// 중력 방향 기록 (10초 창마다 축별 중앙값 하나씩, 최근 60개)
struct FmGravity {
  float hist[FM_GRAV_KEEP][3];
  int   n, pos;
  float now[3];                  // 기록들의 축별 중앙값 (n > 0일 때만 유효)
  void reset() { n = 0; pos = 0; }
  void push(const float med[3]);
  void current(const int16_t* block, float g[3]) const;   // 기록이 없으면 이 묶음의 축별 평균
};
// 축별 중앙값 (짝수 개면 가운데 두 값의 평균). work: n개 int16
void fmAxisMedians(const int16_t* xyz, int n, float out[3], int16_t* work);

// 10초 창 (n샘플, fetch로 가져옴) → spin, rinse
bool fmTen(FmFetch fetch, void* ctx, int n, float fs, float* spin, float* rinse, FmScratch& s);
// 1분 창 → 특징 21개
bool fmMinute(FmFetch fetch, void* ctx, int n, float fs, float out[FM_N_MINUTE], FmScratch& s);

// 창 판정 도우미
bool  fmContiguous(const uint32_t* t0, int n);    // 묶음 시작 간격이 모두 900~1200ms
float fmRate(const uint32_t* t0, int n);

// ---------------------------------------------------------------- 창 관리 (1초는 바로, 10초·1분은 작업으로 넘김)
struct FmTenJob {           // 원본은 1분 창처럼 fetch로 다시 읽음 (펌웨어: 플래시 링버퍼)
  uint32_t firstSeq, t0;
  float    fs;
};
struct FmMinJob {
  uint32_t firstSeq, t0;
  float    fs;
};
enum { FM_JOB_TEN = 1, FM_JOB_MIN = 2 };

// 중력용 10초 창 원본 읽기: firstSeq부터 시작하는 창의 start번째 샘플부터 count개 (펌웨어: 플래시 링버퍼)
typedef void (*FmSeqFetch)(void* ctx, uint32_t firstSeq, int start, int count, int16_t* dst);

struct FmPipe {
  FmGravity grav;
  FmSeqFetch medFetch;           // reset 전에 넣어 둘 것
  void*    medCtx;
  int16_t  medChunk[FM_CHUNK * 3];
  uint32_t tenSeq[FM_TEN_BLOCKS], tenT0[FM_TEN_BLOCKS];
  int      tenN;
  uint32_t minSeq[FM_MIN_BLOCKS], minT0[FM_MIN_BLOCKS];   // 최근 60묶음 (원형)
  int      minN, minPos;
  uint32_t lastSeq;
  bool     haveLast;
  int16_t  medWork[FM_TEN_BLOCKS * FM_BLOCK_N];
  void reset();
  // 묶음 하나 → 1초 값. 결과 비트: FM_JOB_TEN이면 ten에 10초 작업, FM_JOB_MIN이면 mn에 1분 작업
  int push(uint32_t seq, uint32_t t0, const int16_t* xyz, float* rms, float* peak, FmTenJob* ten, FmMinJob* mn);
};
