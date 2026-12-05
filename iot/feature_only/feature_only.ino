/*
  런드리허브 — 특징값 전송 펌웨어 fs-1.1-feat (feature_only)
  feature_sensor(fs-1.1)에서 원본 전송만 뺀 판. 원본은 플래시 링버퍼에 기록만 함 (10초·1분 특징 계산에 씀)
  시작·탈수·종료 이벤트는 예전처럼 /raw로 (원본 없이 이벤트만) 보냄

  설명(동작, 파일 구성, 업로드 전 확인, 시리얼 명령, 전송 형식)은 같은 폴더의 README.md
  판정 규칙 설명과 값은 config.h
*/

#include <Arduino.h>
#include <WiFi.h>
#include <esp_sleep.h>
#include <esp_task_wdt.h>
#include <esp_partition.h>
#include <driver/gpio.h>

#include "config.h"
#include "shared.h"
#include "events.h"
#include "ringbuf.h"
#include "sensor.h"
#include "spectral.h"
#include "detect.h"
#include "net.h"
#include "tx.h"
#include "power.h"
#include "serial_cmd.h"
#include "feat.h"

// ---------------- setup / loop
void setup() {
  setCpuFrequencyMhz(CPU_MHZ_IDLE);
  btStop();
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, LOW);
  Serial.setTxBufferSize(1024);
  Serial.begin(115200);
  delay(200);

  bootId = esp_random();
  crcInit();
  initTables();
  featInit();                           // 특징 계산 작업 공간 (약 90KB) — WiFi 켜기 전에 잡아 둠
  Serial.println();
  Serial.println("==== 런드리허브 진동 센서 (특징값만) ====");
  Serial.printf("장치 %s / 서버 %s / 펌웨어 %s\n", DEVICE_NAME, SERVER_BASE, FW_VERSION);
  Serial.printf("boot_id %08lX / 재부팅 원인 %s / 라이트슬립 %s\n", (unsigned long)bootId, resetReasonStr(),
                USE_LIGHT_SLEEP ? "켬" : "끔");

  rawPart = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, (esp_partition_subtype_t)0x40, "rawbuf");
  if (!rawPart) {
    Serial.println("rawbuf 파티션 없음 - partitions.csv가 .ino와 같은 폴더에 있는지, Flash Size 4MB인지 확인");
    for (;;) delay(1000);
  }
  ringCap = (rawPart->size / SECTOR) * RECS_PER_SEC;
  Serial.printf("링버퍼 %lu묶음 (약 %lu분)\n", (unsigned long)ringCap, (unsigned long)(ringCap / 60));
#if ALWAYS_REC
  sendSeq = 1;                          // 연속 수집: 부팅 직후 첫 묶음부터 전송
  Serial.println("연속 수집 모드 (판정과 상관없이 원본 항상 전송)");
#endif

  urlOk = parseUrl();
  if (!urlOk) Serial.println("SERVER_BASE 형식 오류 - https://호스트 형태여야 해요");

  esp_task_wdt_config_t wdt = { .timeout_ms = WDT_TIMEOUT_MS, .idle_core_mask = 0, .trigger_panic = true };
  if (esp_task_wdt_reconfigure(&wdt) != ESP_OK) esp_task_wdt_init(&wdt);
  esp_task_wdt_add(nullptr);

  pinMode(PIN_INT1, INPUT_PULLDOWN);
#if USE_LIGHT_SLEEP
  gpio_wakeup_enable((gpio_num_t)PIN_INT1, GPIO_INTR_HIGH_LEVEL);
  esp_sleep_enable_gpio_wakeup();
  esp_sleep_enable_timer_wakeup((uint64_t)WAKE_TIMER_MS * 1000ULL);
#endif

  WiFi.persistent(false);
  WiFi.setAutoReconnect(false);
  WiFi.mode(WIFI_OFF);

  xTaskCreatePinnedToCore(sendTask, "send", 16384, nullptr, 1, &sendTaskHandle, 0);

  pushEvent(EV_BOOT, 0, 0);
  nextSendAt = millis() + SEND_INTERVAL_MS;
  lastHbMs = millis() - HEARTBEAT_MS + 60000;   // 부팅 1분 뒤 첫 생존 신호 (설정 확인용)
}

void loop() {
  esp_task_wdt_reset();
  serviceSensor();     // FIFO 비우기
  processBlock();      // 1초 묶음: 플래시 기록 + 판정 (FIFO가 비어 있을 때 하므로 여유 약 160ms)
  serviceTx();         // 전송 일정
  serviceSerial();
  checkInt1();
  waitForNext();       // 라이트슬립은 여기 한 곳에서만
}
