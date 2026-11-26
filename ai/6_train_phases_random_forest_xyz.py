"""Random Forest: 3축 에너지 합산, 회차 단위 교차검증 및 날짜 기준 새 기록 평가.

python ai/6_train_phases_random_forest_xyz.py "데이터 폴더" --evaluation both
정확도 비교용 실험이며 배포 모델은 저장하지 않습니다.
"""

import argparse
import csv
from datetime import date
import gzip
from pathlib import Path

import numpy as np
import pandas as pd
import scipy
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix

from spectral_features import (
    AXES, COMBINED_COLUMNS, SPECTRAL_SEGMENT_SECONDS,
    combined_pattern, estimate_sample_rate, restore_sample_times,
)


EVENTS = ["start", "rinse", "spin", "end"]
PHASES = ["wash", "rinse", "spin", "end"]
LABELS = ["세탁", "헹굼", "탈수", "끝"]
POST_END_DURATION = pd.Timedelta(minutes=2)
VIBRATION_COLUMNS = ["x_std", "y_std", "z_std", "magnitude_std", "magnitude_iqr"]
FEATURES = [*VIBRATION_COLUMNS, *COMBINED_COLUMNS]
MODEL_NAME = "random_forest_xyz"


def make_table(vibration_path, events_path, window_seconds):
    """기존 4번 실험과 같은 전처리·라벨·특성을 사용합니다."""
    events = pd.read_csv(events_path).set_index("event")
    if any((events.index == event).sum() != 1 for event in EVENTS):
        raise ValueError("시작·헹굼·탈수·종료 라벨이 하나씩 필요합니다.")
    event_times = pd.to_datetime(events.loc[EVENTS, "time"], format="mixed").dt.tz_localize(None)
    if event_times.isna().any() or not event_times.is_monotonic_increasing or not event_times.is_unique:
        raise ValueError("라벨 시간이 시작·헹굼·탈수·종료 순서여야 합니다.")

    vibration = pd.read_csv(vibration_path, usecols=["pc_time", *AXES])
    vibration["pc_time"] = pd.to_datetime(vibration["pc_time"], format="mixed").dt.tz_localize(None)
    vibration = vibration.dropna(subset=["pc_time"]).sort_values("pc_time", kind="stable")
    vibration["pc_time"] = restore_sample_times(vibration["pc_time"])
    vibration = vibration.dropna().set_index("pc_time").sort_index(kind="stable")[AXES]
    vibration = vibration[~vibration.index.duplicated()]
    vibration["magnitude"] = vibration[AXES].pow(2).sum(axis=1).pow(0.5)
    sample_rate = estimate_sample_rate(vibration.index)

    duration = pd.Timedelta(seconds=window_seconds)
    grouped = vibration.resample(duration)
    features = grouped.std().add_suffix("_std")
    features["magnitude_iqr"] = grouped["magnitude"].quantile(0.75) - grouped["magnitude"].quantile(0.25)
    features = features.loc[grouped.size() >= 0.8 * sample_rate * window_seconds].dropna()
    features = features.loc[features.index >= event_times["start"]].copy()
    features["phase"] = pd.NA
    window_end = features.index + duration
    ends = [*event_times.iloc[1:], event_times["end"] + POST_END_DURATION]
    for phase, start, end in zip(PHASES, event_times, ends, strict=True):
        features.loc[(features.index >= start) & (window_end <= end), "phase"] = phase

    patterns = pd.DataFrame(
        [combined_pattern(grouped.get_group(start), sample_rate) for start in features.index],
        index=features.index, columns=COMBINED_COLUMNS,
    ).dropna()
    table = features.join(patterns, how="inner")
    table.attrs.update(start_time=event_times["start"], end_time=event_times["end"], sample_rate=sample_rate)
    missing = [label for phase, label in zip(PHASES, LABELS) if phase not in set(table["phase"].dropna())]
    if missing:
        raise ValueError(f"{', '.join(missing)} 구간이 부족합니다. --window-seconds 값을 줄여보세요.")
    return table


def load_recordings(folder, window_seconds):
    recordings, manifest, paired = {}, [], set()
    for events_path in sorted(folder.rglob("*_events.csv")):
        name = events_path.stem.removesuffix("_events")
        candidates = [events_path.with_name(name + suffix) for suffix in (".csv", ".csv.gz")]
        vibration_path = next((path for path in candidates if path.is_file()), None)
        paired.update(path for path in candidates if path.is_file())
        key = events_path.relative_to(folder).as_posix().removesuffix("_events.csv")
        reason = "부분 기록" if name.endswith("_부분") else "진동 파일 없음" if vibration_path is None else ""
        if reason:
            print(f"제외 {key}: {reason}", flush=True)
            manifest.append(dict(recording=key, status="excluded", reason=reason))
            continue
        try:
            table = make_table(vibration_path, events_path, window_seconds)
        except (ValueError, KeyError, OSError) as error:
            raise ValueError(f"{events_path}: {error}") from error
        recordings[key] = table
        counts = table["phase"].value_counts()
        row = dict(recording=key, status="used", reason="", sample_rate=table.attrs["sample_rate"],
                   start_time=table.attrs["start_time"], end_time=table.attrs["end_time"],
                   **{phase + "_windows": int(counts.get(phase, 0)) for phase in PHASES})
        manifest.append(row)
        print(f"사용 {key}: " + ", ".join(f"{label} {counts.get(phase, 0)}" for phase, label in zip(PHASES, LABELS)), flush=True)

    # 목록·날짜별 통합 라벨 CSV는 진동 파일로 취급하지 않습니다.
    raw_files = set(folder.rglob("*.csv")) | set(folder.rglob("*.csv.gz"))
    for path in sorted(raw_files - paired):
        if path.name.endswith("_events.csv"):
            continue
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8-sig", newline="") as stream:
            header = next(csv.reader(stream), [])
        if set(["pc_time", *AXES]).issubset(header):
            key = path.relative_to(folder).as_posix()
            print(f"제외 {key}: 이벤트 라벨 없음", flush=True)
            manifest.append(dict(recording=key, status="excluded", reason="이벤트 라벨 없음"))
    if len(recordings) < 2:
        raise ValueError("전체 라벨과 진동 파일이 짝을 이루는 기록이 두 건 이상 필요합니다.")
    return recordings, manifest


def apply_sequence(probabilities, timestamps, window_seconds, confirmations, threshold):
    """다음 단계가 최다 확률이면서 임계값 이상인 연속 구간에서만 전진."""
    duration = pd.Timedelta(seconds=window_seconds)
    state, consecutive, previous_time = 0, 0, None
    predictions = []
    for timestamp, probability in zip(timestamps, probabilities, strict=True):
        if previous_time is not None and timestamp - previous_time != duration:
            consecutive = 0
        previous_time = timestamp
        next_state = state + 1
        if next_state < len(PHASES) and probability.argmax() == next_state and probability[next_state] >= threshold:
            consecutive += 1
        else:
            consecutive = 0
        if consecutive >= confirmations:
            state, consecutive = next_state, 0
        predictions.append(PHASES[state])
    return np.asarray(predictions)


def fit_model(recordings):
    train = pd.concat(list(recordings.values())).dropna(subset=["phase"])
    model = RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42)
    model.fit(train[FEATURES], train["phase"])
    return model


def split_recordings(recordings, cutoff):
    old = {name: table for name, table in recordings.items() if table.attrs["start_time"].date() <= cutoff}
    new = {name: table for name, table in recordings.items() if table.attrs["start_time"].date() > cutoff}
    return old, new


def evaluate(recordings, evaluation, args, fixed_train=None, fit_model_fn=None):
    """fixed_train이 없으면 회차 단위 LOO, 있으면 고정 학습 집합으로 평가."""
    if fixed_train is not None and set(recordings) & set(fixed_train):
        raise ValueError("학습 회차와 평가 회차가 중복됩니다.")
    fit_model_fn = fit_model if fit_model_fn is None else fit_model_fn
    fixed_model = fit_model_fn(fixed_train) if fixed_train is not None else None
    rows, window_rows = [], []
    print(f"\n=== {evaluation} ({len(recordings)}회차) ===", flush=True)
    for name, test in recordings.items():
        train = fixed_train if fixed_train is not None else {key: table for key, table in recordings.items() if key != name}
        model = fixed_model if fixed_model is not None else fit_model_fn(train)
        probabilities = model.predict_proba(test[FEATURES])
        class_order = [model.classes_.tolist().index(phase) for phase in PHASES]
        sequence = apply_sequence(probabilities[:, class_order], test.index, args.window_seconds, args.confirmations, args.threshold)
        scored = test["phase"].notna().to_numpy()
        truth = test.loc[scored, "phase"].to_numpy()
        end_windows = test.index[sequence == "end"]
        error = (end_windows[0] + pd.Timedelta(seconds=args.window_seconds) - test.attrs["end_time"]).total_seconds() if len(end_windows) else None
        row = dict(evaluation=evaluation, recording=name, train_recordings=len(train), windows=len(truth),
                   sequence_accuracy=accuracy_score(truth, sequence[scored]),
                   spin_misses=int(np.count_nonzero((truth == "spin") & (sequence[scored] != "spin"))),
                   spin_false_alarms=int(np.count_nonzero((truth != "spin") & (sequence[scored] == "spin"))),
                   end_error_seconds=error)
        rows.append(row)
        for timestamp, actual, predicted in zip(test.index[scored], truth, sequence[scored], strict=True):
            window_rows.append(dict(evaluation=evaluation, recording=name, window_start=timestamp,
                                    actual=actual, sequence_prediction=predicted))
        end_text = "미탐지" if error is None else f"{error:+.1f}초"
        print(f"{name}: 정확도 {row['sequence_accuracy']:.1%} ({len(truth)}구간) / "
              f"탈수 누락 {row['spin_misses']}·오탐 {row['spin_false_alarms']} / 종료 {end_text}", flush=True)

    windows = pd.DataFrame(window_rows)
    reports, matrices = [], []
    predicted = windows["sequence_prediction"]
    report = classification_report(windows.actual, predicted, labels=PHASES, target_names=LABELS, zero_division=0, output_dict=True)
    accuracy = accuracy_score(windows.actual, predicted)
    errors = [row["end_error_seconds"] for row in rows]
    summary = dict(evaluation=evaluation, stage="sequence", recordings=len(recordings), windows=len(windows),
                   accuracy=accuracy, macro_f1=report["macro avg"]["f1-score"], spin_f1=report["탈수"]["f1-score"],
                   spin_misses=sum(row["spin_misses"] for row in rows),
                   spin_false_alarms=sum(row["spin_false_alarms"] for row in rows),
                   end_detected_after=sum(error is not None and error >= 0 for error in errors),
                   end_early=sum(error is not None and error < 0 for error in errors),
                   end_missed=errors.count(None))
    print(f"\n{evaluation}: 순서 적용 후 전체 정확도 {accuracy:.2%} ({len(windows)}구간)")
    print(classification_report(windows.actual, predicted, labels=PHASES, target_names=LABELS, zero_division=0, digits=3))
    matrix = confusion_matrix(windows.actual, predicted, labels=PHASES)
    print(pd.DataFrame(matrix, index=pd.Index(LABELS, name="실제"), columns=pd.Index(LABELS, name="예측")))
    for phase, label in zip(PHASES, LABELS):
        reports.append(dict(evaluation=evaluation, stage="sequence", phase=phase, **report[label]))
    for i, actual in enumerate(PHASES):
        for j, prediction in enumerate(PHASES):
            matrices.append(dict(evaluation=evaluation, stage="sequence", actual=actual, predicted=prediction, count=int(matrix[i, j])))
    return dict(summary=[summary], recordings=rows, predictions=window_rows, phases=reports, confusion=matrices)


def main(*, model_name=MODEL_NAME, model_label="Random Forest", fit_model_fn=None, model_settings=None):
    """모델별 실행 파일이 동일한 전처리·평가·저장 방식을 사용합니다."""
    parser = argparse.ArgumentParser(description=f"{model_label} 3축 합산 전용: 기존 재현·전체 LOO·새 기록 평가")
    parser.add_argument("folder", nargs="?", type=Path, help="날짜별 폴더를 포함하는 데이터 루트")
    parser.add_argument("--evaluation", choices=("loo", "holdout", "both"), default="both")
    parser.add_argument("--holdout-after", type=date.fromisoformat, default=date(2026, 11, 8))
    parser.add_argument("--window-seconds", type=int, default=60)
    parser.add_argument("--confirmations", type=int, default=2)
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent / "results" / model_name)
    args = parser.parse_args()
    if args.window_seconds < SPECTRAL_SEGMENT_SECONDS or args.confirmations <= 0 or not 0 <= args.threshold <= 1:
        parser.error(f"구간은 {SPECTRAL_SEGMENT_SECONDS}초 이상, 연속 확인은 양수, 확률은 0~1이어야 합니다.")
    folder = args.folder or Path(input("데이터 폴더 경로: ").strip().strip('"'))
    if not folder.is_dir():
        parser.error(f"폴더를 찾을 수 없습니다: {folder}")
    try:
        recordings, manifest = load_recordings(folder, args.window_seconds)
        old, new = split_recordings(recordings, args.holdout_after)
        if args.evaluation in ("holdout", "both") and (not old or not new):
            raise ValueError("날짜 기준 이전 학습 기록과 이후 평가 기록이 각각 한 건 이상 필요합니다.")
        if args.evaluation == "both" and len(old) < 2:
            raise ValueError("기존 기록 재현 교차검증에는 이전 기록이 두 건 이상 필요합니다.")
    except (ValueError, OSError) as error:
        parser.error(str(error))

    print(f"\n{model_label} / 입력 {len(FEATURES)}개 / 전체 {len(recordings)}건 / 이전 {len(old)}건·이후 {len(new)}건")
    print(f"{args.window_seconds}초, 세탁 → 헹굼 → 탈수 → 끝 / 다음 단계 최다 확률·{args.threshold:.0%} 이상 {args.confirmations}구간 연속")
    print("시작 시각은 주어진 것으로 가정. 단계 경계 혼합 구간은 순서 판단에 사용하되 학습·채점에서 제외.")
    print("종료 뒤 2분까지 채점. 종료 오차 = 첫 종료 예측 구간 끝 − 실제 종료 시각. 모든 지표는 순서 적용 후 기준.")
    jobs = []
    if args.evaluation == "both":
        jobs.append(("old_loo", old, None))
    if args.evaluation in ("loo", "both"):
        jobs.append(("all_loo", recordings, None))
    if args.evaluation in ("holdout", "both"):
        jobs.append(("new_holdout", new, old))
    output = {key: [] for key in ("summary", "recordings", "predictions", "phases", "confusion")}
    for evaluation, test, train in jobs:
        result = evaluate(test, evaluation, args, train, fit_model_fn=fit_model_fn)
        for key, rows in result.items():
            output[key].extend(rows)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    if model_settings is None:
        model_settings = dict(n_estimators=200, class_weight="balanced", random_state=42)
    settings = dict(model=model_name, window_seconds=args.window_seconds, confirmations=args.confirmations,
                    threshold=args.threshold, holdout_after=args.holdout_after.isoformat(),
                    **model_settings,
                    numpy_version=np.__version__, pandas_version=pd.__version__,
                    scipy_version=scipy.__version__, sklearn_version=sklearn.__version__)
    for name, rows in {**output, "manifest": manifest}.items():
        pd.DataFrame([{**settings, **row} for row in rows]).to_csv(args.output_dir / f"{name}.csv", index=False, encoding="utf-8-sig")
    print("\n=== 전체 비교 ===")
    print(pd.DataFrame(output["summary"])[["evaluation", "stage", "recordings", "windows", "accuracy", "macro_f1"]].to_string(index=False))
    print(f"\n결과 저장: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
