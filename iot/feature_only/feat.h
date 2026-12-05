// 특징값 — 1초·10초·1분 특징을 계산해 대기열에 쌓고, 전송 태스크가 /feat로 보냄
//   1초  : 메인 루프(코어 1)에서 바로 계산 (가벼움)
//   10초·1분 : 특징 태스크(코어 0)에서 계산. 1분 창은 플래시 링버퍼에서 원본을 다시 읽음
// 계산 정의는 featmath.h (서버의 fw_features.py와 같음)
#pragma once
#include "types.h"
#include "featmath.h"

struct FeatSec { uint32_t seq, t0; float rms, peak; };
struct FeatTen { uint32_t seq, t0; float fs, spin, rinse; };
struct FeatMin { uint32_t seq, t0; float fs; float v[FM_N_MINUTE]; };

// 부팅 후 이 시간 동안은 특징을 계산하지 않음 (전원 켜기·케이스 닫기 같은 손 조작 충격을 빼고,
// 중력 방향 기록을 센서가 자리 잡은 뒤부터 쌓으려고). 원본 기록은 그대로. 서버 fw_features.WARMUP_MS와 같아야 함
#define FEAT_WARMUP_MS 30000

// 대기열 크기 (가득 차면 새 값을 버리고 셈. 보내는 중인 값이 바뀌지 않게)
#define FEAT_SEC_N 600     // 10분 (서버가 10분 넘게 못 받으면 1초 값은 버림. 원본은 링버퍼에 30분치)
#define FEAT_TEN_N 180
#define FEAT_MIN_N 30
// POST 하나에 넣는 최대 개수
#define FEAT_POST_SEC 300
#define FEAT_POST_TEN 30
#define FEAT_POST_MIN 5

extern bool     featReady;                 // 작업 공간 잡기 성공
extern uint32_t featDropSec, featDropTen, featDropMin, featBusyTen, featBusyMin, featFailMin;
extern uint32_t featMinMsMax, featTenMsMax, featAllocFail;

void featInit();                                             // setup에서 (WiFi 켜기 전)
void featLockTake();                                         // 전송 세션 시작 (10초·1분 계산이 끝날 때까지 기다림)
void featLockGive();                                         // 전송 세션 끝
void featOnBlock(uint32_t seq, uint32_t t0, const int16_t* xyz);   // processBlock에서 묶음 기록 직후
uint32_t featPending();                                      // 안 보낸 기록 수

// 전송 (전송 태스크 전용)
struct FeatCtx { int nSec, nTen, nMin; uint32_t nowMs; uint32_t drop[6], msMax[2]; };   // 본문을 두 번 만들 때 같은 값이 되게 미리 찍어 둠
void featSnapshot(FeatCtx& c);           // 이번 POST에 넣을 개수 정하기
void emitFeat(Out& o, void* ctx);        // JSON 본문
void featAck(const FeatCtx& c);          // 보낸 만큼 대기열에서 지움
