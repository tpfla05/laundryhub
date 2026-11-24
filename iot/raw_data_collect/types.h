// 여러 모듈이 같이 쓰는 타입
#pragma once
#include <Arduino.h>
#include <WiFiClientSecure.h>
#include "config.h"

struct __attribute__((packed)) RecHdr {
  uint16_t magic; uint8_t ver; uint8_t flags;
  uint32_t seq, t0, t1;
  uint16_t n, ovf;
  uint32_t crc;
};
static_assert(sizeof(RecHdr) == REC_HDR, "묶음 머리 크기 오류");

struct Event { uint8_t type, code; uint16_t rsv; uint32_t seq, ms; uint32_t id; };
enum { EV_START = 1, EV_SPIN = 2, EV_END = 3, EV_BOOT = 4 };
enum State : uint8_t { ST_IDLE = 0, ST_ACTIVE = 1 };
enum TxState { TX_OFF, TX_CONNECTING, TX_SENDING };

// 본문을 조각내 TLS로 보내는 출력기. c가 nullptr이면 길이만 셈
struct Out {
  WiFiClientSecure* c;
  size_t total, used, sent;           // sent: 실제로 보낸 바이트 (헤더 포함)
  bool ok;
  uint8_t why;                        // 실패 이유: 0 없음, 1 시간 초과, 2 쓰기 실패(다 못 씀)
  uint32_t deadline;
  uint8_t buf[1400];
  void begin(WiFiClientSecure* client, uint32_t dl) { c = client; total = 0; used = 0; sent = 0; ok = true; why = 0; deadline = dl; }
  void put(const void* p, size_t n) {
    const uint8_t* s = (const uint8_t*)p;
    total += n;
    if (!c) return;
    while (n && ok) {
      size_t k = sizeof(buf) - used;
      if (k > n) k = n;
      memcpy(buf + used, s, k);
      used += k; s += k; n -= k;
      if (used == sizeof(buf)) flush();
    }
  }
  void flush() {
    if (!c || !ok || !used) { used = 0; return; }
    if ((int32_t)(millis() - deadline) > 0) { ok = false; why = 1; }
    else if (c->write(buf, used) != used) { ok = false; why = 2; }
    else sent += used;
    used = 0;
  }
};

typedef void (*EmitFn)(Out&, void*);
struct RawCtx { uint32_t seq0; uint16_t nrec; uint16_t nev; Event ev[EVQ_N]; uint32_t nowMs; };
struct HbCtx { uint32_t from, to; };
