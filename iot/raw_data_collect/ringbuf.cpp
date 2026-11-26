#include "ringbuf.h"
#include "shared.h"
#include <esp_partition.h>

uint32_t eraseUsMax = 0, writeFails = 0;
static uint8_t wrBuf[REC_SIZE];       // 메인 루프 전용

// ---------------- CRC32 (zlib과 같은 값)
static uint32_t crcTable[256];
void crcInit() {
  for (uint32_t i = 0; i < 256; i++) {
    uint32_t c = i;
    for (int k = 0; k < 8; k++) c = (c & 1) ? 0xEDB88320u ^ (c >> 1) : c >> 1;
    crcTable[i] = c;
  }
}
uint32_t crc32(const uint8_t* p, size_t n) {
  uint32_t c = 0xFFFFFFFFu;
  while (n--) c = crcTable[(c ^ *p++) & 0xFF] ^ (c >> 8);
  return c ^ 0xFFFFFFFFu;
}

// ---------------- 링버퍼
uint32_t recAddr(uint32_t seq) {
  uint32_t slot = (seq - 1) % ringCap;
  return (slot / RECS_PER_SEC) * SECTOR + (slot % RECS_PER_SEC) * REC_SIZE;
}
// 아직 덮어쓰지 않은 가장 오래된 묶음 (mux 안에서 호출)
uint32_t oldestSeqLocked() {
  return (wrSeq + 4 > ringCap) ? (wrSeq + 4 - ringCap) : 1;
}
uint32_t pendingCount() {
  portENTER_CRITICAL(&mux);
  uint32_t lim = (ALWAYS_REC || state == ST_ACTIVE) ? wrSeq : sendEnd;
  uint32_t n = (sendSeq && lim >= sendSeq) ? lim - sendSeq + 1 : 0;
  portEXIT_CRITICAL(&mux);
  return n;
}

bool ringWrite(const int16_t* xyz, uint32_t t0, uint32_t t1, uint16_t ovf, uint8_t flags) {
  uint32_t seq = wrSeq + 1;
  RecHdr* h = (RecHdr*)wrBuf;
  h->magic = REC_MAGIC; h->ver = 1; h->flags = flags;
  h->seq = seq; h->t0 = t0; h->t1 = t1; h->n = REC_N; h->ovf = ovf; h->crc = 0;
  memcpy(wrBuf + REC_HDR, xyz, REC_N * 6);
  h->crc = crc32(wrBuf, REC_SIZE);

  uint32_t addr = recAddr(seq);
  bool ok = true;
  if ((addr % SECTOR) == 0) {          // 칸의 첫 묶음 → 칸 지우기 (가장 오래된 묶음 3개가 사라짐)
    uint32_t e0 = micros();
    ok = esp_partition_erase_range(rawPart, addr, SECTOR) == ESP_OK;
    uint32_t eu = micros() - e0;
    if (eu > eraseUsMax) eraseUsMax = eu;
  }
  if (ok) ok = esp_partition_write(rawPart, addr, wrBuf, REC_SIZE) == ESP_OK;
  if (!ok) { writeFails++; Serial.println("[플래시] 쓰기 실패"); }

  portENTER_CRITICAL(&mux);
  wrSeq = seq;                          // 실패해도 번호는 넘김 (서버가 CRC로 걸러냄)
  uint32_t oldest = oldestSeqLocked();
  if (sendSeq && sendSeq < oldest) { droppedRec += oldest - sendSeq; sendSeq = oldest; }
  portEXIT_CRITICAL(&mux);
  return ok;
}
