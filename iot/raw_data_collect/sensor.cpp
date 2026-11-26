#include "sensor.h"
#include "detect.h"   // havePrev (센서가 끊겼다 붙으면 2초 창을 새로 시작)
#include <Wire.h>

bool     sensorOk = false;
uint32_t lastInt1HighMs = 0;
uint32_t lateBlocks = 0;
static bool int1Warned = false;

// 1초 묶음 넘겨받기 (센서 읽기 → 처리)
int16_t  readyXYZ[REC_N * 3];
uint32_t readyT0, readyT1;
uint16_t readyOvf;
uint8_t  readyFlags;
bool     readyFlag = false;

// ---------------- ADXL345
static bool wr(uint8_t reg, uint8_t val) {
  Wire.beginTransmission(ADXL_ADDR); Wire.write(reg); Wire.write(val);
  return Wire.endTransmission() == 0;
}
static int rd(uint8_t reg) {
  Wire.beginTransmission(ADXL_ADDR); Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return -1;
  if (Wire.requestFrom((int)ADXL_ADDR, 1) != 1) return -1;
  return Wire.read();
}
static bool rdXYZ(int16_t* o) {
  Wire.beginTransmission(ADXL_ADDR); Wire.write(REG_DATAX0);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((int)ADXL_ADDR, 6) != 6) return false;
  uint8_t b[6];
  for (int i = 0; i < 6; i++) b[i] = Wire.read();
  o[0] = (int16_t)((b[1] << 8) | b[0]);
  o[1] = (int16_t)((b[3] << 8) | b[2]);
  o[2] = (int16_t)((b[5] << 8) | b[4]);
  return true;
}
static bool adxlInit() {
  if (rd(REG_DEVID) != 0xE5) return false;
  bool ok = true;
  ok &= wr(REG_POWER_CTL, 0x00);
  ok &= wr(REG_BW_RATE, VAL_BW_RATE);
  ok &= wr(REG_DATA_FORMAT, VAL_DATA_FORMAT);
  ok &= wr(REG_FIFO_CTL, 0x00);
  ok &= wr(REG_FIFO_CTL, 0x80 | FIFO_WATERMARK);
  ok &= wr(REG_INT_MAP, 0x00);
  ok &= wr(REG_INT_ENABLE, 0x02);
  ok &= wr(REG_POWER_CTL, VAL_POWER_CTL);
  return ok;
}
static bool sensorStillConfigured(const char*& why) {
  int v = rd(REG_DEVID);
  if (v < 0)     { why = "ID 읽기 실패"; return false; }
  if (v != 0xE5) { why = "ID 틀림"; return false; }
  if (rd(REG_POWER_CTL) != VAL_POWER_CTL)     { why = "측정 모드 꺼짐(설정 초기화)"; return false; }
  if (rd(REG_BW_RATE) != VAL_BW_RATE)         { why = "측정 속도 설정 바뀜"; return false; }
  if (rd(REG_DATA_FORMAT) != VAL_DATA_FORMAT) { why = "범위 설정 바뀜"; return false; }
  return true;
}

// ---------------- 센서 읽기 (FIFO 비우기만. 무거운 처리는 processBlock에서)
void serviceSensor() {
  static int16_t cur[REC_N * 3];
  static int cnt = 0;
  static uint32_t t0 = 0;
  static uint16_t fifoFull = 0;
  static bool recovered = false;
  static uint32_t lastSampleMs = 0, lastCheckMs = 0, lastTryMs = 0, lastErrMsgMs = 0;
  static bool firstTry = true;
  uint32_t now = millis();

  if (!sensorOk) {
    if (!firstTry && now - lastTryMs < 1000) return;
    firstTry = false;
    lastTryMs = now;
    Wire.end();
    Wire.begin(PIN_SDA, PIN_SCL, I2C_HZ);
    Wire.setTimeOut(20);
    if (!adxlInit()) {
      if (lastErrMsgMs == 0 || now - lastErrMsgMs > 5000) {
        lastErrMsgMs = now;
        Serial.println("[센서] 응답 없음 - 점퍼선(3V3, GND, SDA, SCL) 확인. 1초마다 재시도");
      }
      return;
    }
    sensorOk = true;
    cnt = 0; fifoFull = 0;
    recovered = (lastErrMsgMs != 0 || lastCheckMs != 0);
    havePrev = false;                    // 끊긴 앞뒤를 한 창으로 묶지 않음
    lastSampleMs = lastCheckMs = lastInt1HighMs = now;
    Serial.println("[센서] ADXL345 확인 - 측정 시작");
  }

  const char* why = nullptr;
  if (now - lastCheckMs >= CHECK_INTERVAL_MS) {
    lastCheckMs = now;
    const char* w = "";
    if (!sensorStillConfigured(w)) why = w;
  }

  for (int round = 0; !why && round < 4; round++) {
    int src = rd(REG_INT_SOURCE);
    int st = rd(REG_FIFO_STATUS);
    if (src < 0 || st < 0) { why = "버퍼 상태 읽기 실패"; break; }
    int n = st & 0x3F;
    if (n > 32) { why = "버퍼 개수 이상"; break; }
    if ((src & 0x01) || n >= 32) fifoFull++;
    if (n == 0) break;

    uint32_t tnow = millis();
    for (int k = 0; k < n; k++) {
      int16_t xyz[3];
      if (!rdXYZ(xyz)) { why = "샘플 읽기 실패"; break; }
      if (cnt == 0) t0 = tnow - (uint32_t)(n - 1 - k) * 5;
      cur[3 * cnt] = xyz[0]; cur[3 * cnt + 1] = xyz[1]; cur[3 * cnt + 2] = xyz[2];
      cnt++;
      lastSampleMs = tnow;
      if (cnt == REC_N) {
        if (readyFlag) lateBlocks++;     // 처리가 밀림 (정상이면 0)
        memcpy(readyXYZ, cur, sizeof(cur));
        readyT0 = t0; readyT1 = tnow; readyOvf = fifoFull;
        readyFlags = (fifoFull ? FLAG_OVERFLOW : 0) | (recovered ? FLAG_RECOVERED : 0);
        readyFlag = true;
        cnt = 0; fifoFull = 0; recovered = false;
      }
    }
    if (n < FIFO_WATERMARK) break;
  }

  if (!why && millis() - lastSampleMs > NO_DATA_MS) why = "새 샘플 없음";
  if (why) {
    Serial.printf("[센서] 오류: %s (덜 찬 묶음 %d개 버림) - 재연결 시도\n", why, cnt);
    cnt = 0; fifoFull = 0; sensorOk = false;
  }
}

void checkInt1() {
  if (!sensorOk) return;
  bool silent = millis() - lastInt1HighMs > INT1_SILENT_MS;
  if (silent && !int1Warned) {
    int1Warned = true;
    Serial.println("[센서] INT1 신호 없음 - 140ms 타이머로만 깨어남 (D33 배선 확인, 측정은 정상)");
  } else if (!silent && int1Warned) {
    int1Warned = false;
    Serial.println("[센서] INT1 감지 - 정상");
  }
}
