#include "net.h"
#include "shared.h"
#include "events.h"
#include "ringbuf.h"
#include "sensor.h"
#include "detect.h"
#include "tx.h"
#include <WiFi.h>
#include <esp_task_wdt.h>
#include <esp_partition.h>
#include <algorithm>

// 메인 루프 ↔ 전송 태스크
TaskHandle_t sendTaskHandle = nullptr;
volatile int      txResult = -1;
volatile uint32_t txTargetSeq = 0;
volatile bool     txDoHb = false;
uint32_t sentRec = 0, reqCnt = 0, okReqCnt = 0;

static char urlHost[96];
static uint16_t urlPort = 443;
bool urlOk = false;

static WiFiClientSecure tls;
static Out out;
static uint8_t recBuf[REC_SIZE];      // 전송 태스크 전용

// ---------------- 서버 주소 (https://호스트[:포트])
bool parseUrl() {
  const char* u = SERVER_BASE;
  if (strncmp(u, "https://", 8) != 0) return false;
  u += 8;
  const char* end = u + strcspn(u, "/");
  const char* colon = (const char*)memchr(u, ':', end - u);
  size_t hl = (colon ? colon : end) - u;
  if (hl == 0 || hl >= sizeof(urlHost)) return false;
  memcpy(urlHost, u, hl); urlHost[hl] = 0;
  urlPort = colon ? (uint16_t)atoi(colon + 1) : 443;
  return urlPort != 0;
}

// ---------------- HTTP POST (전송 태스크 전용)
static int readStatus(uint32_t deadline) {
  char line[48];
  int len = 0;
  while ((int32_t)(millis() - deadline) < 0) {
    if (!tls.available()) {
      if (!tls.connected()) break;
      vTaskDelay(pdMS_TO_TICKS(10));
      continue;
    }
    int c = tls.read();
    if (c < 0) continue;
    if (c == '\n') break;
    if (c != '\r' && len < (int)sizeof(line) - 1) line[len++] = (char)c;
  }
  line[len] = 0;
  const char* sp = strchr(line, ' ');
  if (strncmp(line, "HTTP/", 5) != 0 || !sp) return -1;
  return atoi(sp + 1);
}


// 본문은 emit으로 두 번 만듦 (한 번은 길이 세기, 한 번은 보내기). 결과: HTTP 코드, -1 응답 없음, -2 연결 실패
static int httpPost(const char* path, const char* ctype, EmitFn emit, void* ctx, size_t* outLen) {
  out.begin(nullptr, 0);
  emit(out, ctx);
  size_t bodyLen = out.total;
  if (outLen) *outLen = bodyLen;

  tls.stop();
  tls.setInsecure();
  tls.setHandshakeTimeout(TLS_HANDSHAKE_TIMEOUT_S);
  if (!tls.connect(urlHost, urlPort, TCP_CONNECT_TIMEOUT_MS)) {
    Serial.printf("[전송] 서버 연결 실패 (%s:%u)\n", urlHost, (unsigned)urlPort);
    tls.stop();
    return -2;
  }
  reqCnt++;
  out.begin(&tls, millis() + HTTP_POST_TIMEOUT_MS);
  char h[420];
  int k = snprintf(h, sizeof(h), "POST %s HTTP/1.1\r\nHost: %s", path, urlHost);
  if (urlPort != 443) k += snprintf(h + k, sizeof(h) - k, ":%u", (unsigned)urlPort);
  k += snprintf(h + k, sizeof(h) - k,
                "\r\nUser-Agent: laundryhub/%s\r\nContent-Type: %s\r\nngrok-skip-browser-warning: 1\r\n"
                "X-Device: %s\r\nX-Fw: %s\r\n", FW_VERSION, ctype, DEVICE_NAME, FW_VERSION);
  if (strlen(TOKEN)) k += snprintf(h + k, sizeof(h) - k, "X-Token: %s\r\n", TOKEN);
  k += snprintf(h + k, sizeof(h) - k, "Content-Length: %u\r\nConnection: close\r\n\r\n", (unsigned)bodyLen);
  out.put(h, k);
  emit(out, ctx);
  out.flush();
  if (!out.ok) {
    Serial.println("[전송] 본문 보내기 실패 또는 시간 초과");
    tls.stop();
    return -1;
  }
  int code = readStatus(out.deadline);
  tls.stop();
  return code;
}

// 원본 본문
static RawCtx rawCtx;

static void emitRaw(Out& o, void* p) {
  RawCtx* c = (RawCtx*)p;
  uint8_t hd[16];
  memcpy(hd, "LHR1", 4);
  memcpy(hd + 4, &bootId, 4);
  memcpy(hd + 8, &c->nowMs, 4);
  memcpy(hd + 12, &c->nrec, 2);
  memcpy(hd + 14, &c->nev, 2);
  o.put(hd, 16);
  for (int i = 0; i < c->nev; i++) {
    uint8_t e[12];
    e[0] = c->ev[i].type; e[1] = c->ev[i].code; e[2] = 0; e[3] = 0;
    memcpy(e + 4, &c->ev[i].seq, 4);
    memcpy(e + 8, &c->ev[i].ms, 4);
    o.put(e, 12);
  }
  for (uint32_t i = 0; i < c->nrec; i++) {
    if (!o.c) { o.total += REC_SIZE; continue; }       // 길이만 셀 때는 읽지 않음
    if (!o.ok) return;
    if (esp_partition_read(rawPart, recAddr(c->seq0 + i), recBuf, REC_SIZE) != ESP_OK) memset(recBuf, 0, REC_SIZE);
    o.put(recBuf, REC_SIZE);
    if ((i & 15) == 15) esp_task_wdt_reset();
  }
}

// 하트비트 본문 = 상태 JSON + 지난 신호 이후 1초 rms 기록 (16진수 4자리씩)
static char hbBody[640];
static HbCtx hbCtx;
static void emitHb(Out& o, void* p) {
  HbCtx* c = (HbCtx*)p;
  o.put(hbBody, strlen(hbBody));                       // '{ ... ,' 까지
  char t[64];
  int k = snprintf(t, sizeof(t), "\"rms_from\":%lu,\"rms_unit_g\":0.00001,\"rms_hex\":\"", (unsigned long)c->from);
  o.put(t, k);
  static const char HX[] = "0123456789ABCDEF";
  char q[4];
  for (uint32_t s = c->from; c->from && s <= c->to; s++) {
    uint16_t v = rmsHistRing[s % RMS_HIST_N];
    q[0] = HX[v >> 12]; q[1] = HX[(v >> 8) & 15]; q[2] = HX[(v >> 4) & 15]; q[3] = HX[v & 15];
    o.put(q, 4);
  }
  o.put("\"}", 2);
}

static bool postHeartbeat() {
  snprintf(hbBody, sizeof(hbBody),
           "{\"device\":\"%s\",\"fw\":\"%s\",\"boot_id\":\"%08lX\",\"uptime_ms\":%lu,\"state\":\"%s\","
           "\"pending\":%lu,\"dropped\":%lu,\"rssi\":%d,\"free_heap\":%lu,\"sensor_ok\":%s,"
           "\"reset_reason\":\"%s\",\"base_mg\":%.2f,\"cycles\":%lu,\"wr_seq\":%lu,\"ovf_blocks\":%lu,"
           "\"fs\":%.2f,\"erase_ms_max\":%.1f,\"compute_ms_max\":%.1f,",
           DEVICE_NAME, FW_VERSION, (unsigned long)bootId, (unsigned long)millis(),
           state == ST_IDLE ? "idle" : "active", (unsigned long)pendingCount(), (unsigned long)droppedRec,
           (int)WiFi.RSSI(), (unsigned long)ESP.getFreeHeap(), sensorOk ? "true" : "false",
           resetReasonStr(), baseRms * 1000.0f, (unsigned long)cycles, (unsigned long)wrSeq,
           (unsigned long)ovfBlocks, fsEst, eraseUsMax / 1000.0f, computeUsMax / 1000.0f);
  // rms 기록 범위: 지난번 보낸 다음 묶음 ~ 지금 (최대 RMS_HIST_N개, 넘친 앞부분은 버림)
  portENTER_CRITICAL(&mux);
  uint32_t to = wrSeq;
  portEXIT_CRITICAL(&mux);
  uint32_t from = hbFromSeq;
  if (to >= RMS_HIST_N && from < to - RMS_HIST_N + 1) from = to - RMS_HIST_N + 1;
  if (from > to) from = 0;                               // 보낼 기록 없음
  hbCtx.from = from; hbCtx.to = to;
  size_t len = 0;
  int code = httpPost("/heartbeat", "application/json", emitHb, &hbCtx, &len);
  if (code == 200) {
    if (from) hbFromSeq = to + 1;
    Serial.printf("[전송] 생존 신호 보냄 (rms 기록 %lu초, %u바이트)\n", from ? (unsigned long)(to - from + 1) : 0UL, (unsigned)len);
    return true;
  }
  Serial.printf("[전송] 생존 신호 실패 (%d)\n", code);
  return false;
}

// 원본 + 이벤트 한 번 보내기. 결과: 1 성공, 0 재시도 필요, 2 이번 묶음은 버림(400)
static int postRawOnce(uint32_t s, uint16_t n) {
  rawCtx.seq0 = s; rawCtx.nrec = n;
  rawCtx.nev = copyEvents(rawCtx.ev, EVQ_N);
  rawCtx.nowMs = millis();
  size_t len = 0;
  uint32_t t0 = millis();
  int code = httpPost("/raw", "application/octet-stream", emitRaw, &rawCtx, &len);
  if (code == 200) {
    if (rawCtx.nev) ackEvents(rawCtx.ev[rawCtx.nev - 1].id);
    Serial.printf("[전송] 원본 %u묶음 #%lu~#%lu + 이벤트 %u개 (%u바이트, %.1f초)\n", n, (unsigned long)s,
                  (unsigned long)(s + n - 1), rawCtx.nev, (unsigned)len, (millis() - t0) / 1000.0f);
    return 1;
  }
  if (code == 400) {             // 다시 보내도 같은 결과 → 묶음과 이벤트 모두 버림
    if (rawCtx.nev) ackEvents(rawCtx.ev[rawCtx.nev - 1].id);
    Serial.println("[전송] 400 잘못된 데이터 - 이 묶음은 버림");
    return 2;
  }
  if (code == -1)       Serial.println("[전송] 응답 없음 (시간 초과 또는 연결 끊김)");
  else if (code == 403) Serial.println("[전송] 403 토큰 불일치 - TOKEN 확인");
  else if (code > 0)    Serial.printf("[전송] 응답 %d - 서버·ngrok 실행 확인\n", code);
  return 0;
}

void sendTask(void*) {
  for (;;) {
    ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    esp_task_wdt_add(nullptr);
    uint32_t target = txTargetSeq;
    bool ok = true;

    for (;;) {
      // 보낼 범위 정하기
      portENTER_CRITICAL(&mux);
      uint32_t lim = (state == ST_ACTIVE) ? target : sendEnd;
      if (state == ST_IDLE && sendSeq && sendSeq > sendEnd) sendSeq = 0;
      uint32_t s = sendSeq;
      bool wrapped = wrSeq + 4 > ringCap;
      uint32_t safeFrom = wrapped ? oldestSeqLocked() + SEND_SAFE : 1;
      if (s && s < safeFrom && safeFrom <= lim) { droppedRec += safeFrom - s; sendSeq = safeFrom; s = safeFrom; }
      int evn = evCount;
      portEXIT_CRITICAL(&mux);

      if (s == 0 || s > lim) {
        if (evn > 0) {                       // 원본 없이 이벤트만 남았으면 보냄
          if (postRawOnce(1, 0) == 0) ok = false;
          esp_task_wdt_reset();
        }
        break;
      }
      uint16_t n = (uint16_t)std::min<uint32_t>(BATCH_REC, lim - s + 1);
      int r = postRawOnce(s, n);
      esp_task_wdt_reset();
      if (r == 0) { ok = false; break; }
      portENTER_CRITICAL(&mux);
      if (sendSeq == s) sendSeq = s + n;
      if (s + n - 1 > lastSentSeq) lastSentSeq = s + n - 1;
      if (state == ST_IDLE && sendSeq > sendEnd) sendSeq = 0;
      portEXIT_CRITICAL(&mux);
      if (r == 1) { sentRec += n; okReqCnt++; }
    }

    if (txDoHb) {
      if (postHeartbeat()) { lastHbMs = millis(); okReqCnt++; }
      esp_task_wdt_reset();
    }
    esp_task_wdt_delete(nullptr);
    txResult = ok ? 1 : 0;
  }
}
