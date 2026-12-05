// 서버 전송 (전송 태스크, 코어 0) — TLS + POST /raw, /heartbeat
#pragma once
#include "types.h"

// 메인 루프 ↔ 전송 태스크
extern TaskHandle_t sendTaskHandle;
extern volatile int      txResult;     // -1 진행 중, 1 성공, 0 실패
extern volatile uint32_t txTargetSeq;
extern volatile bool     txDoHb;
extern uint32_t sentRec, reqCnt, okReqCnt;

// 전송 실패 기록 (부팅 후 누적, 생존 신호로 보냄 → 시리얼 없이 원인 확인용)
extern uint32_t wifiFail, connFail, bodyTimeout, bodyShort, noRespFail, httpErr;
extern uint32_t tlsNew, reuseDrop, postRetry;     // rc-1.2: 새 TLS 연결 수, 끊긴 재사용 연결 수, 세션 안 재시도 수
void noteFail(const char* what, uint32_t bytes);   // 마지막 실패 내용 기록

extern bool urlOk;

bool parseUrl();        // SERVER_BASE (https://호스트[:포트]) 해석
void sendTask(void*);   // xTaskCreatePinnedToCore로 띄움
