"""Load only operator-provided model bundles. Never accept pickle uploads over HTTP."""

from functools import lru_cache

from app.config import get_settings

PHASES = ["wash", "rinse", "spin", "end"]
BANDS = [(0.5, 3), (3, 8), (8, 18), (18, 35), (35, 60), (60, 100)]
FEATURES = ["x_std", "y_std", "z_std", "magnitude_std", "magnitude_iqr"] + [
    f"power_{low}_{high}_hz" for low, high in BANDS
]


@lru_cache
def get_bundle():
    import joblib
    import sklearn

    path = get_settings().model_path
    if not path.is_file():
        raise RuntimeError("Model unavailable. Export phases.joblib and set MODEL_PATH.")
    try:
        bundle = joblib.load(path)
        if (bundle.get("format") != 1 or bundle.get("features") != FEATURES
                or set(bundle["model"].classes_) != set(PHASES)
                or bundle.get("sklearn_version") != sklearn.__version__
                or bundle.get("window_seconds", 0) <= 0
                or bundle.get("sample_rate_hz", 0) <= 0
                or bundle.get("confirmations", 0) <= 0
                or not 0 <= bundle.get("threshold", -1) <= 1):
            raise ValueError("Incompatible bundle metadata")
    except Exception as exc:
        raise RuntimeError("Incompatible model bundle. Re-export with the backend environment.") from exc
    return bundle


def extract_features(samples, sample_rate_hz=200):
    import numpy as np
    from scipy.signal import welch

    values = np.asarray(samples, dtype=float)
    magnitude = np.sqrt((values ** 2).sum(axis=1))
    stds = values.std(axis=0, ddof=1).tolist()
    frequencies, axis_power = welch(values, fs=sample_rate_hz,
        nperseg=min(len(values), 2 * sample_rate_hz), axis=0)
    power = axis_power.sum(axis=1)
    bands = np.array([power[(frequencies >= low) & (frequencies < high)].sum() for low, high in BANDS])
    if bands.sum():
        bands /= bands.sum()
    return dict(zip(FEATURES, [*stds, float(magnitude.std(ddof=1)),
        float(np.quantile(magnitude, .75) - np.quantile(magnitude, .25)), *bands.tolist()]))


def predict(features):
    import pandas as pd

    bundle = get_bundle()
    model = bundle["model"]
    probabilities = model.predict_proba(pd.DataFrame([features], columns=FEATURES))[0]
    index = int(probabilities.argmax())
    return str(model.classes_[index]), float(probabilities[index])
