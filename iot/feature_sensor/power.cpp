#include "power.h"
#include "sensor.h"
#include "tx.h"
#include <esp_sleep.h>
#include <esp_timer.h>

bool     useSleep = USE_LIGHT_SLEEP;   // 시리얼 'sleep on/off'로 바꿔 볼 수 있음 (잡음 원인 확인용, 재부팅하면 원래대로)
uint32_t gpioWakes = 0, timerWakes = 0;
uint64_t sleepUs = 0;

// ---------------- 대기
void waitForNext() {
  if (readyFlag) return;                       // 처리할 묶음이 남아 있으면 바로
  bool int1High = digitalRead(PIN_INT1) == HIGH;
  if (int1High) lastInt1HighMs = millis();
  if (int1High && sensorOk) return;

  if (USE_LIGHT_SLEEP && useSleep && txState == TX_OFF && !int1High) {
    Serial.flush();
    int64_t t = esp_timer_get_time();
    esp_light_sleep_start();
    sleepUs += esp_timer_get_time() - t;
    if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_GPIO) { gpioWakes++; lastInt1HighMs = millis(); }
    else timerWakes++;
    return;
  }
  uint32_t t0 = millis();
  while (millis() - t0 < WAKE_TIMER_MS) {
    vTaskDelay(1);
    if (sensorOk && digitalRead(PIN_INT1) == HIGH) { gpioWakes++; lastInt1HighMs = millis(); return; }
  }
  timerWakes++;
}
