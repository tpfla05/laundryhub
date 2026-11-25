#include "spectral.h"
#include <math.h>
#include <algorithm>

// ---------------- 주파수 분석 (2초 창 = 묶음 2개, 400샘플)
#define WN (REC_N * 2)
static float cosT[WN], sinT[WN], hannW[WN];
static float wx[WN], wy[WN], wz[WN];
void initTables() {
  for (int i = 0; i < WN; i++) {
    float a = 2.0f * (float)M_PI * i / WN;
    cosT[i] = cosf(a); sinT[i] = sinf(a);
    hannW[i] = 0.5f - 0.5f * cosf(a);
  }
}
static float binPower(int k) {
  float rx = 0, ix = 0, ry = 0, iy = 0, rz = 0, iz = 0;
  int idx = 0;
  for (int i = 0; i < WN; i++) {
    float c = cosT[idx], s = sinT[idx];
    rx += wx[i] * c; ix -= wx[i] * s;
    ry += wy[i] * c; iy -= wy[i] * s;
    rz += wz[i] * c; iz -= wz[i] * s;
    idx += k; if (idx >= WN) idx -= WN;
  }
  return rx * rx + ix * ix + ry * ry + iy * iy + rz * rz + iz * iz;
}
static float bandMax(float lo, float hi, float df) {
  int k0 = (int)ceilf(lo / df), k1 = (int)floorf(hi / df);
  float m = 0;
  for (int k = k0; k <= k1; k++) m = std::max(m, binPower(k));
  return m;
}
// a = 앞 1초, b = 뒤 1초 → 26.7Hz, 60Hz 두드러짐 (노이즈 중앙값 대비 배수)
void spectral(const int16_t* a, const int16_t* b, float fs, float& spinProm, float& h60Prom) {
  float mx = 0, my = 0, mz = 0;
  for (int i = 0; i < WN; i++) {
    const int16_t* p = (i < REC_N) ? a + 3 * i : b + 3 * (i - REC_N);
    wx[i] = p[0]; wy[i] = p[1]; wz[i] = p[2];
    mx += wx[i]; my += wy[i]; mz += wz[i];
  }
  mx /= WN; my /= WN; mz /= WN;
  for (int i = 0; i < WN; i++) {
    wx[i] = (wx[i] - mx) * hannW[i]; wy[i] = (wy[i] - my) * hannW[i]; wz[i] = (wz[i] - mz) * hannW[i];
  }
  float df = fs / WN;
  static float ref[64];
  int nr = 0;
  int k0 = (int)ceilf(REF_LO_HZ / df), k1 = (int)floorf(REF_HI_HZ / df);
  for (int k = k0; k <= k1 && nr < 64; k += REF_STEP) ref[nr++] = binPower(k);
  std::nth_element(ref, ref + nr / 2, ref + nr);
  float med = ref[nr / 2];
  if (nr % 2 == 0) { float lo = *std::max_element(ref, ref + nr / 2); med = 0.5f * (med + lo); }
  if (med <= 0) med = 1e-9f;
  spinProm = bandMax(SPIN_LO, SPIN_HI, df) / med;
  h60Prom  = bandMax(H60_LO, H60_HI, df) / med;
}
