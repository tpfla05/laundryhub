#include "featmath.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <algorithm>

const char* const FM_MINUTE_NAMES[FM_N_MINUTE] = {
  "fft_h_rms", "fft_v_rms", "fft_h_13.33hz", "fft_h_26.67hz", "fft_h_40hz",
  "fft_v_13.33hz", "fft_v_26.67hz", "fft_v_40hz",
  "team_x_std", "team_y_std", "team_z_std", "team_magnitude_std", "team_magnitude_iqr",
  "team_combined_power_0.5_3_hz", "team_combined_power_3_8_hz", "team_combined_power_8_18_hz",
  "team_combined_power_18_35_hz", "team_combined_power_35_60_hz", "team_combined_power_60_100_hz",
  "team_combined_power_12.65_13.0625_hz", "team_combined_power_13.0625_13.75_hz"};

static const double PI_D = 3.14159265358979323846;
static const float SPIN_LINES[3] = {13.33f, 26.67f, 40.0f};
static const double TEAM_BANDS[8][2] = {{0.5, 3}, {3, 8}, {8, 18}, {18, 35}, {35, 60}, {60, 100},
                                        {12.65, 13.0625}, {13.0625, 13.75}};

bool fmScratchAlloc(FmScratch& s) {
  size_t nSeg = sizeof(float) * FM_MAX_M, nChunk = sizeof(int16_t) * FM_CHUNK * 3;
  size_t nHist = sizeof(uint16_t) << FM_HIST_BITS, nBins = sizeof(float) * FM_MAX_BINS;
  uint8_t* p = (uint8_t*)malloc(nSeg * 3 + nChunk + nHist + nBins * 2);
  s.block = p;
  s.tableM = 0;
  if (!p) return false;
  s.seg = (float*)p;            p += nSeg;
  s.cosT = (float*)p;           p += nSeg;
  s.sinT = (float*)p;           p += nSeg;
  s.psd = (float*)p;            p += nBins;
  s.tmp = (float*)p;            p += nBins;
  s.hist = (uint16_t*)p;        p += nHist;
  s.chunk = (int16_t*)p;
  return true;
}

void fmScratchFree(FmScratch& s) {
  free(s.block);
  s.block = nullptr;
  s.tableM = 0;
}

// ---------------------------------------------------------------- 공통

static float medianOfI(int16_t* v, int n) {        // 정수판 (numpy.median과 같게)
  if (n <= 0) return 0;
  int h = n / 2;
  std::nth_element(v, v + h, v + n);
  float hi = v[h];
  if (n % 2) return hi;
  float lo = *std::max_element(v, v + h);
  return 0.5f * (lo + hi);
}

static float medianOf(float* v, int n) {          // v는 순서가 바뀜. numpy.median과 같게 짝수면 두 값 평균
  if (n <= 0) return 0;
  int h = n / 2;
  std::nth_element(v, v + h, v + n);
  float hi = v[h];
  if (n % 2) return hi;
  float lo = *std::max_element(v, v + h);
  return 0.5f * (lo + hi);
}

// scipy rfftfreq와 같은 방식: k / (M * (1/fs))
static inline double freqOf(int k, int M, float fs) { return k / (M * (1.0 / (double)fs)); }

static void makeTables(FmScratch& s, int M) {
  if (s.tableM == M) return;
  for (int i = 0; i < M; i++) {
    double a = 2.0 * PI_D * i / M;
    s.cosT[i] = (float)cos(a);
    s.sinT[i] = (float)sin(a);
  }
  s.tableM = M;
}

// 신호 만드는 방법 (샘플 하나 x,y,z → 채널 값)
enum SigKind { SIG_XYZ = 0, SIG_V = 1, SIG_H = 2 };
struct SigSpec {
  SigKind kind;
  double mean[3];   // SIG_V, SIG_H: 창 평균 (빼고 씀)
  double unit[3];   // 창 평균 방향 (단위 벡터)
};
static int sigChannels(SigKind k) { return k == SIG_V ? 1 : 3; }
static inline void sigValue(const SigSpec& sp, const int16_t* p, float* out) {
  if (sp.kind == SIG_XYZ) { out[0] = p[0]; out[1] = p[1]; out[2] = p[2]; return; }
  double c0 = p[0] - sp.mean[0], c1 = p[1] - sp.mean[1], c2 = p[2] - sp.mean[2];
  double v = c0 * sp.unit[0] + c1 * sp.unit[1] + c2 * sp.unit[2];
  if (sp.kind == SIG_V) { out[0] = (float)v; return; }
  out[0] = (float)(c0 - v * sp.unit[0]);
  out[1] = (float)(c1 - v * sp.unit[1]);
  out[2] = (float)(c2 - v * sp.unit[2]);
}

// Welch: 칸 k0..k1의 PSD (채널 합)를 s.psd[0..k1-k0]에 씀. 결과: 구간 수 (0이면 계산 못 함)
static int welchBins(FmFetch fetch, void* ctx, int n, float fs, int M, const SigSpec& sp, int k0, int k1, FmScratch& s) {
  int nb = k1 - k0 + 1;
  if (M < 8 || M > FM_MAX_M || n < M || nb <= 0 || nb > FM_MAX_BINS) return 0;
  makeTables(s, M);
  int noverlap = M / 2, step = M - noverlap;
  int nseg = (n - noverlap) / step;
  int ch = sigChannels(sp.kind);
  double wss = 0;
  for (int i = 0; i < M; i++) { double w = 0.5 - 0.5 * s.cosT[i]; wss += w * w; }
  for (int b = 0; b < nb; b++) s.psd[b] = 0;
  for (int c = 0; c < ch; c++) {
    for (int g = 0; g < nseg; g++) {
      double m = 0;
      for (int st = 0; st < M; st += FM_CHUNK) {
        int cnt = std::min(FM_CHUNK, M - st);
        fetch(ctx, g * step + st, cnt, s.chunk);
        for (int i = 0; i < cnt; i++) {
          float v[3];
          sigValue(sp, s.chunk + 3 * i, v);
          s.seg[st + i] = v[c];
          m += v[c];
        }
      }
      float mc = (float)(m / M);
      float* x = s.seg;
      for (int i = 0; i < M; i++) x[i] = (x[i] - mc) * (0.5f - 0.5f * s.cosT[i]);
      for (int k = k0; k <= k1; k++) {
        float re = 0, im = 0;
        int idx = 0;
        for (int i = 0; i < M; i++) {
          re += x[i] * s.cosT[idx];
          im -= x[i] * s.sinT[idx];
          idx += k; if (idx >= M) idx -= M;
        }
        s.psd[k - k0] += re * re + im * im;
      }
    }
  }
  if (nseg <= 0) return 0;
  double scale = 1.0 / ((double)fs * wss) / nseg;
  for (int k = k0; k <= k1; k++) {
    double f = (k == 0 || (M % 2 == 0 && k == M / 2)) ? 1.0 : 2.0;
    s.psd[k - k0] = (float)(s.psd[k - k0] * scale * f);
  }
  return nseg;
}

// lo~hi Hz를 덮는 칸 범위 (앞뒤 한 칸씩 넉넉히. 정확한 조건 검사는 쓰는 쪽에서 함)
static void binRange(int M, float fs, double lo, double hi, int* k0, int* k1) {
  *k0 = std::max(0, (int)floor(lo * M / fs) - 1);
  *k1 = std::min(M / 2, (int)ceil(hi * M / fs) + 1);
}

// 잡음 바닥 = 3~95Hz 칸 PSD 중앙값. psd는 k0부터
static float floorMedian(const float* psd, int k0, int k1, int M, float fs, float* tmp) {
  int n = 0;
  for (int k = k0; k <= k1; k++) {
    double f = freqOf(k, M, fs);
    if (f >= 3.0 && f <= 95.0) tmp[n++] = psd[k - k0];
  }
  return medianOf(tmp, n);
}
static float lineSum(const float* psd, int k0, int k1, int M, float fs, double center, double half) {
  float sum = 0;
  for (int k = k0; k <= k1; k++) if (fabs(freqOf(k, M, fs) - center) <= half) sum += psd[k - k0];
  return sum;
}

// 창 평균·평균 방향 (한 번 훑기)
static void windowMean(FmFetch fetch, void* ctx, int n, FmScratch& s, SigSpec& sp) {
  double sum[3] = {0, 0, 0};
  for (int st = 0; st < n; st += FM_CHUNK) {
    int c = std::min(FM_CHUNK, n - st);
    fetch(ctx, st, c, s.chunk);
    for (int i = 0; i < c; i++) for (int a = 0; a < 3; a++) sum[a] += s.chunk[3 * i + a];
  }
  double norm = 0;
  for (int a = 0; a < 3; a++) { sp.mean[a] = sum[a] / n; norm += sp.mean[a] * sp.mean[a]; }
  norm = sqrt(norm);
  for (int a = 0; a < 3; a++) sp.unit[a] = norm > 0 ? sp.mean[a] / norm : 0;
}

// ---------------------------------------------------------------- 1초 / 중력

void fmSecond(const int16_t* x, const float g[3], float* rms, float* peak) {
  double sm = 0, ss = 0;
  float gn = sqrtf(g[0] * g[0] + g[1] * g[1] + g[2] * g[2]);
  float u[3] = {g[0] / gn, g[1] / gn, g[2] / gn};
  float pk = 0;
  for (int i = 0; i < FM_BLOCK_N; i++) {
    float a = x[3 * i], b = x[3 * i + 1], c = x[3 * i + 2];
    double m = sqrt((double)a * a + (double)b * b + (double)c * c);
    sm += m; ss += m * m;
    float d0 = a - g[0], d1 = b - g[1], d2 = c - g[2];
    float v = d0 * u[0] + d1 * u[1] + d2 * u[2];
    float h0 = d0 - v * u[0], h1 = d1 - v * u[1], h2 = d2 - v * u[2];
    float h = sqrtf(h0 * h0 + h1 * h1 + h2 * h2);
    pk = std::max(pk, std::max(fabsf(v), h));
  }
  double mean = sm / FM_BLOCK_N;
  double var = ss / FM_BLOCK_N - mean * mean;
  *rms = (float)sqrt(var > 0 ? var : 0);
  *peak = pk;
}

void fmAxisMedians(const int16_t* xyz, int n, float out[3], int16_t* work) {
  for (int a = 0; a < 3; a++) {
    for (int i = 0; i < n; i++) work[i] = xyz[3 * i + a];
    out[a] = medianOfI(work, n);
  }
}

void FmGravity::push(const float med[3]) {
  for (int a = 0; a < 3; a++) hist[pos][a] = med[a];
  pos = (pos + 1) % FM_GRAV_KEEP;
  if (n < FM_GRAV_KEEP) n++;
  float tmp[FM_GRAV_KEEP];
  for (int a = 0; a < 3; a++) {
    for (int i = 0; i < n; i++) tmp[i] = hist[i][a];
    now[a] = medianOf(tmp, n);
  }
}

void FmGravity::current(const int16_t* block, float g[3]) const {
  if (n > 0) { g[0] = now[0]; g[1] = now[1]; g[2] = now[2]; return; }
  double s[3] = {0, 0, 0};
  for (int i = 0; i < FM_BLOCK_N; i++) for (int a = 0; a < 3; a++) s[a] += block[3 * i + a];
  for (int a = 0; a < 3; a++) g[a] = (float)(s[a] / FM_BLOCK_N);
}

bool fmContiguous(const uint32_t* t0, int n) {
  for (int i = 1; i < n; i++) {
    uint32_t d = t0[i] - t0[i - 1];
    if (d < 900 || d > 1200) return false;
  }
  return n > 1;
}
float fmRate(const uint32_t* t0, int n) {
  return (float)(FM_BLOCK_N * (n - 1) / ((t0[n - 1] - t0[0]) / 1000.0));
}

// ---------------------------------------------------------------- 10초

bool fmTen(FmFetch fetch, void* ctx, int n, float fs, float* spin, float* rinse, FmScratch& s) {
  SigSpec sp;
  windowMean(fetch, ctx, n, s, sp);
  int M = std::min(n, (int)(2 * fs));
  int k0, k1;

  // 수평 26.8Hz ÷ 잡음 바닥
  sp.kind = SIG_H;
  binRange(M, fs, 3.0, 95.0, &k0, &k1);
  if (!welchBins(fetch, ctx, n, fs, M, sp, k0, k1, s)) return false;
  float fl = floorMedian(s.psd, k0, k1, M, fs, s.tmp);
  float line = lineSum(s.psd, k0, k1, M, fs, 26.8, 0.5);
  *spin = fl > 0 ? line / fl : 0;

  // 수직 40~70Hz (센서 잡음선 = 샘플링/30 배수 ±0.6Hz 제외)
  sp.kind = SIG_V;
  binRange(M, fs, 40.0, 70.0, &k0, &k1);
  if (!welchBins(fetch, ctx, n, fs, M, sp, k0, k1, s)) return false;
  double step = fs / 30.0;
  int kn = (int)(100.0 / step) + 1;
  float sum = 0;
  for (int k = k0; k <= k1; k++) {
    double f = freqOf(k, M, fs);
    if (f < 40.0 || f >= 70.0) continue;
    bool noise = false;
    for (int j = 1; j <= kn && !noise; j++) noise = fabs(f - j * step) <= 0.6;
    if (!noise) sum += s.psd[k - k0];
  }
  *rinse = sum;
  return true;
}

// ---------------------------------------------------------------- 1분

// 크기 제곱 (정수)
static inline uint32_t mag2Of(const int16_t* p) {
  return (uint32_t)((int32_t)p[0] * p[0]) + (uint32_t)((int32_t)p[1] * p[1]) + (uint32_t)((int32_t)p[2] * p[2]);
}

// 정렬했을 때 rank번째(0부터) 크기 제곱 — 위 비트부터 11·11·10비트씩 세 번 훑어 정함
static uint32_t selectMag2(FmFetch fetch, void* ctx, int n, int rank, FmScratch& s) {
  const int shifts[3] = {21, 10, 0};
  const int widths[3] = {11, 11, 10};
  uint32_t prefix = 0, prefMask = 0;
  int r = rank;
  for (int pass = 0; pass < 3; pass++) {
    int sh = shifts[pass], nb = 1 << widths[pass];
    memset(s.hist, 0, sizeof(uint16_t) * nb);
    for (int st = 0; st < n; st += FM_CHUNK) {
      int c = std::min(FM_CHUNK, n - st);
      fetch(ctx, st, c, s.chunk);
      for (int i = 0; i < c; i++) {
        uint32_t m = mag2Of(s.chunk + 3 * i);
        if ((m & prefMask) == prefix) s.hist[(m >> sh) & (nb - 1)]++;
      }
    }
    int b = 0;
    while (b < nb - 1 && r >= s.hist[b]) { r -= s.hist[b]; b++; }
    prefix |= (uint32_t)b << sh;
    prefMask |= (uint32_t)(nb - 1) << sh;
  }
  return prefix;
}

// 정렬했을 때 rank번째 값 (rank-1번째 값 prev를 알고 있을 때): prev 이하 개수가 rank보다 많으면 prev, 아니면 prev보다 큰 값 중 최소
static uint32_t nextMag2(FmFetch fetch, void* ctx, int n, int rank, uint32_t prev, FmScratch& s) {
  int le = 0;
  uint32_t best = 0xFFFFFFFFu;
  for (int st = 0; st < n; st += FM_CHUNK) {
    int c = std::min(FM_CHUNK, n - st);
    fetch(ctx, st, c, s.chunk);
    for (int i = 0; i < c; i++) {
      uint32_t m = mag2Of(s.chunk + 3 * i);
      if (m <= prev) le++;
      else if (m < best) best = m;
    }
  }
  return le > rank ? prev : best;
}

bool fmMinute(FmFetch fetch, void* ctx, int n, float fs, float out[FM_N_MINUTE], FmScratch& s) {
  if (n > FM_MAX_SAMPLES) return false;
  // 1) 평균·표준편차·크기 (한 번 훑기)
  double sum[3] = {0, 0, 0}, sq[3] = {0, 0, 0}, msum = 0, msq = 0;
  for (int st = 0; st < n; st += FM_CHUNK) {
    int c = std::min(FM_CHUNK, n - st);
    fetch(ctx, st, c, s.chunk);
    for (int i = 0; i < c; i++) {
      const int16_t* p = s.chunk + 3 * i;
      uint32_t m2 = 0;
      for (int a = 0; a < 3; a++) { double v = p[a]; sum[a] += v; sq[a] += v * v; m2 += (uint32_t)((int32_t)p[a] * p[a]); }
      double m = sqrt((double)m2);
      msum += m; msq += m * m;
    }
  }
  // IQR (numpy 선형 보간). 크기 제곱(정수)의 순위값을 원본을 다시 훑어 찾고(정렬과 같은 결과) 마지막에 제곱근
  {
    auto q = [&](double p) {
      double pos = p * (n - 1);
      int lo = (int)floor(pos);
      double frac = pos - lo;
      uint32_t va = selectMag2(fetch, ctx, n, lo, s);
      double a = sqrt((double)va);
      if (frac == 0 || lo + 1 >= n) return a;
      uint32_t vb = nextMag2(fetch, ctx, n, lo + 1, va, s);
      return a + (sqrt((double)vb) - a) * frac;
    };
    double q75 = q(0.75), q25 = q(0.25);
    out[12] = (float)(q75 - q25);
  }
  SigSpec sp;
  double norm = 0;
  for (int a = 0; a < 3; a++) { sp.mean[a] = sum[a] / n; norm += sp.mean[a] * sp.mean[a]; }
  norm = sqrt(norm);
  for (int a = 0; a < 3; a++) sp.unit[a] = norm > 0 ? sp.mean[a] / norm : 0;

  // 수평·수직 rms: |h|² = |c|² - v², v = c·u. 평균은 정확히 계산 (c = x - mean)
  // Σ|c|² = Σ(sq - n mean²), Σv² = uᵀ C u (C = 공분산 합) → 두 번째로 훑어서 계산
  double vv = 0, cc = 0;
  for (int st = 0; st < n; st += FM_CHUNK) {
    int c = std::min(FM_CHUNK, n - st);
    fetch(ctx, st, c, s.chunk);
    for (int i = 0; i < c; i++) {
      const int16_t* p = s.chunk + 3 * i;
      double c0 = p[0] - sp.mean[0], c1 = p[1] - sp.mean[1], c2 = p[2] - sp.mean[2];
      double v = c0 * sp.unit[0] + c1 * sp.unit[1] + c2 * sp.unit[2];
      vv += v * v;
      cc += c0 * c0 + c1 * c1 + c2 * c2;
    }
  }
  double hh = cc - vv;
  out[0] = (float)sqrt((hh > 0 ? hh : 0) / n);
  out[1] = (float)sqrt(vv / n);

  // 2초 Welch: 13.33·26.67·40Hz 세기 (log10(1 + 세기/잡음 바닥))
  int M2 = std::min(n, (int)(2 * fs));
  int k0, k1;
  binRange(M2, fs, 3.0, 95.0, &k0, &k1);
  for (int d = 0; d < 2; d++) {
    sp.kind = d == 0 ? SIG_H : SIG_V;
    if (!welchBins(fetch, ctx, n, fs, M2, sp, k0, k1, s)) return false;
    float fl = floorMedian(s.psd, k0, k1, M2, fs, s.tmp);
    for (int j = 0; j < 3; j++) {
      float line = lineSum(s.psd, k0, k1, M2, fs, SPIN_LINES[j], 0.5);
      out[2 + d * 3 + j] = (float)log10(1.0 + (fl > 0 ? line / fl : 0.0));
    }
  }

  // 표준편차 (ddof=1)
  for (int a = 0; a < 3; a++) {
    double var = (sq[a] - sum[a] * sum[a] / n) / (n - 1);
    out[8 + a] = (float)sqrt(var > 0 ? var : 0);
  }
  {
    double var = (msq - msum * msum / n) / (n - 1);
    out[11] = (float)sqrt(var > 0 ? var : 0);
  }
  // 8초 Welch: x,y,z 대역 에너지 합 (밀도 × 칸 간격)
  int M8 = (int)lround(8.0 * fs);
  if (M8 > n) return false;
  sp.kind = SIG_XYZ;
  binRange(M8, fs, 0.5, 100.0, &k0, &k1);
  if (!welchBins(fetch, ctx, n, fs, M8, sp, k0, k1, s)) return false;
  double df = freqOf(1, M8, fs) - freqOf(0, M8, fs);
  for (int b = 0; b < 8; b++) {
    double acc = 0;
    for (int k = k0; k <= k1; k++) {
      double f = freqOf(k, M8, fs);
      if (f >= TEAM_BANDS[b][0] && f < TEAM_BANDS[b][1]) acc += s.psd[k - k0];
    }
    out[13 + b] = (float)(acc * df);
  }
  return true;
}

// ---------------------------------------------------------------- 창 관리

void FmPipe::reset() { grav.reset(); tenN = 0; minN = 0; minPos = 0; haveLast = false; }

int FmPipe::push(uint32_t seq, uint32_t t0, const int16_t* xyz, float* rms, float* peak, FmTenJob* tj, FmMinJob* mj) {
  if (haveLast && seq != lastSeq + 1) { tenN = 0; minN = 0; minPos = 0; }
  lastSeq = seq; haveLast = true;
  float g[3];
  grav.current(xyz, g);
  fmSecond(xyz, g, rms, peak);
  int jobs = 0;

  if (tenN < FM_TEN_BLOCKS) { tenSeq[tenN] = seq; tenT0[tenN] = t0; tenN++; }
  minSeq[minPos] = seq; minT0[minPos] = t0;
  minPos = (minPos + 1) % FM_MIN_BLOCKS;
  if (minN < FM_MIN_BLOCKS) minN++;

  if (seq % FM_TEN_BLOCKS == 0) {
    if (tenN == FM_TEN_BLOCKS) {
      // 축별 중앙값: 원본을 축마다 한 번씩 다시 읽음 (10초 창 2000샘플)
      const int n = FM_TEN_BLOCKS * FM_BLOCK_N;
      float med[3];
      for (int a = 0; a < 3; a++) {
        for (int st = 0; st < n; st += FM_CHUNK) {
          int c = std::min(FM_CHUNK, n - st);
          medFetch(medCtx, tenSeq[0], st, c, medChunk);
          for (int i = 0; i < c; i++) medWork[st + i] = medChunk[3 * i + a];
        }
        med[a] = medianOfI(medWork, n);
      }
      grav.push(med);
      if (fmContiguous(tenT0, FM_TEN_BLOCKS) && tj) {
        tj->firstSeq = tenSeq[0]; tj->t0 = tenT0[0];
        tj->fs = fmRate(tenT0, FM_TEN_BLOCKS);
        jobs |= FM_JOB_TEN;
      }
    }
    tenN = 0;
  }
  if (seq % FM_MIN_BLOCKS == 0 && minN == FM_MIN_BLOCKS && mj) {
    uint32_t t0s[FM_MIN_BLOCKS];
    for (int i = 0; i < FM_MIN_BLOCKS; i++) t0s[i] = minT0[(minPos + i) % FM_MIN_BLOCKS];
    if (fmContiguous(t0s, FM_MIN_BLOCKS)) {
      mj->firstSeq = minSeq[minPos]; mj->t0 = t0s[0];
      mj->fs = fmRate(t0s, FM_MIN_BLOCKS);
      jobs |= FM_JOB_MIN;
    }
  }
  return jobs;
}
