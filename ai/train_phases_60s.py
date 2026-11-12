import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.signal import welch
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix


AXES = ["x", "y", "z"]
PHASES = ["wash", "rinse", "spin", "end"]
LABELS = ["세탁", "헹굼", "탈수", "끝"]
EVENTS = ["start", "rinse", "spin", "end"]
SAMPLE_RATE_HZ = 200
POST_END_DURATION = pd.Timedelta(minutes=2)
FREQUENCY_BANDS_HZ = [(0.5, 3), (3, 8), (8, 18), (18, 35), (35, 60), (60, 100)]
PATTERN_COLUMNS = [f"power_{low}_{high}_hz" for low, high in FREQUENCY_BANDS_HZ]


def vibration_pattern(window):
    samples = window[AXES].to_numpy(dtype=float)
    frequencies, axis_power = welch(
        samples, fs=SAMPLE_RATE_HZ, nperseg=min(len(samples), 2 * SAMPLE_RATE_HZ), axis=0
    )
    power = axis_power.sum(axis=1)
    band_powers = np.array([
        power[(frequencies >= low) & (frequencies < high)].sum()
        for low, high in FREQUENCY_BANDS_HZ
    ])
    total_power = band_powers.sum()
    return band_powers / total_power if total_power else band_powers


def make_table(vibration_path, events_path, window_seconds, include_unlabeled=False):
    events = pd.read_csv(events_path).set_index("event")
    if any((events.index == event).sum() != 1 for event in EVENTS):
        raise ValueError(f"{events_path.name}에 시작·헹굼·탈수·종료 라벨이 하나씩 필요합니다.")

    event_times = pd.to_datetime(events.loc[EVENTS, "time"], format="mixed").dt.tz_localize(None)
    if event_times.isna().any() or not event_times.is_monotonic_increasing or not event_times.is_unique:
        raise ValueError(f"{events_path.name}의 라벨 시간이 시작·헹굼·탈수·종료 순서여야 합니다.")

    vibration = pd.read_csv(vibration_path, usecols=["pc_time", *AXES])
    vibration["pc_time"] = pd.to_datetime(vibration["pc_time"], format="mixed").dt.tz_localize(None)
    vibration = vibration.dropna().set_index("pc_time").sort_index()[AXES]
    vibration = vibration[~vibration.index.duplicated()]
    vibration["magnitude"] = vibration[AXES].pow(2).sum(axis=1).pow(0.5)

    duration = pd.Timedelta(seconds=window_seconds)
    grouped = vibration.resample(duration)
    features = grouped.std().add_suffix("_std")
    features["magnitude_iqr"] = grouped["magnitude"].quantile(0.75) - grouped["magnitude"].quantile(0.25)
    # 약 200Hz로 기록한 데이터에서 수집이 많이 끊긴 구간은 제외합니다.
    features = features.loc[grouped.size() >= 0.8 * SAMPLE_RATE_HZ * window_seconds].dropna()
    features["phase"] = pd.NA
    window_end = features.index + duration

    # 정답은 구간에 붙이는 데만 사용하고 모델에는 진동 특징만 전달합니다.
    # 수집본의 종료 후 2분을 '끝'으로 사용합니다.
    ends = [*event_times.iloc[1:], event_times["end"] + POST_END_DURATION]
    for phase, start, end in zip(PHASES, event_times, ends):
        inside = (features.index >= start) & (window_end <= end)
        features.loc[inside, "phase"] = phase
    labeled = features if include_unlabeled else features.dropna(subset=["phase"])
    patterns = pd.DataFrame(
        [vibration_pattern(grouped.get_group(start)) for start in labeled.index],
        index=labeled.index,
        columns=PATTERN_COLUMNS,
    )
    return labeled.join(patterns)


def load_recordings(folder, window_seconds, include_unlabeled=False):
    recordings = {}
    for events_path in sorted(folder.glob("*_events.csv")):
        name = events_path.stem.removesuffix("_events")
        if name.endswith("_부분"):
            continue
        vibration_path = folder / f"{name}.csv"
        if not vibration_path.is_file():
            vibration_path = folder / f"{name}.csv.gz"
        if not vibration_path.is_file():
            continue
        table = make_table(vibration_path, events_path, window_seconds, include_unlabeled)
        available_phases = set(table["phase"].dropna())
        missing = [label for phase, label in zip(PHASES, LABELS) if phase not in available_phases]
        if missing:
            raise ValueError(f"{name}에 {', '.join(missing)} 구간이 부족합니다. --window-seconds 값을 줄여보세요.")
        recordings[name] = table

    if len(recordings) < 2:
        raise ValueError("진동 CSV와 *_events.csv가 짝을 이루는 전체 기록이 두 건 이상 필요합니다.")
    return recordings


def evaluate(recordings):
    actual, predicted = [], []
    for name, test in recordings.items():
        train = pd.concat([table for key, table in recordings.items() if key != name])
        model = RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42)
        model.fit(train.drop(columns="phase"), train["phase"])
        prediction = model.predict(test.drop(columns="phase"))
        print(f"{name} 정확도 {accuracy_score(test['phase'], prediction):.1%} ({len(test)}구간)")
        actual.extend(test["phase"])
        predicted.extend(prediction)

    print(f"\n전체 정확도 {accuracy_score(actual, predicted):.1%} ({len(actual)}구간)")
    print(classification_report(actual, predicted, labels=PHASES, target_names=LABELS, zero_division=0))
    matrix = confusion_matrix(actual, predicted, labels=PHASES)
    print(pd.DataFrame(matrix, index=pd.Index(LABELS, name="실제"), columns=pd.Index(LABELS, name="예측")))


def main():
    parser = argparse.ArgumentParser(description="세탁·헹굼·탈수·끝 단계 분류 실험")
    parser.add_argument("folder", nargs="?", type=Path, help="진동 CSV와 이벤트 CSV 폴더")
    parser.add_argument("--window-seconds", type=int, default=60, help="진동을 묶는 시간(초), 기본 60")
    args = parser.parse_args()
    if args.window_seconds <= 0:
        parser.error("--window-seconds는 양수여야 합니다.")
    folder = args.folder or Path(input("데이터 폴더 경로: ").strip().strip('"'))
    if not folder.is_dir():
        parser.error(f"폴더를 찾을 수 없습니다. {folder}")

    try:
        recordings = load_recordings(folder, args.window_seconds)
    except ValueError as error:
        parser.error(str(error))
    print(f"{args.window_seconds}초 구간, 전체 기록 {len(recordings)}건")
    evaluate(recordings)


if __name__ == "__main__":
    main()
