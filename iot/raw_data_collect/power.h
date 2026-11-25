// 대기 / 라이트슬립 — 라이트슬립은 waitForNext 한 곳에서만
#pragma once
#include "types.h"

extern bool     useSleep;   // 시리얼 'sleep on/off'로 바꿔 볼 수 있음 (잡음 원인 확인용, 재부팅하면 원래대로)
extern uint32_t gpioWakes, timerWakes;
extern uint64_t sleepUs;

void waitForNext();
