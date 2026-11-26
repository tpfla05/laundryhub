"""주파수 입력 결합과 종료 확인 구간 수를 한 번에 비교"""

import argparse
from importlib import import_module
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, f1_score

from spectral_features import AXES, COMBINED_COLUMNS, DIRECTIONAL_COLUMNS, SPECTRAL_SEGMENT_SECONDS


# 번호가 붙은 파일명은 import 문에서 직접 사용할 수 없습니다.
directional = import_module("4_train_phases_directional")
CONFIRMATIONS = 2
THRESHOLD = 0.5
VARIANTS = (
    "3축 합산·종료 2구간",
    "입력 결합·종료 2구간",
    "입력 결합·종료 1구간",
)


def predict_sequence(train, test, frequency_columns, window_seconds):
    features = [*directional.VIBRATION_COLUMNS, *frequency_columns]
    model = RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42)
    model.fit(train[features], train["phase"])

    classes = model.classes_.tolist()
    class_order = [classes.index(phase) for phase in directional.PHASES]
    probabilities = model.predict_proba(test[features])[:, class_order]
    sequence = directional.apply_sequence(probabilities, test.index, window_seconds, CONFIRMATIONS, THRESHOLD)
    return sequence, probabilities


def confirm_end_once(sequence, probabilities):
    """이미 탈수 상태에 들어간 다음 구간부터 종료를 한 번의 예측으로 확정합니다."""
    end_index = directional.PHASES.index("end")
    following_probabilities = probabilities[1:]
    eligible = (
        (sequence[:-1] == "spin")
        & (following_probabilities.argmax(axis=1) == end_index)
        & (following_probabilities[:, end_index] >= THRESHOLD)
    )
    matches = np.flatnonzero(eligible)
    if not len(matches):
        return sequence

    prediction = sequence.copy()
    prediction[matches[0] + 1:] = "end"
    return prediction


def first_end_error(test, prediction, window_seconds):
    end_windows = test.index[prediction == "end"]
    if not len(end_windows):
        return None

    decision_time = end_windows[0] + pd.Timedelta(seconds=window_seconds)
    return (decision_time - test.attrs["end_time"]).total_seconds()


def evaluate(recordings, window_seconds):
    actual = []
    predictions = {variant: [] for variant in VARIANTS}
    end_errors = {variant: [] for variant in VARIANTS}

    for name, test in recordings.items():
        train = pd.concat([table for key, table in recordings.items() if key != name]).dropna(subset=["phase"])
        baseline, _ = predict_sequence(train, test, COMBINED_COLUMNS, window_seconds)
        combined, probabilities = predict_sequence(train, test, [*COMBINED_COLUMNS, *DIRECTIONAL_COLUMNS], window_seconds)
        end_once = confirm_end_once(combined, probabilities)

        scored = test["phase"].notna().to_numpy()
        truth = test.loc[scored, "phase"].to_numpy()
        actual.extend(truth)
        print(f"\n{name} ({len(truth)}구간)")

        for variant, prediction in zip(VARIANTS, (baseline, combined, end_once), strict=True):
            scored_prediction = prediction[scored]
            predictions[variant].extend(scored_prediction)
            error = first_end_error(test, prediction, window_seconds)
            end_errors[variant].append(error)
            end_result = "미탐지" if error is None else f"{error:+.1f}초"
            print(f"  {variant}: 정확도 {accuracy_score(truth, scored_prediction):.1%} / 종료 오차 {end_result}")

    print(f"\n전체 비교 ({len(recordings)}회차, {len(actual)}구간)")
    spin_truth = np.asarray(actual) == "spin"
    for variant, predicted in predictions.items():
        errors = end_errors[variant]
        detected = sum(error is not None and error >= 0 for error in errors)
        early = sum(error is not None and error < 0 for error in errors)
        missed = errors.count(None)
        spin_f1 = f1_score(spin_truth, np.asarray(predicted) == "spin", zero_division=0)
        print(
            f"  {variant}: 정확도 {accuracy_score(actual, predicted):.1%} / 탈수 F1 {spin_f1:.2f} / "
            f"종료 후 탐지 {detected}회·조기 오탐 {early}회·미탐지 {missed}회"
        )


def main():
    parser = argparse.ArgumentParser(description="3축 합산과 방향별 특성을 결합하고 종료 확인 조건을 비교")
    parser.add_argument("folder", nargs="?", type=Path, help="진동 CSV와 이벤트 CSV 폴더")
    parser.add_argument("--window-seconds", type=int, default=60, help="진동을 묶는 시간(초), 기본 60")
    parser.add_argument("--vertical-axis", choices=AXES, required=True, help="센서 설치 방향의 수직축")
    args = parser.parse_args()

    if args.window_seconds < SPECTRAL_SEGMENT_SECONDS:
        parser.error(f"주파수 비교에는 {SPECTRAL_SEGMENT_SECONDS}초 이상의 구간이 필요합니다.")
    folder = args.folder or Path(input("데이터 폴더 경로: ").strip().strip('"'))
    if not folder.is_dir():
        parser.error(f"폴더를 찾을 수 없습니다. {folder}")

    try:
        recordings = directional.load_recordings(folder, args.window_seconds, args.vertical_axis)
    except ValueError as error:
        parser.error(str(error))

    print(f"{args.window_seconds}초 구간, 전체 기록 {len(recordings)}건, 수직축 {args.vertical_axis}")
    print(f"세탁 → 헹굼 → 탈수 → 끝, 다음 단계가 최다 확률이고 {THRESHOLD:.0%} 이상일 때 확인")
    print("종료 오차는 첫 종료 예측 시각 − 실제 종료 시각")
    evaluate(recordings, args.window_seconds)


if __name__ == "__main__":
    main()
