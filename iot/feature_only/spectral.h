// 주파수 분석 (2초 창 = 묶음 2개, 400샘플) — 13.5Hz(탈수), 60Hz(모터) 두드러짐 계산
#pragma once
#include "types.h"

void initTables();
// a = 앞 1초, b = 뒤 1초, fs = 실측 샘플링(Hz) → 13.5Hz, 60Hz 두드러짐 (노이즈 중앙값 대비 배수)
void spectral(const int16_t* a, const int16_t* b, float fs, float& spinProm, float& h60Prom);
