// 공용 상태 — 메인 루프(코어 1)와 전송 태스크(코어 0)가 같이 보는 값
// volatile 값들은 mux 안에서만 바꿈
#pragma once
#include "types.h"
#include <esp_partition.h>

extern uint32_t bootId;
extern portMUX_TYPE mux;

extern const esp_partition_t* rawPart;
extern uint32_t ringCap;              // 링버퍼 묶음 수
extern volatile uint32_t wrSeq;       // 마지막으로 기록한 묶음 번호 (1부터)
extern volatile uint32_t sendSeq;     // 다음에 보낼 묶음 (0 = 보낼 것 없음)
extern volatile uint32_t sendEnd;     // 대기 상태에서 여기까지 보내면 끝
extern volatile State    state;
extern volatile uint32_t droppedRec;  // 못 보내고 덮어쓴 묶음 수
extern volatile uint32_t lastSentSeq; // 서버가 받은 마지막 묶음 (같은 묶음을 두 번 보내지 않게)
extern uint32_t cycles;               // 시작 판정 횟수

const char* resetReasonStr();
