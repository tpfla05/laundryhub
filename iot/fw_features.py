"""펌웨어(feature_sensor)가 계산하는 특징값의 파이썬 기준 구현.

펌웨어 featmath.cpp와 같은 순서·같은 정의로 계산합니다. 쓰는 곳:
  - server.py: 원본(/raw)으로 같은 값을 다시 계산해 펌웨어 값과 비교 (펌웨어 계산 검증)
               설정 JUDGE_SOURCE = "raw"면 판정에도 이 값을 씀
  - 오프라인 시험: 저장된 하루 원본(raw.bin)을 흘려보내 판정 엔진 확인

창 나누기 (부팅 후 묶음 번호 seq 기준, 묶음 = 200샘플 ≈ 1초)
  1초  : 묶음 하나마다  → rms(3축 크기의 표준편차), 최대 충격(중력 기준 수평·수직 편차의 최대)
  10초 : seq % 10 == 0 인 묶음에서 끝나는 묶음 10개 → 수평 26.8Hz 세기, 수직 40~70Hz 에너지
  1분  : seq % 60 == 0 인 묶음에서 끝나는 묶음 60개 → 단계 모델 특징 21개
  10초·1분 창은 묶음 시작 시각(t0) 간격이 모두 900~1200ms일 때만 계산 (센서 끊김이 끼면 건너뜀)
  샘플링 = 200 × (묶음 수 - 1) ÷ (마지막 t0 - 첫 t0)

부팅 후 30초(WARMUP_MS)는 계산하지 않음

중력 방향 (1초 충격용)
  10초 창이 끝날 때마다 그 창 2000샘플의 축별 중앙값을 기록(최근 60개 = 10분)
  지금 중력 = 기록들의 축별 중앙값. 기록이 아직 없으면 그 묶음의 축별 평균

단위: 원본 그대로(LSB, 약 3.9mg). 학습 데이터(CSV x,y,z)와 같은 단위
"""
import math
from collections import deque

import numpy as np
from scipy.signal import welch

AXES = 3
BLOCK_N = 200
TEN_BLOCKS = 10
MIN_BLOCKS = 60
GRAVITY_KEEP = 60
GAP_MIN_MS, GAP_MAX_MS = 900, 1200
WARMUP_MS = 30000          # 부팅 후 이 시간(묶음 시작 t0 기준)은 계산하지 않음 — 펌웨어 FEAT_WARMUP_MS와 같음

# 10초 창
SPIN_CENTER_HZ, SPIN_HALF_HZ = 26.8, 0.5
RINSE_BAND_HZ = (40.0, 70.0)
NOISE_DIVISOR, NOISE_HALF_HZ = 30, 0.6
FLOOR_RANGE_HZ = (3.0, 95.0)
# 1분 창
SPIN_LINES_HZ = (13.33, 26.67, 40.0)
LINE_HALF_HZ = 0.5
TEAM_BANDS_HZ = [(0.5, 3), (3, 8), (8, 18), (18, 35), (35, 60), (60, 100), (12.65, 13.0625), (13.0625, 13.75)]
TEAM_SEGMENT_S = 8

MINUTE_COLUMNS = (
    ["fft_h_rms", "fft_v_rms"]
    + [f"fft_h_{f:g}hz" for f in SPIN_LINES_HZ] + [f"fft_v_{f:g}hz" for f in SPIN_LINES_HZ]
    + ["team_x_std", "team_y_std", "team_z_std", "team_magnitude_std", "team_magnitude_iqr"]
    + [f"team_combined_power_{lo:g}_{hi:g}_hz" for lo, hi in TEAM_BANDS_HZ]
)
# 펌웨어가 보내는 순서 (모델 열 순서와 다름: 모델 열 이름으로 다시 맞춰 씀)
FW_MINUTE_ORDER = MINUTE_COLUMNS


def _split(samples):
    """창 평균 방향을 수직으로 보고 수직(1열)·수평(3열) 성분으로 나눔 (train_transitions와 같음)."""
    mean = samples.mean(axis=0)
    unit = mean / np.linalg.norm(mean)
    centered = samples - mean
    vertical = centered @ unit
    horizontal = centered - np.outer(vertical, unit)
    return vertical[:, None], horizontal


def _spectrum2s(signal, rate):
    f, p = welch(signal, fs=rate, nperseg=min(len(signal), int(2 * rate)), axis=0)
    return f, p.sum(axis=1)


def _floor(f, p):
    lo, hi = FLOOR_RANGE_HZ
    return float(np.median(p[(f >= lo) & (f <= hi)]))


def _line(f, p, center, half):
    floor = _floor(f, p)
    line = p[np.abs(f - center) <= half].sum()
    return float(line / floor) if floor else 0.0


def _band_without_noise(f, p, rate, lo, hi):
    noise = np.zeros_like(f, dtype=bool)
    for k in range(1, int(100 / (rate / NOISE_DIVISOR)) + 2):
        noise |= np.abs(f - k * rate / NOISE_DIVISOR) <= NOISE_HALF_HZ
    return float(p[~noise & (f >= lo) & (f < hi)].sum())


def ten_features(samples, rate):
    """10초 창 → (spin, rinse). samples: (N, 3) float."""
    vertical, horizontal = _split(samples)
    f, p = _spectrum2s(horizontal, rate)
    spin = _line(f, p, SPIN_CENTER_HZ, SPIN_HALF_HZ)
    f, p = _spectrum2s(vertical, rate)
    rinse = _band_without_noise(f, p, rate, *RINSE_BAND_HZ)
    return spin, rinse


def minute_features(samples, rate):
    """1분 창 → 특징 21개 (MINUTE_COLUMNS 순서의 리스트). samples: (N, 3) float."""
    out = {}
    vertical, horizontal = _split(samples)
    for name, signal in (("h", horizontal), ("v", vertical)):
        out[f"fft_{name}_rms"] = float(np.sqrt((signal ** 2).sum(axis=1).mean()))
        f, p = _spectrum2s(signal, rate)
        for line in SPIN_LINES_HZ:
            out[f"fft_{name}_{line:g}hz"] = math.log10(1 + _line(f, p, line, LINE_HALF_HZ))
    std = samples.std(axis=0, ddof=1)
    magnitude = np.sqrt((samples ** 2).sum(axis=1))
    out["team_x_std"], out["team_y_std"], out["team_z_std"] = (float(v) for v in std)
    out["team_magnitude_std"] = float(magnitude.std(ddof=1))
    q75, q25 = np.quantile(magnitude, [0.75, 0.25])
    out["team_magnitude_iqr"] = float(q75 - q25)
    nperseg = round(TEAM_SEGMENT_S * rate)
    f, p = welch(samples, fs=rate, nperseg=nperseg, axis=0)
    df = f[1] - f[0]
    for lo, hi in TEAM_BANDS_HZ:
        out[f"team_combined_power_{lo:g}_{hi:g}_hz"] = float(p[(f >= lo) & (f < hi)].sum() * df)
    return [out[c] for c in MINUTE_COLUMNS]


def second_features(block, gravity):
    """묶음 하나(200, 3) → (rms, peak)."""
    magnitude = np.sqrt((block ** 2).sum(axis=1))
    rms = float(magnitude.std(ddof=0))
    unit = gravity / np.linalg.norm(gravity)
    dev = block - gravity
    vertical = dev @ unit
    horizontal = np.linalg.norm(dev - np.outer(vertical, unit), axis=1)
    peak = float(max(np.abs(vertical).max(), horizontal.max()))
    return rms, peak


def contiguous(t0s):
    d = np.diff(np.asarray(t0s, dtype=np.int64))
    return bool(len(d) and ((d >= GAP_MIN_MS) & (d <= GAP_MAX_MS)).all())


def window_rate(t0s):
    return BLOCK_N * (len(t0s) - 1) / ((t0s[-1] - t0s[0]) / 1000.0)


class FeatureStream:
    """한 부팅(boot_id)의 묶음을 seq 순서대로 받아 펌웨어와 같은 기록을 만듦.

    push(seq, t0, xyz) → 이번 묶음으로 새로 생긴 기록 목록
      ("sec", seq, t0, rms, peak)
      ("ten", first_seq, t0_first, n, rate, spin, rinse)
      ("min", first_seq, t0_first, n, rate, [21개])
    seq가 건너뛰면 10초·1분 버퍼를 비우고 다시 셈 (펌웨어는 seq가 건너뛰지 않음)
    """

    def __init__(self):
        self.gravity = deque(maxlen=GRAVITY_KEEP)
        self.ten, self.minute = [], deque(maxlen=MIN_BLOCKS)
        self.last_seq = None

    def current_gravity(self, block):
        if not self.gravity:
            return block.mean(axis=0)
        return np.median(np.array(self.gravity), axis=0)

    def push(self, seq, t0, xyz):
        if t0 < WARMUP_MS:
            return []
        block = np.asarray(xyz, dtype=np.float64).reshape(BLOCK_N, AXES)
        if self.last_seq is not None and seq != self.last_seq + 1:
            self.ten, self.minute = [], deque(maxlen=MIN_BLOCKS)
        self.last_seq = seq
        out = []
        rms, peak = second_features(block, self.current_gravity(block))
        out.append(("sec", seq, t0, rms, peak))

        self.ten.append((seq, t0, block))
        self.minute.append((seq, t0, block))
        if seq % TEN_BLOCKS == 0:
            if len(self.ten) == TEN_BLOCKS:
                samples = np.concatenate([b for _, _, b in self.ten])
                self.gravity.append(np.median(samples, axis=0))
                t0s = [t for _, t, _ in self.ten]
                if contiguous(t0s):
                    rate = window_rate(t0s)
                    spin, rinse = ten_features(samples, rate)
                    out.append(("ten", self.ten[0][0], t0s[0], TEN_BLOCKS, rate, spin, rinse))
            self.ten = []
        if seq % MIN_BLOCKS == 0 and len(self.minute) == MIN_BLOCKS:
            t0s = [t for _, t, _ in self.minute]
            if contiguous(t0s):
                samples = np.concatenate([b for _, _, b in self.minute])
                rate = window_rate(t0s)
                out.append(("min", self.minute[0][0], t0s[0], MIN_BLOCKS, rate, minute_features(samples, rate)))
        return out


def read_day_file(path):
    """data/<날짜>/<기기>_raw.bin → {boot_id: [(seq, t0, t1, flags, xyz(200,3) int16), ...]} (seq 순, 중복 제거)."""
    import struct
    head = struct.Struct("<HBBIIIHHI")
    stored = 4 + head.size + BLOCK_N * 6
    boots = {}
    with open(path, "rb") as f:
        data = f.read()
    for off in range(0, len(data) - stored + 1, stored):
        boot = struct.unpack_from("<I", data, off)[0]
        magic, ver, flags, seq, t0, t1, n, ovf, crc = head.unpack_from(data, off + 4)
        if magic != 0x484C or n != BLOCK_N:
            continue
        xyz = np.frombuffer(data, dtype="<i2", count=BLOCK_N * 3, offset=off + 4 + head.size).reshape(BLOCK_N, 3)
        boots.setdefault(boot, {})[seq] = (seq, t0, t1, flags, xyz)
    return {b: [v[s] for s in sorted(v)] for b, v in boots.items()}
