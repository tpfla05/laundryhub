#include "serial_cmd.h"
#include "shared.h"
#include "events.h"
#include "ringbuf.h"
#include "sensor.h"
#include "detect.h"
#include "net.h"
#include "tx.h"
#include "power.h"
#include <esp_timer.h>

// ---------------- 시리얼 명령
void showStatus() {
  uint32_t now = millis();
  double ratio = 100.0 * (double)sleepUs / (double)esp_timer_get_time();
  portENTER_CRITICAL(&mux);
  uint32_t w = wrSeq, ss = sendSeq, se = sendEnd, od = oldestSeqLocked();
  portEXIT_CRITICAL(&mux);
  Serial.printf("장치 %s / FW %s / boot_id %08lX / 재부팅 원인 %s / 가동 %lu초\n", DEVICE_NAME, FW_VERSION,
                (unsigned long)bootId, resetReasonStr(), (unsigned long)(now / 1000));
  Serial.printf("상태 %s / 시작 %lu회 / 기준선 %.4fg (대기 기록 %d초) / 샘플링 %.2fHz\n",
                state == ST_IDLE ? "대기" : "동작", (unsigned long)cycles, baseRms, idleN, fsEst);
  Serial.printf("링버퍼 %lu묶음 / 기록 #%lu / 가장 오래된 #%lu / 다음 전송 #%lu (대기 시 끝 #%lu) / 미전송 %lu / 덮어써 버림 %lu\n",
                (unsigned long)ringCap, (unsigned long)w, (unsigned long)od, (unsigned long)ss, (unsigned long)se,
                (unsigned long)pendingCount(), (unsigned long)droppedRec);
  Serial.printf("WiFi %s / 요청 %lu회(성공 %lu) / 보낸 묶음 %lu / 이벤트 대기 %d (잃음 %lu)\n",
                txState == TX_OFF ? "꺼짐" : txState == TX_CONNECTING ? "연결 중" : "전송 중",
                (unsigned long)reqCnt, (unsigned long)okReqCnt, (unsigned long)sentRec, evCount, (unsigned long)evLost);
  Serial.printf("센서 %s / 버퍼넘침 묶음 %lu / 처리 밀림 %lu / 플래시 지우기 최대 %.1fms / 처리 최대 %.1fms / 쓰기 실패 %lu\n",
                sensorOk ? "정상" : "오류", (unsigned long)ovfBlocks, (unsigned long)lateBlocks, eraseUsMax / 1000.0f,
                computeUsMax / 1000.0f, (unsigned long)writeFails);
  Serial.printf("라이트슬립 %s / 깨움 INT1 %lu / 타이머 %lu / 슬립 비율 %.1f%% / CPU %luMHz / 남은 메모리 %lu (최저 %lu)\n",
                useSleep ? "켬" : "끔", (unsigned long)gpioWakes, (unsigned long)timerWakes, ratio, (unsigned long)getCpuFrequencyMhz(),
                (unsigned long)ESP.getFreeHeap(), (unsigned long)ESP.getMinFreeHeap());
}

static void handleCmd(String s) {
  s.trim(); s.toLowerCase();
  if (!s.length()) return;
  if (s == "show") showStatus();
  else if (s == "flush") { if (txState == TX_OFF) { nextSendAt = millis(); lastHbMs = millis() - HEARTBEAT_MS; Serial.println("지금 전송 시도"); } else Serial.println("이미 전송 중"); }
  else if (s == "start") { if (state == ST_IDLE) goActive(9); else Serial.println("이미 동작 중"); }
  else if (s == "end")   { if (state == ST_ACTIVE) goIdle(9); else Serial.println("이미 대기 중"); }
  else if (s == "sleep off") { useSleep = false; Serial.println("라이트슬립 끔 (재부팅하면 원래대로)"); }
  else if (s == "sleep on")  { useSleep = USE_LIGHT_SLEEP; Serial.println(USE_LIGHT_SLEEP ? "라이트슬립 켬" : "이 펌웨어는 라이트슬립이 꺼진 설정이에요"); }
  else Serial.println("명령: show, flush, start, end, sleep on, sleep off");
}

void serviceSerial() {
  static String line;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') { handleCmd(line); line = ""; }
    else if (line.length() < 64) line += c;
  }
}
