// 플래시 링버퍼 (partitions.csv의 rawbuf) — 1초 묶음 기록 + CRC32
#pragma once
#include "types.h"

extern uint32_t eraseUsMax, writeFails;

void     crcInit();
uint32_t crc32(const uint8_t* p, size_t n);
uint32_t recAddr(uint32_t seq);
uint32_t oldestSeqLocked();   // 아직 덮어쓰지 않은 가장 오래된 묶음 (mux 안에서 호출)
uint32_t pendingCount();
bool     ringWrite(const int16_t* xyz, uint32_t t0, uint32_t t1, uint16_t ovf, uint8_t flags);
