from pathlib import Path

import pandas as pd
from sklearn.ensemble import RandomForestClassifier

folder = Path(input("데이터 폴더 경로: ").strip().strip('"'))


def make_table(name):
    vibration = pd.read_csv(folder / f"{name}.csv")
    events = pd.read_csv(folder / f"{name}_events.csv")

    vibration["pc_time"] = pd.to_datetime(vibration["pc_time"], format="mixed")
    events["time"] = pd.to_datetime(events["time"]).dt.tz_localize(None)
    event_times = events.set_index("event")["time"]

    windows = vibration.set_index("pc_time")[["x", "y", "z"]].resample("10s").std()
    windows.columns = ["x_std", "y_std", "z_std"]
    windows["phase"] = "unlabeled"
    window_end = windows.index + pd.Timedelta(seconds=10)

    for phase, begin, end in [
        ("wash", "start", "rinse"),
        ("rinse", "rinse", "spin"),
        ("spin", "spin", "end"),
    ]:
        inside = (windows.index >= event_times[begin]) & (window_end <= event_times[end])
        windows.loc[inside, "phase"] = phase

    return windows[windows["phase"] != "unlabeled"]


train = pd.concat([
    make_table("20261102_washer-1_1624-1710_라벨"),
    make_table("20261102_washer-3_1730-1822_라벨"),
])
test = make_table("20261102_washer-4_1756-1846_라벨")

features = ["x_std", "y_std", "z_std"]
model = RandomForestClassifier(
    n_estimators=200,
    class_weight="balanced",
    random_state=42,
)

# 학습할 때는 흔들림 숫자와 정답을 함께 줍니다.
model.fit(train[features], train["phase"])

# 시험할 때는 처음 보는 기록의 흔들림 숫자만 줍니다.
predicted = model.predict(test[features])

correct = (test["phase"].to_numpy() == predicted).sum()
print(f"맞힌 개수: {correct}/{len(test)} ({correct / len(test):.1%})")
print(pd.crosstab(test["phase"], predicted, rownames=["실제"], colnames=["예측"]))