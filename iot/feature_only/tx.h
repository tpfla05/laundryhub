// 전송 일정 (메인 루프) — 언제 WiFi를 켜고 전송 태스크를 깨울지
#pragma once
#include "types.h"

extern TxState  txState;
extern uint32_t nextSendAt, txStartMs, failStreak;
extern volatile uint32_t lastHbMs;    // 전송 태스크가 씀

void serviceTx();
