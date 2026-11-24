// 판정 — 1초 묶음마다 rms·주파수로 시작/탈수/종료를 판단 (규칙 값은 config.h)
#pragma once
#include "types.h"

extern float    fsEst;               // 실측 샘플링 (Hz)
extern float    baseRms;             // 기준선 (g)
extern int      idleN;               // 대기 기록 개수 (초)
extern uint32_t computeUsMax, ovfBlocks;
extern uint16_t rmsHistRing[RMS_HIST_N];   // 1초 rms 기록, 단위 0.00001g (0.01mg), 최대 0.655g
extern volatile uint32_t hbFromSeq;        // 다음 생존 신호에 넣을 첫 묶음
extern bool     havePrev;            // 2초 창 앞 1초가 있는지

void goActive(uint8_t reason);
void goIdle(uint8_t reason);
void processBlock();   // 1초 묶음 하나 처리: 플래시 기록 → rms → (2초마다) 주파수 → 판정
