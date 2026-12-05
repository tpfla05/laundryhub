#include "events.h"
#include "shared.h"
#include <algorithm>

Event evq[EVQ_N];
volatile int evHead = 0, evCount = 0;
volatile uint32_t evNextId = 1;
uint32_t evLost = 0;

void pushEvent(uint8_t type, uint8_t code, uint32_t seq) {
  portENTER_CRITICAL(&mux);
  if (evCount == EVQ_N) { evHead = (evHead + 1) % EVQ_N; evCount--; evLost++; }
  Event& e = evq[(evHead + evCount) % EVQ_N];
  e.type = type; e.code = code; e.rsv = 0; e.seq = seq; e.ms = millis(); e.id = evNextId++;
  evCount++;
  portEXIT_CRITICAL(&mux);
  static const char* names[] = {"", "시작", "탈수판정", "종료", "부팅"};
  Serial.printf("[이벤트] %s code=%u seq=%lu\n", names[type], (unsigned)code, (unsigned long)seq);
}
int copyEvents(Event* dst, int maxN) {
  portENTER_CRITICAL(&mux);
  int n = std::min((int)evCount, maxN);
  for (int i = 0; i < n; i++) dst[i] = evq[(evHead + i) % EVQ_N];
  portEXIT_CRITICAL(&mux);
  return n;
}
void ackEvents(uint32_t lastId) {   // id <= lastId 인 이벤트 제거
  portENTER_CRITICAL(&mux);
  while (evCount > 0 && evq[evHead].id <= lastId) { evHead = (evHead + 1) % EVQ_N; evCount--; }
  portEXIT_CRITICAL(&mux);
}
