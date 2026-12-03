// 이벤트 대기열 (시작/탈수/종료/부팅) — 판정이 넣고, 전송 태스크가 서버로 보낸 뒤 지움
#pragma once
#include "types.h"

extern Event evq[EVQ_N];
extern volatile int evHead, evCount;
extern volatile uint32_t evNextId;
extern uint32_t evLost;

void pushEvent(uint8_t type, uint8_t code, uint32_t seq);
int  copyEvents(Event* dst, int maxN);
void ackEvents(uint32_t lastId);   // id <= lastId 인 이벤트 제거
