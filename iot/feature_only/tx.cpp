#include "tx.h"
#include "shared.h"
#include "events.h"
#include "ringbuf.h"
#include "net.h"
#include "feat.h"
#include <WiFi.h>

// 전송 일정 (메인 루프만 씀)
TxState  txState = TX_OFF;
uint32_t nextSendAt = 0, txStartMs = 0, failStreak = 0;
volatile uint32_t lastHbMs = 0;       // 전송 태스크가 씀

// ---------------- 전송 일정 (메인 루프)
static void wifiOff() { WiFi.disconnect(true); WiFi.mode(WIFI_OFF); }

static void finishTx(bool ok) {
  if (!(KEEP_WIFI && ok)) wifiOff();   // 성공했고 KEEP_WIFI면 WiFi를 켜 둠 (실패하면 껐다가 다시 연결)
  setCpuFrequencyMhz(CPU_MHZ_IDLE);
  uint32_t now = millis(), onMs = now - txStartMs;
  txState = TX_OFF;
  if (ok) {
    failStreak = 0;
    nextSendAt = now + SEND_INTERVAL_MS;
    Serial.printf("[전송] 완료 - WiFi 켜진 시간 %.1f초, 미전송 %lu묶음\n", onMs / 1000.0f, (unsigned long)pendingCount());
  } else {
    uint32_t i = failStreak < RETRY_STEPS_N ? failStreak : RETRY_STEPS_N - 1;
    uint32_t wait = RETRY_STEPS_MS[i];
    failStreak++;
    nextSendAt = now + wait;
    Serial.printf("[전송] 실패 %lu회째 - 미전송 %lu묶음 유지, %lu초 뒤 다시 (WiFi %.1f초)\n", (unsigned long)failStreak,
                  (unsigned long)pendingCount(), (unsigned long)(wait / 1000), onMs / 1000.0f);
  }
}

void serviceTx() {
  uint32_t now = millis();
  switch (txState) {
    case TX_OFF: {
      bool due = (int32_t)(now - nextSendAt) >= 0;
      bool wantData = due && (pendingCount() > 0 || evCount > 0 || featPending() > 0);
      bool wantHb = now - lastHbMs >= HEARTBEAT_MS;
      if (!wantData && !wantHb) return;
      if (!urlOk || strlen(WIFI_SSID) == 0) {
        Serial.println("[전송] WIFI_SSID 또는 SERVER_BASE 설정이 없어 전송 안 함");
        nextSendAt = now + SEND_INTERVAL_MS; lastHbMs = now;
        return;
      }
      txDoHb = wantHb;
      setCpuFrequencyMhz(CPU_MHZ_TX);
      if (KEEP_WIFI && WiFi.status() == WL_CONNECTED) {   // 이미 연결돼 있으면 바로 전송
        txStartMs = millis();
        txState = TX_CONNECTING;
        break;
      }
      WiFi.mode(WIFI_STA);
      WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
      WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
      WiFi.begin(WIFI_SSID, WIFI_PASS);
      txStartMs = millis();
      txState = TX_CONNECTING;
      Serial.printf("[WiFi] %s 연결 중... (미전송 %lu묶음%s)\n", WIFI_SSID, (unsigned long)pendingCount(),
                    wantHb ? ", 생존 신호" : "");
      break;
    }
    case TX_CONNECTING:
      if (WiFi.status() == WL_CONNECTED) {
        Serial.printf("[WiFi] 연결됨 %.1f초 / RSSI %d\n", (now - txStartMs) / 1000.0f, WiFi.RSSI());
        portENTER_CRITICAL(&mux); txTargetSeq = wrSeq; portEXIT_CRITICAL(&mux);
        txResult = -1;
        txState = TX_SENDING;
        xTaskNotifyGive(sendTaskHandle);
      } else if (now - txStartMs > WIFI_CONNECT_TIMEOUT_MS) {
        Serial.printf("[WiFi] %d초 안에 연결 못 함 (상태 %d)\n", WIFI_CONNECT_TIMEOUT_MS / 1000, (int)WiFi.status());
        {
          char t[16];
          snprintf(t, sizeof(t), "wifi_st%d", (int)WiFi.status());
          wifiFail++; noteFail(t, 0);
        }
        if (txDoHb) lastHbMs = now - HEARTBEAT_MS + RETRY_STEPS_MS[0];   // 생존 신호도 30초 뒤 다시
        finishTx(false);
      }
      break;
    case TX_SENDING:
      if (txResult >= 0) finishTx(txResult == 1);
      break;
  }
}
