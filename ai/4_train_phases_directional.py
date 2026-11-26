import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, classification_report

from spectral_features import (
    AXES,
    COMBINED_COLUMNS,
    DIRECTIONAL_COLUMNS,
    SPECTRAL_SEGMENT_SECONDS,
    comparison_pattern,
    estimate_sample_rate,
    restore_sample_times,
)


EVENTS = ["start", "rinse", "spin", "end"]
PHASES = ["wash", "rinse", "spin", "end"]
LABELS = ["세탁", "헹굼", "탈수", "끝"]
POST_END_DURATION = pd.Timedelta(minutes=2)
VIBRATION_COLUMNS = ["x_std", "y_std", "z_std", "magnitude_std", "magnitude_iqr"]


def make_table(vibration_path, events_path, window_seconds, vertical_axis):
    events = pd.read_csv(events_path).set_index("event")
    if any((events.index == event).sum() != 1 for event in EVENTS):
        raise ValueError(f"{events_path.name}에 시작·헹굼·탈수·종료 라벨이 하나씩 필요합니다.")

    event_times = pd.to_datetime(events.loc[EVENTS, "time"], format="mixed").dt.tz_localize(None)
    if event_times.isna().any() or not event_times.is_monotonic_increasing or not event_times.is_unique:
        raise ValueError(f"{events_path.name}의 라벨 시간이 시작·헹굼·탈수·종료 순서여야 합니다.")

    vibration = pd.read_csv(vibration_path, usecols=["pc_time", *AXES])
    vibration["pc_time"] = pd.to_datetime(vibration["pc_time"], format="mixed").dt.tz_localize(None)
    vibration = vibration.dropna(subset=["pc_time"]).sort_values("pc_time", kind="stable")
    vibration["pc_time"] = restore_sample_times(vibration["pc_time"])
    vibration = vibration.dropna().set_index("pc_time").sort_index(kind="stable")[AXES]
    vibration = vibration[~vibration.index.duplicated()]
    vibration["magnitude"] = vibration[AXES].pow(2).sum(axis=1).pow(0.5)

    try:
        sample_rate = estimate_sample_rate(vibration.index)
    except ValueError as error:
        raise ValueError(f"{vibration_path.name}: {error}") from error

    duration = pd.Timedelta(seconds=window_seconds)
    grouped = vibration.resample(duration)
    features = grouped.std().add_suffix("_std")
    features["magnitude_iqr"] = grouped["magnitude"].quantile(0.75) - grouped["magnitude"].quantile(0.25)
    features = features.loc[grouped.size() >= 0.8 * sample_rate * window_seconds].dropna()
    # 시작 시각은 주어진 것으로 가정하고, 경계가 섞인 구간도 종료 예측에 사용합니다.
    features = features.loc[features.index >= event_times["start"]].copy()
    features["phase"] = pd.NA
    window_end = features.index + duration

    ends = [*event_times.iloc[1:], event_times["end"] + POST_END_DURATION]
    for phase, start, end in zip(PHASES, event_times, ends):
        inside = (features.index >= start) & (window_end <= end)
        features.loc[inside, "phase"] = phase

    patterns = pd.DataFrame(
        [comparison_pattern(grouped.get_group(start), sample_rate, vertical_axis) for start in features.index],
        index=features.index,
        columns=[*COMBINED_COLUMNS, *DIRECTIONAL_COLUMNS],
    ).dropna()
    table = features.join(patterns, how="inner")
    table.attrs.update(end_time=event_times["end"], sample_rate=sample_rate)
    return table


def load_recordings(folder, window_seconds, vertical_axis):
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

        table = make_table(vibration_path, events_path, window_seconds, vertical_axis)
        available_phases = set(table["phase"].dropna())
        missing = [label for phase, label in zip(PHASES, LABELS) if phase not in available_phases]
        if missing:
            raise ValueError(f"{name}에 {', '.join(missing)} 구간이 부족합니다. --window-seconds 값을 줄여보세요.")
        recordings[name] = table

    if len(recordings) < 2:
        raise ValueError("진동 CSV와 *_events.csv가 짝을 이루는 전체 기록이 두 건 이상 필요합니다.")
    return recordings


def apply_sequence(probabilities, timestamps, window_seconds, confirmations, threshold):
    """다음 단계가 연속으로 확인되면 한 단계만 전진합니다."""
    duration = pd.Timedelta(seconds=window_seconds)
    state = 0
    consecutive = 0
    previous_time = None
    predictions = []

    for timestamp, probability in zip(timestamps, probabilities, strict=True):
        if previous_time is not None and timestamp - previous_time != duration:
            consecutive = 0
        previous_time = timestamp

        next_state = state + 1
        if (
            next_state < len(PHASES)
            and probability.argmax() == next_state
            and probability[next_state] >= threshold
        ):
            consecutive += 1
        else:
            consecutive = 0
        if consecutive >= confirmations:
            state = next_state
            consecutive = 0
        predictions.append(PHASES[state])

    return np.asarray(predictions)


def evaluate(recordings, window_seconds, confirmations, threshold):
    methods = {"3축 합산": COMBINED_COLUMNS, "수직·수평 분리": DIRECTIONAL_COLUMNS}
    actual = []
    baseline_predictions = {method: [] for method in methods}
    sequence_predictions = {method: [] for method in methods}

    for name, test in recordings.items():
        train = pd.concat([table for key, table in recordings.items() if key != name]).dropna(subset=["phase"])
        scored = test["phase"].notna().to_numpy()
        truth = test.loc[scored, "phase"].to_numpy()
        actual.extend(truth)
        print(f"\n{name} ({test.attrs['sample_rate']:.2f} Hz, 평가 {len(truth)}구간)")

        for method, columns in methods.items():
            features = [*VIBRATION_COLUMNS, *columns]
            model = RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42)
            model.fit(train[features], train["phase"])

            probabilities = model.predict_proba(test[features])
            baseline = model.classes_[probabilities.argmax(axis=1)][scored]
            classes = model.classes_.tolist()
            class_order = [classes.index(phase) for phase in PHASES]
            prediction = apply_sequence(
                probabilities[:, class_order], test.index, window_seconds, confirmations, threshold
            )
            scored_prediction = prediction[scored]
            baseline_predictions[method].extend(baseline)
            sequence_predictions[method].extend(scored_prediction)

            spin_misses = np.count_nonzero((truth == "spin") & (scored_prediction != "spin"))
            spin_false_alarms = np.count_nonzero((truth != "spin") & (scored_prediction == "spin"))
            end_windows = test.index[prediction == "end"]
            end_result = "미탐지"
            if len(end_windows):
                decision_time = end_windows[0] + pd.Timedelta(seconds=window_seconds)
                error = (decision_time - test.attrs["end_time"]).total_seconds()
                end_result = f"{error:+.1f}초"

            print(
                f"  {method}: 정확도 {accuracy_score(truth, baseline):.1%} → "
                f"{accuracy_score(truth, scored_prediction):.1%} / "
                f"탈수 누락 {spin_misses}·오탐 {spin_false_alarms} / 종료 오차 {end_result}"
            )

    for method, predictions in sequence_predictions.items():
        print(
            f"\n{method} 전체 정확도 {accuracy_score(actual, baseline_predictions[method]):.1%} → "
            f"{accuracy_score(actual, predictions):.1%} ({len(actual)}구간)"
        )
        print(classification_report(actual, predictions, labels=PHASES, target_names=LABELS, zero_division=0))


def main():
    parser = argparse.ArgumentParser(description="세탁 단계 분류에서 3축 합산과 수직·수평 분리를 비교")
    parser.add_argument("folder", nargs="?", type=Path, help="진동 CSV와 이벤트 CSV 폴더")
    parser.add_argument("--window-seconds", type=int, default=60, help="진동을 묶는 시간(초), 기본 60")
    parser.add_argument("--vertical-axis", choices=AXES, required=True, help="센서 설치 방향의 수직축")
    parser.add_argument("--confirmations", type=int, default=2, help="다음 단계 전환에 필요한 연속 구간 수")
    parser.add_argument("--threshold", type=float, default=0.5, help="다음 단계의 최소 예측 확률")
    args = parser.parse_args()
    if args.window_seconds < SPECTRAL_SEGMENT_SECONDS:
        parser.error(f"방향별 주파수 비교에는 {SPECTRAL_SEGMENT_SECONDS}초 이상의 구간이 필요합니다.")
    if args.confirmations <= 0 or not 0 <= args.threshold <= 1:
        parser.error("연속 구간 수는 양수, 확률은 0~1이어야 합니다.")
    folder = args.folder or Path(input("데이터 폴더 경로: ").strip().strip('"'))
    if not folder.is_dir():
        parser.error(f"폴더를 찾을 수 없습니다. {folder}")

    try:
        recordings = load_recordings(folder, args.window_seconds, args.vertical_axis)
    except ValueError as error:
        parser.error(str(error))
    print(f"{args.window_seconds}초 구간, 전체 기록 {len(recordings)}건")
    print(f"수직축 {args.vertical_axis}, 종료 오차는 첫 종료 예측 시각 − 실제 종료 시각")
    print(f"세탁 → 헹굼 → 탈수 → 끝, 다음 단계 확률 {args.threshold:.0%} 이상 {args.confirmations}구간 연속 확인")
    print("정확도는 순서 적용 전 → 후, 탈수 및 종료 지표는 순서 적용 후")
    evaluate(recordings, args.window_seconds, args.confirmations, args.threshold)


if __name__ == "__main__":
    main()
