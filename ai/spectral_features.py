import numpy as np
import pandas as pd
from scipy.signal import welch


AXES = ["x", "y", "z"]
FREQUENCY_BANDS_HZ = [(0.5, 3), (3, 8), (8, 18), (18, 35), (35, 60), (60, 100)]
COMPARISON_BANDS_HZ = [*FREQUENCY_BANDS_HZ, (12.65, 13.0625), (13.0625, 13.75)]
SPECTRAL_SEGMENT_SECONDS = 8
COMBINED_COLUMNS = [f"combined_power_{low}_{high}_hz" for low, high in COMPARISON_BANDS_HZ]
DIRECTIONAL_COLUMNS = [
    f"{direction}_power_{low}_{high}_hz"
    for direction in ("vertical", "horizontal")
    for low, high in COMPARISON_BANDS_HZ
]


def sample_intervals_seconds(timestamps):
    nanoseconds = timestamps.to_numpy(dtype="datetime64[ns]").astype(np.int64)
    return np.diff(nanoseconds) / 1e9


def restore_sample_times(timestamps):
    """Expand recordings that store one PC timestamp for a block of samples."""
    block_starts = np.flatnonzero(timestamps.ne(timestamps.shift()).to_numpy())
    if len(block_starts) < 2:
        return timestamps

    counts = np.diff(np.append(block_starts, len(timestamps)))
    samples_per_block = int(np.median(counts))
    if samples_per_block < 2:
        return timestamps

    intervals = sample_intervals_seconds(timestamps.iloc[block_starts])
    typical_block_duration = np.median(intervals)
    steps = np.full(len(counts), typical_block_duration / samples_per_block)
    adjacent = (counts[:-1] == samples_per_block) & (
        np.abs(intervals - typical_block_duration) <= 0.25 * typical_block_duration
    )
    steps[:-1] = np.where(adjacent, intervals / samples_per_block, steps[:-1])

    # The next block anchors its start even if a capture gap precedes it.
    sample_positions = np.arange(len(timestamps)) - np.repeat(block_starts, counts)
    offsets = sample_positions * np.repeat(steps, counts)
    return timestamps + pd.to_timedelta(offsets, unit="s")


def estimate_sample_rate(timestamps):
    intervals = sample_intervals_seconds(timestamps)
    if not len(intervals):
        raise ValueError("샘플링 속도를 계산할 수 있는 진동 기록이 부족합니다.")

    typical_interval = np.median(intervals)
    block_size = max(1, round(1 / typical_interval))
    elapsed = np.concatenate(([0.0], intervals.cumsum()))
    gaps = np.concatenate(([0], (intervals > 1.5 * typical_interval).cumsum()))
    uninterrupted = gaps[block_size:] == gaps[:-block_size]
    spans = (elapsed[block_size:] - elapsed[:-block_size])[uninterrupted]
    if not len(spans):
        raise ValueError("샘플링 속도를 계산할 연속 1초 기록이 없습니다.")

    # 1초 안팎의 간격을 사용해 밀리초로 반올림된 개별 타임스탬프의 영향을 줄입니다.
    sample_rate = block_size / np.median(spans)
    if sample_rate < 2 * COMPARISON_BANDS_HZ[-1][1]:
        raise ValueError("12.9Hz와 13.3Hz를 비교하기에 기록의 샘플링 속도가 부족합니다.")
    return sample_rate


def _band_powers(window, sample_rate):
    nperseg = round(SPECTRAL_SEGMENT_SECONDS * sample_rate)
    intervals = sample_intervals_seconds(window.index)
    breaks = np.flatnonzero(intervals > 1.5 / sample_rate) + 1
    samples = window[AXES].to_numpy(dtype=float)
    spectra, weights = [], []

    # 수집 공백을 이어 붙이면 실제로 없던 주파수 성분이 생길 수 있습니다.
    for segment in np.split(samples, breaks):
        if len(segment) < nperseg:
            continue
        frequencies, axis_power = welch(segment, fs=sample_rate, nperseg=nperseg, axis=0)
        spectra.append(axis_power)
        weights.append(1 + (len(segment) - nperseg) // (nperseg - nperseg // 2))

    if not spectra:
        return np.full((len(COMPARISON_BANDS_HZ), len(AXES)), np.nan)

    axis_power = np.average(spectra, axis=0, weights=weights)
    frequency_step = frequencies[1] - frequencies[0]
    return np.array([
        axis_power[(frequencies >= low) & (frequencies < high)].sum(axis=0) * frequency_step
        for low, high in COMPARISON_BANDS_HZ
    ])


def combined_pattern(window, sample_rate):
    """센서 설치 방향을 지정하지 않고 x/y/z 주파수 에너지를 합산합니다."""
    return _band_powers(window, sample_rate).sum(axis=1)


def comparison_pattern(window, sample_rate, vertical_axis):
    band_powers = _band_powers(window, sample_rate)
    vertical_index = AXES.index(vertical_axis)
    horizontal_indices = [index for index in range(len(AXES)) if index != vertical_index]
    return np.concatenate((
        band_powers.sum(axis=1),
        band_powers[:, vertical_index],
        band_powers[:, horizontal_indices].sum(axis=1),
    ))
