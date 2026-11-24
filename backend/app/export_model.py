"""Train the existing phase classifier on all labelled recordings and export a runtime bundle."""

import argparse
import sys
from pathlib import Path


def main():
    import joblib
    import pandas as pd
    import sklearn
    from sklearn.ensemble import RandomForestClassifier

    from app.inference import FEATURES, PHASES

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path, default=Path("models/phases.joblib"))
    parser.add_argument("--window-seconds", type=int, default=60)
    parser.add_argument("--confirmations", type=int, default=2)
    parser.add_argument("--threshold", type=float, default=.5)
    args = parser.parse_args()
    if args.window_seconds <= 0 or args.confirmations <= 0 or not 0 <= args.threshold <= 1:
        parser.error("Window/confirmations must be positive; threshold must be between 0 and 1.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ai"))
    from train_phases_60s import load_recordings, SAMPLE_RATE_HZ

    recordings = load_recordings(args.folder, args.window_seconds)
    table = pd.concat(recordings.values())
    model = RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42)
    model.fit(table[FEATURES], table["phase"])
    # Label durations calibrate remaining time; never infer completion from this estimate.
    durations = {phase: [] for phase in PHASES[:-1]}
    for events_path in sorted(args.folder.glob("*_events.csv")):
        if events_path.stem.removesuffix("_events") not in recordings:
            continue
        events = pd.read_csv(events_path).set_index("event")
        times = pd.to_datetime(events.loc[["start", "rinse", "spin", "end"], "time"], format="mixed")
        for index, phase in enumerate(PHASES[:-1]):
            durations[phase].append((times.iloc[-1] - times.iloc[index]).total_seconds())
    remaining = {phase: float(pd.Series(values).median()) for phase, values in durations.items()}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(dict(format=1, model=model, features=FEATURES, sample_rate_hz=SAMPLE_RATE_HZ,
        sklearn_version=sklearn.__version__, window_seconds=args.window_seconds,
        confirmations=args.confirmations, threshold=args.threshold, remaining_seconds=remaining), args.output)
    print(f"Exported {len(recordings)} recordings / {len(table)} windows to {args.output}")


if __name__ == "__main__":
    main()
