// 서버 전송 (전송 태스크, 코어 0) — TLS + POST /raw, /heartbeat
#pragma once
#include "types.h"

// 메인 루프 ↔ 전송 태스크
extern TaskHandle_t sendTaskHandle;
extern volatile int      txResult;     // -1 진행 중, 1 성공, 0 실패
extern volatile uint32_t txTargetSeq;
extern volatile bool     txDoHb;
extern uint32_t sentRec, reqCnt, okReqCnt;

extern bool urlOk;

bool parseUrl();        // SERVER_BASE (https://호스트[:포트]) 해석
void sendTask(void*);   // xTaskCreatePinnedToCore로 띄움
