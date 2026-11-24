"""
런드리허브 - 라벨 이벤트 기준 정제 (사이클 구간 자르기)

라벨 CSV(labeler.html이 내려받은 labels_*.csv)의 start~end를 한 사이클로 보고,
raw_to_csv.py가 만든 <기기>_<시각>_raw.csv에서 [시작-margin, 종료+margin] 구간을 잘라 저장합니다.
(먼저 `python raw_to_csv.py`로 raw.csv를 만들어 두세요.)

실행 (iot 폴더에서)
  python tools/clean_by_labels.py labels_20261102_1907.csv 2026-11-02
  python tools/clean_by_labels.py labels.csv 2026-11-02 --margin 2 --out data/2026-11-02/정제

시각은 라벨의 time 칸(늦게 누른 만큼 보정된 시각)을 씁니다. pressed_time은 events 파일에 참고로만 남깁니다.

만드는 파일 (--out 폴더)
  m<세탁기번호>_<센서>_<시작HHMMSS>_raw.csv     잘라낸 원본 (pc_time, esp_ms, x, y, z — 파일 크기 때문에 seq·i는 뺌)
  m<세탁기번호>_<센서>_<시작HHMMSS>_events.csv  그 사이클의 라벨 이벤트
  정제목록.csv                                   사이클별 길이·행 수·원본 부족 구간·포함/제외 사유
  labels.csv                                     사용한 라벨 사본
"""
import argparse
import csv
import glob
import os
import shutil
import sys
from datetime import datetime, timedelta

import pandas as pd

# (세탁기번호, 라벨 시작 HH:MM) → 메모
NOTES = {
    ("4", "16:24"): "옆 세탁기 5(센서 없음)가 16:38에 강력세탁 시작 — 16:38~종료 구간에 이웃 진동 간섭 가능",
    ("2", "17:30"): "시작 버튼을 늦게 누름(실제 시작은 17:25쯤). 라벨은 17:30:23 그대로 둠 — 세탁 구간이 실제보다 짧게 표시됨",
}


def parse_dt(s):
    return datetime.fromisoformat(s).replace(tzinfo=None)


def load_cycles(label_path):
    rows = list(csv.DictReader(open(label_path, encoding="utf-8-sig")))
    by = {}
    for r in rows:
        by.setdefault((r["machine_no"], r["sensor"]), []).append(r)
    cycles = []
    for (m, sensor), evs in by.items():
        evs.sort(key=lambda r: r["time"])
        cur = None
        for r in evs:
            if r["event"] == "start":
                if cur:
                    cycles.append(cur)
                cur = {"machine": m, "sensor": sensor, "events": [r]}
            elif cur:
                cur["events"].append(r)
                if r["event"] == "end":
                    cycles.append(cur)
                    cur = None
        if cur:
            cycles.append(cur)
    for c in cycles:
        c["start"] = parse_dt(c["events"][0]["time"])
        last = c["events"][-1]
        c["end"] = parse_dt(last["time"]) if last["event"] == "end" else None
    return sorted(cycles, key=lambda c: (c["sensor"], c["start"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("labels")
    ap.add_argument("day", help="날짜 폴더 이름 (data/<day>)")
    ap.add_argument("--data", default="data")
    ap.add_argument("--margin", type=float, default=2.0, help="앞뒤로 더 포함할 분 (기본 2)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    day_dir = os.path.join(a.data, a.day)
    out = a.out or os.path.join(day_dir, "정제")
    os.makedirs(out, exist_ok=True)
    margin = timedelta(minutes=a.margin)

    # 원본 raw.csv 범위
    raws = {}
    for p in sorted(glob.glob(os.path.join(day_dir, "*", "*_raw.csv"))):
        sensor = os.path.basename(p).split("_")[0]
        df = pd.read_csv(p, usecols=["pc_time", "esp_ms", "x", "y", "z"], parse_dates=["pc_time"])
        raws.setdefault(sensor, []).append((p, df))
    if not raws:
        sys.exit("raw.csv가 없어요. 먼저 raw_to_csv.py를 실행하세요.")

    cycles = load_cycles(a.labels)
    table, used = [], set()
    for c in cycles:
        m, sensor, s, e = c["machine"], c["sensor"], c["start"], c["end"]
        cid = f"m{m}_{sensor}_{s.strftime('%H%M%S')}"
        row = {"cycle": cid, "machine_no": m, "sensor": sensor, "label_start": s.isoformat(" "),
               "label_end": e.isoformat(" ") if e else "", "duration_min": f"{(e - s).total_seconds() / 60:.1f}" if e else "",
               "rows": 0, "window_start": "", "window_end": "", "head_missing_min": "", "tail_missing_min": "", "gap_min": "",
               "status": "", "note": NOTES.get((m, s.strftime("%H:%M")), "")}
        if not e:
            row.update(status="제외", note=(row["note"] + " 종료 라벨 없음").strip())
            table.append(row)
            continue
        w0, w1 = s - margin, e + margin
        parts = []
        for p, df in raws.get(sensor, []):
            if df["pc_time"].iloc[-1] < w0 or df["pc_time"].iloc[0] > w1:
                continue
            used.add(p)
            parts.append(df[(df["pc_time"] >= w0) & (df["pc_time"] <= w1)])
        cut = pd.concat(parts) if parts else None
        if cut is None or len(cut) == 0:
            row.update(status="제외", note=(row["note"] + " 이 구간의 센서 원본 없음").strip())
            table.append(row)
            continue
        t0, t1 = cut["pc_time"].iloc[0], cut["pc_time"].iloc[-1]
        head, tail = (t0 - w0).total_seconds() / 60, (w1 - t1).total_seconds() / 60
        # 구간 안의 끊김(샘플 간격 > 2초) — 기기가 사이클 사이에 기록을 멈춘 곳
        dt = cut["pc_time"].diff().dt.total_seconds()
        gaps = [(cut["pc_time"].iloc[k - 1], cut["pc_time"].iloc[k]) for k in dt[dt > 2].index.map(cut.index.get_loc)]
        gap_min = sum((b - a).total_seconds() for a, b in gaps) / 60
        cut["pc_time"] = cut["pc_time"].dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3]
        cut.to_csv(os.path.join(out, f"{cid}_raw.csv"), index=False)
        with open(os.path.join(out, f"{cid}_events.csv"), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["time", "event", "pressed_time", "offset_min"])
            for r in c["events"]:
                w.writerow([r["time"], r["event"], r["pressed_time"], r["offset_min"]])
        partial = head > 0.5 or tail > 0.5 or bool(gaps)
        row.update(rows=len(cut), window_start=t0.isoformat(" ", "milliseconds"), window_end=t1.isoformat(" ", "milliseconds"),
                   head_missing_min=f"{max(head, 0):.1f}", tail_missing_min=f"{max(tail, 0):.1f}", gap_min=f"{gap_min:.1f}",
                   status="부분(원본 부족)" if partial else "포함")
        if partial:
            msg = f" 요청 구간 {w0:%H:%M:%S}~{w1:%H:%M:%S}"
            if head > 0.5 or tail > 0.5:
                msg += f" 중 앞 {max(head,0):.1f}분·뒤 {max(tail,0):.1f}분 없음"
            if gaps:
                msg += "; 중간 끊김 " + ", ".join(f"{a:%H:%M:%S}~{b:%H:%M:%S}" for a, b in gaps) + f" (합 {gap_min:.1f}분)"
            row["note"] = (row["note"] + msg).strip()
        table.append(row)

    # 라벨이 없는 원본 사이클
    for sensor, lst in raws.items():
        for p, df in lst:
            if p not in used:
                table.append({"cycle": os.path.basename(p)[:-8], "machine_no": "", "sensor": sensor, "label_start": "", "label_end": "",
                              "duration_min": f"{len(df) / 194.0 / 60:.1f}", "rows": 0,
                              "window_start": str(df["pc_time"].iloc[0])[:23], "window_end": str(df["pc_time"].iloc[-1])[:23],
                              "head_missing_min": "", "tail_missing_min": "", "gap_min": "", "status": "제외", "note": "겹치는 라벨 없음"})
    with open(os.path.join(out, "정제목록.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0].keys()))
        w.writeheader()
        w.writerows(table)
    shutil.copy(a.labels, os.path.join(out, "labels.csv"))
    for r in table:
        print(f"{r['cycle']:<28}{r['status']:<12}{r['rows']:>8}  {r['note']}")


if __name__ == "__main__":
    main()
