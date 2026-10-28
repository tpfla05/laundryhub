// ADXL345 센서 — FIFO를 비워 1초 묶음(200샘플)을 만들고 detect로 넘김
#pragma once
#include "types.h"

extern bool     sensorOk;
extern uint32_t lastInt1HighMs;
extern uint32_t lateBlocks;

// 1초 묶음 넘겨받기 (센서 읽기 → processBlock). readyFlag가 true인 동안 묶음이 준비된 상태
extern int16_t  readyXYZ[REC_N * 3];
extern uint32_t readyT0, readyT1;
extern uint16_t readyOvf;
extern uint8_t  readyFlags;
extern bool     readyFlag;

void serviceSensor();   // FIFO 비우기만. 무거운 처리는 processBlock에서
void checkInt1();
