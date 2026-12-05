#include "shared.h"
#include <esp_system.h>

uint32_t bootId;
portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;   // 아래 volatile 값들은 mux 안에서만 바꿈

const esp_partition_t* rawPart = nullptr;
uint32_t ringCap = 0;                 // 링버퍼 묶음 수
volatile uint32_t wrSeq = 0;          // 마지막으로 기록한 묶음 번호 (1부터)
volatile uint32_t sendSeq = 0;        // 다음에 보낼 묶음 (0 = 보낼 것 없음)
volatile uint32_t sendEnd = 0;        // 대기 상태에서 여기까지 보내면 끝
volatile State    state = ST_IDLE;
volatile uint32_t droppedRec = 0;     // 못 보내고 덮어쓴 묶음 수
volatile uint32_t lastSentSeq = 0;    // 서버가 받은 마지막 묶음 (같은 묶음을 두 번 보내지 않게)
uint32_t cycles = 0;                  // 시작 판정 횟수

const char* resetReasonStr() {
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON:   return "poweron";
    case ESP_RST_EXT:       return "ext";
    case ESP_RST_SW:        return "sw";
    case ESP_RST_PANIC:     return "panic";
    case ESP_RST_INT_WDT:   return "int_wdt";
    case ESP_RST_TASK_WDT:  return "task_wdt";
    case ESP_RST_WDT:       return "wdt";
    case ESP_RST_DEEPSLEEP: return "deepsleep";
    case ESP_RST_BROWNOUT:  return "brownout";
    case ESP_RST_SDIO:      return "sdio";
    default:                return "unknown";
  }
}
