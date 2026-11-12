"""알려진 시작 시각 이후, 과거·현재 예측만 사용해 단계 순서를 적용"""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix

from train_phases_60s import LABELS, PHASES, load_recordings


def apply_sequence(probabilities, timestamps, window_seconds, confirmations, threshold):
    """PHASES 순서로 정렬한 확률을 받아 현재 단계 유지 또는 한 단계 전진."""
    state = 0
    consecutive = 0
    previous_time = None
    predictions = []
    duration = pd.Timedelta(seconds=window_seconds)
    for timestamp, probability in zip(timestamps, probabilities):
        # 데이터 공백을 사이에 둔 관측은 연속 확인으로 세지 않습니다.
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


def evaluate(recordings, folder, window_seconds, confirmations, threshold):
    actual, baseline_predictions, sequence_predictions = [], [], []
    for name, full_test in recordings.items():
        train = pd.concat([
            table.dropna(subset=["phase"])
            for key, table in recordings.items() if key != name
        ])
        model = RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42)
        model.fit(train.drop(columns="phase"), train["phase"])

        events = pd.read_csv(folder / f"{name}_events.csv").set_index("event")
        start = pd.Timestamp(events.loc["start", "time"]).tz_localize(None)
        test = full_test.loc[full_test.index >= start]
        # 단계 경계가 섞인 구간도 순서 판단에 포함하고 채점할 때만 제외합니다.
        probabilities = model.predict_proba(test.drop(columns="phase"))
        class_order = [list(model.classes_).index(phase) for phase in PHASES]
        sequence = apply_sequence(
            probabilities[:, class_order], test.index, window_seconds, confirmations, threshold
        )
        baseline = model.classes_[probabilities.argmax(axis=1)]
        scored = test["phase"].notna().to_numpy()
        truth = test.loc[scored, "phase"]
        print(
            f"{name}\n"
            f"  기존 {accuracy_score(truth, baseline[scored]):.1%} / "
            f"순서 반영 {accuracy_score(truth, sequence[scored]):.1%} ({len(truth)}구간)"
        )
        for index in np.flatnonzero(sequence[1:] != sequence[:-1]) + 1:
            # 특징을 모두 관측한 구간 끝 시각에 전환을 확정합니다.
            decision_time = test.index[index] + pd.Timedelta(seconds=window_seconds)
            label = LABELS[PHASES.index(sequence[index])]
            print(f"  {decision_time:%H:%M:%S}에 {label} 전환")
        actual.extend(truth)
        baseline_predictions.extend(baseline[scored])
        sequence_predictions.extend(sequence[scored])

    print(f"\n전체 {len(actual)}구간, 동일한 구간으로 비교")
    for title, predicted in [("기존", baseline_predictions), ("순서 반영", sequence_predictions)]:
        correct = sum(truth == guess for truth, guess in zip(actual, predicted))
        print(f"{title} 전체 정확도 {accuracy_score(actual, predicted):.1%} ({correct}/{len(actual)})")
    print("\n순서 반영 단계별 결과")
    print(classification_report(actual, sequence_predictions, labels=PHASES, target_names=LABELS, zero_division=0))
    matrix = confusion_matrix(actual, sequence_predictions, labels=PHASES)
    print(pd.DataFrame(matrix, index=pd.Index(LABELS, name="실제"), columns=pd.Index(LABELS, name="예측")))


def main():
    parser = argparse.ArgumentParser(description="세탁 → 헹굼 → 탈수 → 끝 순서 적용 및 기존 방식 비교")
    parser.add_argument("folder", nargs="?", type=Path, help="진동 CSV와 이벤트 CSV 폴더")
    parser.add_argument("--window-seconds", type=int, default=60)
    parser.add_argument("--confirmations", type=int, default=2, help="전환에 필요한 연속 구간 수")
    parser.add_argument("--threshold", type=float, default=0.5, help="다음 단계 예측의 최소 확률")
    args = parser.parse_args()
    if args.window_seconds <= 0 or args.confirmations <= 0 or not 0 <= args.threshold <= 1:
        parser.error("구간 길이와 연속 구간 수는 양수, 확률은 0~1이어야 합니다.")
    folder = args.folder or Path(input("데이터 폴더 경로: ").strip().strip('"'))
    if not folder.is_dir():
        parser.error(f"폴더를 찾을 수 없습니다. {folder}")
    try:
        recordings = load_recordings(folder, args.window_seconds, include_unlabeled=True)
    except ValueError as error:
        parser.error(str(error))
    print(f"{args.window_seconds}초 구간, 전체 기록 {len(recordings)}건")
    print(f"다음 단계 확률 {args.threshold:.0%} 이상, {args.confirmations}구간 연속 확인 시 전환")
    print("시작 시각은 주어진 것으로 가정하며, 헹굼·탈수·끝 시각은 채점에만 사용합니다.")
    evaluate(recordings, folder, args.window_seconds, args.confirmations, args.threshold)


if __name__ == "__main__":
    main()
