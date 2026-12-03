// PC 시험: 하루 원본 파일(raw.bin)을 featmath로 계산해 CSV로 출력
#include "../../feature_sensor/featmath.h"
#include <cstdio>
#include <cstring>
#include <vector>
#include <map>
#include <algorithm>
struct Blk { uint32_t seq, t0; int16_t xyz[600]; };
static std::vector<Blk>* gBlocks;
static void fetchMin(void* ctx, int start, int count, int16_t* dst) {
  size_t base = *(size_t*)ctx;
  for (int i = 0; i < count; i++) {
    int s = start + i; const Blk& b = (*gBlocks)[base + s / 200];
    memcpy(dst + 3 * i, b.xyz + 3 * (s % 200), 6);
  }
}
static void fetchTen(void* ctx, int start, int count, int16_t* dst) {
  memcpy(dst, (int16_t*)ctx + 3 * start, 6 * count);
}
static std::map<uint32_t, size_t>* gIdx;
static void medFetchFn(void*, uint32_t firstSeq, int start, int count, int16_t* dst) {
  size_t base = (*gIdx)[firstSeq];
  fetchMin(&base, start, count, dst);
}
int main(int argc, char** argv) {
  FILE* f = fopen(argv[1], "rb");
  std::map<uint32_t, std::map<uint32_t, Blk>> boots;
  unsigned char r[1228];
  while (fread(r, 1, 1228, f) == 1228) {
    uint32_t boot; memcpy(&boot, r, 4);
    uint16_t magic, n; memcpy(&magic, r + 4, 2); memcpy(&n, r + 4 + 16, 2);
    if (magic != 0x484C || n != 200) continue;
    Blk b; memcpy(&b.seq, r + 4 + 4, 4); memcpy(&b.t0, r + 4 + 8, 4); memcpy(b.xyz, r + 4 + 24, 1200);
    boots[boot][b.seq] = b;
  }
  FmScratch s; if (!fmScratchAlloc(s)) return 1;
  static FmPipe pipe; static FmTenJob tj; FmMinJob mj;
  for (auto& [boot, m] : boots) {
    std::vector<Blk> v; for (auto& [q, b] : m) v.push_back(b);
    gBlocks = &v;
    std::map<uint32_t, size_t> idx; for (size_t i = 0; i < v.size(); i++) idx[v[i].seq] = i;
    gIdx = &idx; pipe.medFetch = medFetchFn; pipe.medCtx = nullptr; pipe.reset();
    for (size_t i = 0; i < v.size(); i++) {
      if (v[i].t0 < 30000) continue;          // 펌웨어 FEAT_WARMUP_MS
      float rms, peak;
      int jobs = pipe.push(v[i].seq, v[i].t0, v[i].xyz, &rms, &peak, &tj, &mj);
      printf("sec,%08X,%u,%u,%.9g,%.9g\n", boot, v[i].seq, v[i].t0, rms, peak);
      if (jobs & FM_JOB_TEN) {
        float sp, ri;
        size_t tb = idx[tj.firstSeq];
        if (fmTen(fetchMin, &tb, 2000, tj.fs, &sp, &ri, s))
          printf("ten,%08X,%u,%u,%.9g,%.9g,%.9g\n", boot, tj.firstSeq, tj.t0, tj.fs, sp, ri);
      }
      if (jobs & FM_JOB_MIN) {
        size_t base = idx[mj.firstSeq]; float out[FM_N_MINUTE];
        if (fmMinute(fetchMin, &base, 12000, mj.fs, out, s)) {
          printf("min,%08X,%u,%u,%.9g", boot, mj.firstSeq, mj.t0, mj.fs);
          for (int k = 0; k < FM_N_MINUTE; k++) printf(",%.9g", out[k]);
          printf("\n");
        }
      }
    }
  }
}
