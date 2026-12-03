"""저장된 하루 원본을 실시간처럼 배속 재생해서 현황 페이지로 보여주는 시연용 스크립트

하는 일
  1) 원본(raw.bin)에서 펌웨어와 같은 특징값을 계산 (fw_features.py — 펌웨어 featmath.cpp와 같은 계산)
     원본이 없는 기기(feature_only 펌웨어로 잰 날)는 수집 서버가 저장한 특징값 CSV를 그대로 다시 보냄
  2) 이 PC에 판정 서버(server.py와 같은 코드)를 따로 띄움 (기본 포트 8001, 저장은 demo_data/ — 실제 수집 data/와 섞이지 않음)
  3) 센서가 30초마다 보내는 것처럼 /feat, /raw를 배속으로 보냄 → 브라우저에서 현황 페이지가 실시간으로 바뀜
  4) 끝나면 라벨과 대조한 표를 출력. 서버는 Ctrl+C 누를 때까지 켜 둠 (페이지를 계속 볼 수 있게)

사용 (iot 폴더에서)
  python demo_replay.py --raw-dir "D:\\iot 백업\\data" --day 2026-11-24 --speed 30
  python demo_replay.py --raw-dir data --day 2026-12-03 --devices washer-2     (원본 없는 날: 특징값 CSV로 재생)
  옵션: --devices washer-2,washer-3,washer-4  --port 8001  --labels <라벨 CSV>  --no-browser
        --from 13:40 --to 16:15   (재생 구간. 기본: 원본 전체)

필요: 같은 폴더의 server.py, server_config.py, realtime.py, judge.py, fw_features.py
      ../ai 폴더 (compare_models.py 등 + models/rf_ens.joblib)
"""
import argparse
import json
import os
import struct
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

os.environ["LH_SIM_CLOCK"] = "1"              # server.py가 X-Sim-Time 헤더를 받은 시각으로 쓰게 (import 전에)
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pandas as pd

import fw_features as F
import server
import realtime

HEAD = struct.Struct("<HBBIIIHHI")
M2S = {1: "washer-4", 2: "washer-3", 3: "washer-2", 4: "washer-1"}
NAMES = {"start": "시작", "rinse": "헹굼", "spin": "탈수", "high": "고속탈수", "end": "종료"}


def build_sessions(raw_dir, day, device, t_from, t_to):
    """기기 하나 → [(시각, 기기, boot, now_ms, 원본 묶음들, 특징 JSON)] (30묶음 = 약 30초마다 하나)"""
    folder = Path(raw_dir) / day
    sync = pd.read_csv(folder / f"{device}_timesync.csv")
    sync["off"] = pd.to_datetime(sync["received_at"], format="mixed") - pd.to_timedelta(sync["now_ms"], unit="ms")
    offs = sync.groupby("boot_id")["off"].median()
    data = (folder / f"{device}_raw.bin").read_bytes()
    boots = {}
    for o in range(0, len(data) - 1227, 1228):
        boot = struct.unpack_from("<I", data, o)[0]
        rec = data[o + 4:o + 1228]
        h = HEAD.unpack_from(rec)
        if h[0] == 0x484C and h[6] == 200:
            boots.setdefault(f"{boot:08X}", {})[h[3]] = rec
    sessions = []
    for boot, recs in boots.items():
        if boot not in offs:
            continue
        off = offs[boot].to_pydatetime()
        stream = F.FeatureStream()
        seqs = sorted(recs)
        for i in range(0, len(seqs), 30):
            chunk = seqs[i:i + 30]
            sec, ten, mn = [], [], []
            for s in chunk:
                h = HEAD.unpack_from(recs[s])
                xyz = F.np.frombuffer(recs[s], dtype="<i2", count=600, offset=HEAD.size).reshape(200, 3)
                for r in stream.push(s, h[4], xyz):
                    if r[0] == "sec":
                        sec.append([r[1], r[2], r[3], r[4]])
                    elif r[0] == "ten":
                        ten.append([r[1], r[2], r[4], r[5], r[6]])
                    else:
                        mn.append([r[1], r[2], r[4], *r[5]])
            now_ms = HEAD.unpack_from(recs[chunk[-1]])[4] + 1200
            when = off + timedelta(milliseconds=now_ms)
            if (t_from and when < t_from) or (t_to and when > t_to):
                continue
            feat = {"device": device, "fw": "fs-1.0(재생)", "boot_id": boot, "now_ms": now_ms,
                    "drop": [0] * 6, "ms_max": [0, 0], "sec": sec, "ten": ten, "min": mn}
            sessions.append((when, device, boot, now_ms, [recs[s] for s in chunk], feat))
    return sessions


def build_sessions_feat(raw_dir, day, device, t_from, t_to):
    """원본이 없을 때 (feature_only 펌웨어): 수집 서버가 저장한 특징값 CSV(feat_sec/ten/min)로 같은 전송을 다시 만듦.
    CSV에는 펌웨어 t0가 없어서 est_pc_time으로 t0를 다시 만듦 → 서버가 계산하는 시각은 저장된 시각과 같음."""
    folder = Path(raw_dir) / day
    kinds = {"sec": 1, "ten": 10, "min": 60}          # 그 값이 계산되는 데 걸리는 시간(초) = 펌웨어가 보낼 수 있게 되는 시점
    rows = []                                         # (보낼 수 있는 시각, boot, 종류, 시각, 값들)
    for kind, lag in kinds.items():
        path = folder / f"{device}_feat_{kind}.csv"
        if not path.is_file():
            continue
        df = pd.read_csv(path, dtype={"boot_id": str})
        df["est_pc_time"] = pd.to_datetime(df["est_pc_time"], format="mixed")
        vals = {"sec": ["rms", "peak"], "ten": ["fs", "spin", "rinse"], "min": ["fs", *F.MINUTE_COLUMNS]}[kind]
        for t, boot, seq, v in zip(df["est_pc_time"], df["boot_id"], df["seq"], df[vals].to_numpy(float)):
            t = t.to_pydatetime()
            rows.append((t + timedelta(seconds=lag), boot, kind, t, int(seq), [float(x) for x in v]))
    sessions = []
    for boot in sorted({r[1] for r in rows}):
        mine = sorted((r for r in rows if r[1] == boot), key=lambda r: r[0])
        base = min(r[3] for r in mine)                # 이 부팅의 t0 기준 (t0 = 60초 + 기준부터 지난 ms)
        ms = lambda t: 60000 + int(round((t - base).total_seconds() * 1000))
        i = 0
        while i < len(mine):
            limit = mine[i][0] + timedelta(seconds=30)  # 펌웨어처럼 약 30초마다 한 번 전송
            batch = []
            while i < len(mine) and mine[i][0] < limit:
                batch.append(mine[i])
                i += 1
            when = max(r[0] for r in batch) + timedelta(milliseconds=200)
            if (t_from and when < t_from) or (t_to and when > t_to):
                continue
            now_ms = ms(when)
            feat = {"device": device, "fw": "fs-1.3-feat(재생)", "boot_id": boot, "now_ms": now_ms,
                    "drop": [0] * 6, "ms_max": [0, 0], "sec": [], "ten": [], "min": []}
            for _, _, kind, t, seq, v in batch:
                feat[kind].append([seq, ms(t), *v])
            sessions.append((when, device, boot, now_ms, [], feat))
    return sessions


def post(url, path, device, when, body, ctype):
    req = urllib.request.Request(url + path, data=body, method="POST", headers={
        "Content-Type": ctype, "X-Device": device, "X-Sim-Time": when.isoformat()})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raw-dir", required=True)
    p.add_argument("--day", default="2026-11-24")
    p.add_argument("--speed", type=float, default=30)
    p.add_argument("--devices", default="washer-2,washer-3,washer-4")
    p.add_argument("--port", type=int, default=8001)
    p.add_argument("--labels", default=None)
    p.add_argument("--from", dest="t_from", default=None, help="HH:MM")
    p.add_argument("--to", dest="t_to", default=None, help="HH:MM")
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()
    day = datetime.strptime(a.day, "%Y-%m-%d")
    t_from = datetime.combine(day, datetime.strptime(a.t_from, "%H:%M").time()) if a.t_from else None
    t_to = datetime.combine(day, datetime.strptime(a.t_to, "%H:%M").time()) if a.t_to else None
    devices = [d.strip() for d in a.devices.split(",") if d.strip()]

    print("재생 준비 중 (원본이 있으면 펌웨어와 같은 계산, 없으면 저장된 특징값 CSV)...", flush=True)
    sessions = []
    for d in devices:
        t = time.time()
        folder = Path(a.raw_dir) / a.day
        if (folder / f"{d}_raw.bin").is_file():
            s, how = build_sessions(a.raw_dir, a.day, d, t_from, t_to), "원본에서 계산"
        elif (folder / f"{d}_feat_sec.csv").is_file():
            s, how = build_sessions_feat(a.raw_dir, a.day, d, t_from, t_to), "저장된 특징값 CSV"
        else:
            print(f"  {d}: 원본도 특징값 CSV도 없음 - 건너뜀", flush=True)
            continue
        print(f"  {d}: 전송 {len(s)}번 ({how}, {time.time() - t:.0f}초)", flush=True)
        sessions += s
    if not sessions:
        sys.exit("재생할 데이터가 없어요 (--raw-dir, --day, --from/--to 확인)")
    sessions.sort(key=lambda x: x[0])

    # 시연용 판정 서버 (실제 수집 서버와 같은 코드, 저장 폴더·포트만 다름)
    out_dir = HERE / "demo_data"
    server.DATA_DIR = str(out_dir / a.day.replace("-", ""))
    server.TOKEN = ""
    sim = {"now": sessions[0][0]}
    rt = realtime.Realtime(server.DATA_DIR, server.AI_DIR, server.MODEL_PATH, source="fw",
                           start_mode=server.START_MODE, shock_ratio=server.SHOCK_RATIO, check=True)
    rt.clock = lambda: sim["now"]
    rt.banner = f"재생 {a.day} · {a.speed:g}배속"
    server.rt = rt
    httpd = ThreadingHTTPServer(("127.0.0.1", a.port), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{a.port}"
    print(f"\n현황 페이지: {url}/   (저장: {server.DATA_DIR})", flush=True)
    if not a.no_browser:
        webbrowser.open(url + "/")
        time.sleep(2)

    t0_sim, t0_real = sessions[0][0], time.time()
    total = (sessions[-1][0] - t0_sim).total_seconds() / a.speed
    print(f"재생 {sessions[0][0]:%H:%M} ~ {sessions[-1][0]:%H:%M}, {a.speed:g}배속 → 약 {total / 60:.1f}분\n", flush=True)
    for when, device, boot, now_ms, recs, feat in sessions:
        wait = (when - t0_sim).total_seconds() / a.speed - (time.time() - t0_real)
        if wait > 0:
            time.sleep(wait)
        sim["now"] = when
        post(url, "/feat", device, when, json.dumps(feat).encode(), "application/json")
        body = struct.pack("<4sIIHH", b"LHR1", int(boot, 16), now_ms, len(recs), 0) + b"".join(recs)
        if recs:                                   # 특징값 CSV 재생은 원본 없이 특징값만
            post(url, "/raw", device, when, body, "application/octet-stream")

    # 라벨 대조
    for j in rt.judges.values():
        j.flush()
    mmdd = a.day[5:7] + a.day[8:10]
    lab_path = Path(a.labels) if a.labels else HERE.parent / "ai" / "data" / mmdd / f"labels_{mmdd}.csv"
    print("\n=== 재생 끝 — 판정 결과 ===")
    events = list(rt.events)
    if lab_path.is_file():
        lab = pd.read_csv(lab_path)
        lab["time"] = pd.to_datetime(lab["time"], format="mixed").dt.tz_localize(None)
        lab["device"] = lab["machine_no"].map(M2S)
        for d in devices:
            L = lab[lab.device == d].sort_values("time")
            starts = L[L.event == "start"].time.tolist()
            ends = L[L.event == "end"].time.tolist()
            cycles = {}
            for e in events:
                if e["device"] == d:
                    cycles.setdefault(e["cycle"], {})[e["event"]] = datetime.fromisoformat(e["time"])
            used = set()
            for st in starts:
                en = min([e for e in ends if e > st], default=None)
                match = [(k, c) for k, c in cycles.items() if "start" in c and abs((c["start"] - st).total_seconds()) < 600]
                if not match:
                    print(f"  {d}  라벨 시작 {st:%H:%M}  → 시작 감지 못함")
                    continue
                k, c = match[0]
                used.add(k)
                end_txt = f"{(c['end'] - en).total_seconds() / 60:+.1f}분" if "end" in c and en is not None else "-"
                print(f"  {d}  라벨 시작 {st:%H:%M}  → 시작 {(c['start'] - st).total_seconds() / 60:+.1f}분, 종료 {end_txt}"
                      f"   ({' → '.join(f'{NAMES[s]} {t:%H:%M}' for s, t in c.items())})")
            for k, c in cycles.items():
                if k not in used and "start" in c:
                    print(f"  {d}  라벨 없는 시작 {c['start']:%H:%M} ~ {c['end']:%H:%M}" if "end" in c else
                          f"  {d}  라벨 없는 시작 {c['start']:%H:%M} (재생 끝까지 안 끝남)")
    else:
        print(f"  (라벨 파일 없음: {lab_path})")
    print(f"\n현황 페이지는 계속 열려 있어요: {url}/   종료: Ctrl+C")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()
