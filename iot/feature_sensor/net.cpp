#include "net.h"
#include "shared.h"
#include "events.h"
#include "ringbuf.h"
#include "sensor.h"
#include "detect.h"
#include "tx.h"
#include "feat.h"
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

// 전송 실패 기록
uint32_t wifiFail = 0, connFail = 0, bodyTimeout = 0, bodyShort = 0, noRespFail = 0, httpErr = 0;
uint32_t tlsNew = 0, reuseDrop = 0, postRetry = 0;   // rc-1.2: 새 TLS 연결 수, 재사용 연결이 끊겨 새로 연결한 수, 세션 안 재시도 수
static char lastErr[24] = "";
static uint32_t lastErrMs = 0, lastErrBytes = 0;
static int lastErrRssi = 0, lastTlsErr = 0;
void noteFail(const char* what, uint32_t bytes) {
  strlcpy(lastErr, what, sizeof(lastErr));
  lastErrMs = millis();
  lastErrRssi = WiFi.status() == WL_CONNECTED ? WiFi.RSSI() : 0;
  lastErrBytes = bytes;
}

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
// 대소문자 무시하고 s 안에 w가 있는지
static bool hasWord(const char* s, const char* w) {
  size_t n = strlen(w);
  for (; *s; s++) if (strncasecmp(s, w, n) == 0) return true;
  return false;
}

// 한 줄 읽기 (\r 제외, \n에서 끝). 결과: 읽은 길이, -1 시간 초과·연결 끊김
static int readLine(char* line, int cap, uint32_t deadline) {
  int len = 0;
  while ((int32_t)(millis() - deadline) < 0) {
    if (!tls.available()) {
      if (!tls.connected()) break;
      vTaskDelay(pdMS_TO_TICKS(10));
      continue;
    }
    int c = tls.read();
    if (c < 0) continue;
    if (c == '\n') { line[len] = 0; return len; }
    if (c != '\r' && len < cap - 1) line[len++] = (char)c;
  }
  line[len] = 0;
  return -1;
}

// 응답 읽기: 상태 줄 + 헤더 + 본문(버림). 다음 요청에 연결을 다시 쓸 수 있으면 *reusable = true
// 결과: HTTP 코드, -1 응답 없음
static int readResponse(uint32_t deadline, bool* reusable) {
  *reusable = false;
  char line[96];
  if (readLine(line, sizeof(line), deadline) < 0) return -1;
  const char* sp = strchr(line, ' ');
  if (strncmp(line, "HTTP/", 5) != 0 || !sp) return -1;
  int code = atoi(sp + 1);
  bool http11 = strncmp(line, "HTTP/1.1", 8) == 0;
  long clen = -1;
  bool connClose = !http11, chunked = false;
  for (;;) {                                          // 헤더
    int n = readLine(line, sizeof(line), deadline);
    if (n < 0) return code;                           // 헤더 도중 끊김 → 코드는 받았으니 그대로, 재사용 안 함
    if (n == 0) break;
    if (strncasecmp(line, "Content-Length:", 15) == 0) clen = atol(line + 15);
    else if (strncasecmp(line, "Transfer-Encoding:", 18) == 0 && hasWord(line + 18, "chunked")) chunked = true;
    else if (strncasecmp(line, "Connection:", 11) == 0) {
      if (hasWord(line + 11, "close")) connClose = true;
      else if (hasWord(line + 11, "keep-alive")) connClose = false;
    }
  }
  if (clen < 0 || chunked) return code;               // 본문 끝을 알 수 없음 → 재사용 안 함
  while (clen > 0 && (int32_t)(millis() - deadline) < 0) {   // 본문 버리기 (다음 응답과 섞이지 않게)
    if (!tls.available()) {
      if (!tls.connected()) return code;
      vTaskDelay(pdMS_TO_TICKS(10));
      continue;
    }
    if (tls.read() >= 0) clen--;
  }
  *reusable = clen == 0 && !connClose;
  return code;
}

// 한 번 보내기. 결과: HTTP 코드, -1 응답 없음(본문 실패 포함), -2 연결 실패, -3 다시 쓰던 연결이 이미 끊겨 있었음
// fresh=false면 열려 있는 연결을 다시 씀. *usedOld = 실제로 기존 연결을 썼는지
static int httpPostOnce(const char* path, const char* ctype, EmitFn emit, void* ctx, size_t bodyLen,
                        bool fresh, bool* usedOld) {
  *usedOld = !fresh && tls.connected();
  if (!*usedOld) {
    tls.stop();
    tls.setInsecure();
    tls.setHandshakeTimeout(TLS_HANDSHAKE_TIMEOUT_S);
    if (!tls.connect(urlHost, urlPort, TCP_CONNECT_TIMEOUT_MS)) {
      char eb[8];
      lastTlsErr = tls.lastError(eb, sizeof(eb));
      connFail++;
      noteFail("conn", 0);
      Serial.printf("[전송] 서버 연결 실패 (%s:%u, TLS 오류 %d)\n", urlHost, (unsigned)urlPort, lastTlsErr);
      tls.stop();
      return -2;
    }
    tlsNew++;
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
  k += snprintf(h + k, sizeof(h) - k, "Content-Length: %u\r\nConnection: keep-alive\r\n\r\n", (unsigned)bodyLen);
  out.put(h, k);
  emit(out, ctx);
  out.flush();
  if (!out.ok) {
    if (*usedOld && out.sent == 0) { tls.stop(); return -3; }   // 끊긴 연결에 첫 조각부터 못 씀 → 실패로 세지 않음
    if (out.why == 1) { bodyTimeout++; noteFail("body_timeout", out.sent); }
    else              { bodyShort++;   noteFail("body_short", out.sent); }
    Serial.printf("[전송] 본문 보내기 %s (%u / %u바이트 보냄)\n", out.why == 1 ? "시간 초과" : "실패(쓰기 안 됨)",
                  (unsigned)out.sent, (unsigned)(k + bodyLen));
    tls.stop();
    return -1;
  }
  bool reusable = false;
  int code = readResponse(out.deadline, &reusable);
  if (code < 0) {
    tls.stop();
    if (*usedOld) return -3;                         // 기존 연결이 응답 없이 끊김 → 새 연결로 다시 (실패로 세지 않음)
    noRespFail++; noteFail("noresp", out.sent);
    return -1;
  }
  if (code != 200) {
    char t[12];
    snprintf(t, sizeof(t), "http%d", code);
    httpErr++; noteFail(t, out.sent);
  }
  if (!reusable) tls.stop();
  return code;
}

// 본문은 emit으로 두 번 만듦 (한 번은 길이 세기, 한 번은 보내기). 결과: HTTP 코드, -1 응답 없음, -2 연결 실패
// 열려 있는 연결을 먼저 다시 쓰고(keep-alive), 그 연결이 끊겨 있었으면 새 연결로 한 번 더 보냄
static int httpPost(const char* path, const char* ctype, EmitFn emit, void* ctx, size_t* outLen) {
  out.begin(nullptr, 0);
  emit(out, ctx);
  size_t bodyLen = out.total;
  if (outLen) *outLen = bodyLen;

  bool usedOld = false;
  int code = httpPostOnce(path, ctype, emit, ctx, bodyLen, false, &usedOld);
  if (code == -3) {
    reuseDrop++;
    Serial.println("[전송] 다시 쓰던 연결이 끊겨 있음 - 새로 연결해서 보냄");
    esp_task_wdt_reset();
    code = httpPostOnce(path, ctype, emit, ctx, bodyLen, true, &usedOld);   // 새 연결이라 -3은 안 나옴
  }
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
static char hbBody[1400];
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
           "\"fs\":%.2f,\"erase_ms_max\":%.1f,\"compute_ms_max\":%.1f,"
           "\"tx_req\":%lu,\"tx_ok\":%lu,\"wifi_fail\":%lu,\"conn_fail\":%lu,\"body_timeout\":%lu,\"body_short\":%lu,"
           "\"noresp\":%lu,\"http_err\":%lu,\"last_err\":\"%s\",\"last_err_ago_s\":%ld,\"last_err_rssi\":%d,"
           "\"last_err_bytes\":%lu,\"tls_err\":%d,\"min_heap\":%lu,\"tls_new\":%lu,\"reuse_drop\":%lu,\"post_retry\":%lu,"
           "\"feat_ok\":%s,\"feat_q\":%lu,\"feat_drop\":\"%lu/%lu/%lu\",\"feat_busy\":\"%lu/%lu\",\"feat_fail_min\":%lu,"
           "\"feat_ms_max\":\"%lu/%lu\",",
           DEVICE_NAME, FW_VERSION, (unsigned long)bootId, (unsigned long)millis(),
           state == ST_IDLE ? "idle" : "active", (unsigned long)pendingCount(), (unsigned long)droppedRec,
           (int)WiFi.RSSI(), (unsigned long)ESP.getFreeHeap(), sensorOk ? "true" : "false",
           resetReasonStr(), baseRms * 1000.0f, (unsigned long)cycles, (unsigned long)wrSeq,
           (unsigned long)ovfBlocks, fsEst, eraseUsMax / 1000.0f, computeUsMax / 1000.0f,
           (unsigned long)reqCnt, (unsigned long)okReqCnt, (unsigned long)wifiFail, (unsigned long)connFail,
           (unsigned long)bodyTimeout, (unsigned long)bodyShort, (unsigned long)noRespFail, (unsigned long)httpErr,
           lastErr, lastErrMs ? (long)((millis() - lastErrMs) / 1000) : -1L, lastErrRssi,
           (unsigned long)lastErrBytes, lastTlsErr, (unsigned long)ESP.getMinFreeHeap(),
           (unsigned long)tlsNew, (unsigned long)reuseDrop, (unsigned long)postRetry,
           featReady ? "true" : "false", (unsigned long)featPending(), (unsigned long)featDropSec,
           (unsigned long)featDropTen, (unsigned long)featDropMin, (unsigned long)featBusyTen, (unsigned long)featBusyMin,
           (unsigned long)featFailMin, (unsigned long)featTenMsMax, (unsigned long)featMinMsMax);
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

// 실패하면 세션을 끝내지 않고 POST_RETRY_N번까지 POST_RETRY_GAP_MS 쉬었다 다시 보냄 (rc-1.2)
// 그래도 실패하면 0 → 세션 종료, tx.cpp의 재시도 대기(30초→60초→…)로 넘어감
static int postRawRetry(uint32_t s, uint16_t n) {
  int r = postRawOnce(s, n);
  esp_task_wdt_reset();
  for (int a = 1; r == 0 && a <= POST_RETRY_N; a++) {
    if (WiFi.status() != WL_CONNECTED) break;          // WiFi가 끊겼으면 여기서 다시 보내도 소용없음
    Serial.printf("[전송] %lu초 뒤 다시 보냄 (%d/%d)\n", (unsigned long)(POST_RETRY_GAP_MS / 1000), a, POST_RETRY_N);
    vTaskDelay(pdMS_TO_TICKS(POST_RETRY_GAP_MS));
    postRetry++;
    r = postRawOnce(s, n);
    esp_task_wdt_reset();
  }
  return r;
}

// 특징값 보내기 (원본보다 먼저 — 서버 실시간 판정용). 결과: false면 세션 실패
static FeatCtx featCtx;
static bool postFeatures() {
  for (int round = 0; round < 12; round++) {         // 한 세션에 최대 12번 (밀린 게 많을 때)
    featSnapshot(featCtx);
    if (featCtx.nSec + featCtx.nTen + featCtx.nMin == 0) return true;
    size_t len = 0;
    uint32_t t0 = millis();
    int code = httpPost("/feat", "application/json", emitFeat, &featCtx, &len);
    esp_task_wdt_reset();
    if (code == 200 || code == 400) {                 // 400 = 다시 보내도 같음 → 버림
      featAck(featCtx);
      if (code == 200) okReqCnt++;
      Serial.printf("[전송] 특징 1초 %d · 10초 %d · 1분 %d (%u바이트, %.1f초)%s\n", featCtx.nSec, featCtx.nTen,
                    featCtx.nMin, (unsigned)len, (millis() - t0) / 1000.0f, code == 400 ? " - 400 버림" : "");
      continue;
    }
    Serial.printf("[전송] 특징 실패 (%d)\n", code);
    return false;
  }
  return true;
}

void sendTask(void*) {
  for (;;) {
    ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    featLockTake();                                    // 특징 계산 공간(약 33KB)이 풀릴 때까지 — HTTPS 연결에 메모리가 필요함
    esp_task_wdt_add(nullptr);
    uint32_t target = txTargetSeq;
    bool ok = postFeatures();

    for (; ok;) {
      // 보낼 범위 정하기
      portENTER_CRITICAL(&mux);
      uint32_t lim = (ALWAYS_REC || state == ST_ACTIVE) ? target : sendEnd;
      if (!ALWAYS_REC && state == ST_IDLE && sendSeq && sendSeq > sendEnd) sendSeq = 0;
      uint32_t s = sendSeq;
      bool wrapped = wrSeq + 4 > ringCap;
      uint32_t safeFrom = wrapped ? oldestSeqLocked() + SEND_SAFE : 1;
      if (s && s < safeFrom && safeFrom <= lim) { droppedRec += safeFrom - s; sendSeq = safeFrom; s = safeFrom; }
      int evn = evCount;
      portEXIT_CRITICAL(&mux);

      if (s == 0 || s > lim) {
        if (evn > 0) {                       // 원본 없이 이벤트만 남았으면 보냄
          if (postRawRetry(1, 0) == 0) ok = false;
          esp_task_wdt_reset();
        }
        break;
      }
      uint16_t n = (uint16_t)std::min<uint32_t>(BATCH_REC, lim - s + 1);
      int r = postRawRetry(s, n);
      if (r == 0) { ok = false; break; }
      portENTER_CRITICAL(&mux);
      if (sendSeq == s) sendSeq = s + n;
      if (s + n - 1 > lastSentSeq) lastSentSeq = s + n - 1;
      if (!ALWAYS_REC && state == ST_IDLE && sendSeq > sendEnd) sendSeq = 0;
      portEXIT_CRITICAL(&mux);
      if (r == 1) { sentRec += n; okReqCnt++; }
    }

    if (txDoHb) {
      if (postHeartbeat()) { lastHbMs = millis(); okReqCnt++; }
      esp_task_wdt_reset();
    }
    tls.stop();                                        // 세션 끝 → 연결 닫기 (WiFi 끄기 전에)
    featLockGive();
    esp_task_wdt_delete(nullptr);
    txResult = ok ? 1 : 0;
  }
}
