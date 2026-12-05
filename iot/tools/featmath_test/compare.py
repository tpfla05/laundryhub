"""펌웨어 특징 계산(featmath.cpp)을 PC에서 돌려 파이썬 기준(fw_features.py)과 비교

준비: g++ (MinGW 등)로 컴파일 (iot/tools/featmath_test 폴더에서)
  g++ -O2 -std=c++17 -o harness harness.cpp ../../feature_sensor/featmath.cpp
실행:
  ./harness <data/날짜/기기_raw.bin> > c.csv
  python compare.py <같은 raw.bin> c.csv
→ 항목별 상대오차 최대값. 1e-5보다 작으면 같은 계산으로 봄
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import fw_features as F


def python_rows(raw_path):
    rows = {}
    boots = F.read_day_file(raw_path)
    for boot in boots:
        st = F.FeatureStream()
        for seq, t0, t1, fl, xyz in boots[boot]:
            for r in st.push(seq, t0, xyz):
                key = (r[0], f"{boot:08X}", r[1])
                if r[0] == "sec":
                    rows[key] = [r[2], r[3], r[4]]
                elif r[0] == "ten":
                    rows[key] = [r[2], r[4], r[5], r[6]]
                else:
                    rows[key] = [r[2], r[4], *r[5]]
    return rows


def c_rows(path):
    rows = {}
    for line in open(path):
        k = line.strip().split(",")
        rows[(k[0], k[1], int(k[2]))] = [float(x) for x in k[3:]]
    return rows


def main():
    p, c = python_rows(sys.argv[1]), c_rows(sys.argv[2])
    print(f"C에만 {len(set(c) - set(p))}개, 파이썬에만 {len(set(p) - set(c))}개")
    names = {"sec": ["t0", "rms", "peak"], "ten": ["t0", "fs", "spin", "rinse"], "min": ["t0", "fs"] + F.MINUTE_COLUMNS}
    for kind in ("sec", "ten", "min"):
        keys = [k for k in c if k[0] == kind and k in p]
        if not keys:
            continue
        a, b = np.array([c[k] for k in keys]), np.array([p[k] for k in keys])
        rel = np.abs(a - b) / np.maximum(np.abs(b), 1e-9)
        print(f"\n[{kind}] {len(keys)}개")
        for i, n in enumerate(names[kind]):
            print(f"  {n:40s} 최대 {rel[:, i].max():.1e}")


if __name__ == "__main__":
    main()
