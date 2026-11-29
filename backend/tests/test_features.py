import sys
from pathlib import Path

import numpy as np
import pandas as pd

from app.inference import BANDS, FEATURES, extract_features


def test_runtime_features_match_training():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ai"))
    from train_phases_60s import vibration_pattern

    samples = np.random.default_rng(7).normal(size=(12000, 3))
    frame = pd.DataFrame(samples, columns=["x", "y", "z"])
    frame["magnitude"] = np.sqrt((samples ** 2).sum(axis=1))
    expected = [*frame.std().tolist(), frame.magnitude.quantile(.75) - frame.magnitude.quantile(.25),
        *vibration_pattern(frame).tolist()]
    actual = extract_features(samples)
    assert list(actual) == FEATURES
    np.testing.assert_allclose(list(actual.values()), expected, rtol=1e-10)


def test_model_export_can_be_loaded(service, tmp_path, monkeypatch):
    from app import export_model
    from app.inference import get_bundle, predict

    _, _, settings = service
    folder = tmp_path / "recordings"
    folder.mkdir()
    for number in (1, 2):
        times = pd.date_range("2026-11-01T00:00:00", periods=60000, freq="5ms")
        samples = np.random.default_rng(number).normal(size=(60000, 3))
        frame = pd.DataFrame(samples, columns=["x", "y", "z"])
        frame.insert(0, "pc_time", times)
        frame.to_csv(folder / f"recording-{number}.csv", index=False)
        pd.DataFrame({"event": ["start", "rinse", "spin", "end"],
            "time": [times[0], times[12000], times[24000], times[36000]]}).to_csv(
                folder / f"recording-{number}_events.csv", index=False)
    monkeypatch.setattr(sys, "argv", ["export_model", str(folder), "--output", str(settings.model_path)])
    export_model.main()
    get_bundle.cache_clear()
    bundle = get_bundle()
    assert bundle["remaining_seconds"] == {"wash": 180., "rinse": 120., "spin": 60.}
    phase, confidence = predict(extract_features(samples[:12000]))
    assert phase in {"wash", "rinse", "spin", "end"} and 0 <= confidence <= 1


def test_generated_vapid_keys_encrypt_push(service, push_subscription, monkeypatch, capsys):
    import requests
    from app.generate_keys import main
    from app.worker import send_push

    _, _, settings = service
    main()
    generated = dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())
    settings.vapid_public_key = generated["VAPID_PUBLIC_KEY"]
    from pydantic import SecretStr
    settings.vapid_private_key = SecretStr(generated["VAPID_PRIVATE_KEY"])
    posted = []
    def post(endpoint, **kwargs):
        posted.append((endpoint, kwargs))
        response = requests.Response()
        response.status_code = 201
        return response
    monkeypatch.setattr(requests, "post", post)
    sub = push_subscription["subscription"]
    send_push({"push_endpoint": sub["endpoint"], "push_p256dh": sub["keys"]["p256dh"],
        "push_auth": sub["keys"]["auth"]}, {"body": "finished", "tag": "done-1"})
    assert len(posted) == 1
    assert posted[0][1]["headers"]["content-encoding"] == "aes128gcm"
    assert posted[0][1]["headers"]["authorization"].startswith("vapid ")
    assert b"finished" not in posted[0][1]["data"]
