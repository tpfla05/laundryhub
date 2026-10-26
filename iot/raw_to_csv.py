"""
런드리허브 - 원본 바이너리 → raw.csv 변환 (server.py v6이 data/<날짜>/ 에 저장한 사이클)

server.py가 저장한 사이클 원본(<기기>_<시각>_raw.bin)을 logger.py와 같은 형식의 CSV로 바꿔
같은 날짜 폴더, 같은 이름 앞부분으로 저장합니다. laundry_analyze.py에 그대로 넣을 수 있어요.

실행 (server.py를 실행한 폴더에서)
  python raw_to_csv.py                         data 아래 모든 날짜·기기
  python raw_to_csv.py 2026-10-26              그날만
  python raw_to_csv.py 2026-10-26 washer-1     그날 그 기기만
  python raw_to_csv.py --data D:/수집/data      data 폴더 위치 지정
  python raw_to_csv.py --force                 이미 만든 CSV도 다시 만들기

만드는 파일 (사이클의 .bin과 같은 폴더 = data/<날짜>/<시작시각>_<기기>/)
  <기기>_<시각>_raw.csv      pc_time, boot_id, seq, i, esp_ms, x, y, z  (x,y,z 원본 정수, 1 = 0.0039g)
  <기기>_<시각>_events.csv   pc_time, type, text  (펌웨어가 판정한 시작·탈수·종료, type=auto)
  변환목록.csv (날짜 폴더마다, file 칸에 사이클 폴더 포함) 사이클별 묶음 수·길이·빠진 묶음·버퍼넘침·이벤트 요약

시각
  pc_time = ESP 시각(esp_ms) + 기준 차이
  기준 차이 = 그 사이클의 전송들 중 (서버가 받은 시각 - 보낸 순간 ESP 시각)이 가장 작은 값 (지연이 가장 적은 전송)
  → 수 초 정도 늦게 찍힐 수 있음. 길이·간격은 esp_ms 기준이라 정확함
"""
import argparse
import csv
import glob
import os
import struct
import sys
import zlib
from datetime import datetime, timedelta

REC_HEAD = struct.Struct("<HBBIIIHHI")
REC_SIZE = REC_HEAD.size + 200 * 6
REC_MAGIC = 0x484C
FLAG_OVERFLOW = 8
EV_TEXT = {
    ("START", "1"): "자동 시작(진동 크기)", ("START", "2"): "자동 시작(60Hz)", ("START", "9"): "수동 시작",
    ("SPIN", "0"): "자동 탈수 판정",
    ("END", "1"): "자동 종료①(탈수 후 5분)", ("END", "2"): "자동 종료②(30분 조용)",
    ("END", "3"): "자동 종료③(2시간)", ("END", "9"): "수동 종료",
}


def read_bin(path):
    recs, bad = {}, 0
    with open(path, "rb") as f:
        while True:
            rec = f.read(REC_SIZE)
            if len(rec) < REC_SIZE:
                break
            magic, ver, flags, seq, t0, t1, n, ovf, crc = REC_HEAD.unpack_from(rec, 0)
            if magic != REC_MAGIC or zlib.crc32(rec[:20] + b"\0\0\0\0" + rec[24:]) != crc:
                bad += 1
                continue
            recs[seq] = (t0, t1, flags, ovf, rec[REC_HEAD.size:])
    return recs, bad


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def convert_cycle(bin_path, force):
    """사이클 하나 변환 → 변환목록 한 줄 (변환할 게 없으면 None)"""
    stem = bin_path[:-len("_raw.bin")]
    name = os.path.basename(stem)
    raw_out, ev_out = stem + "_raw.csv", stem + "_events.csv"
    recs, bad = read_bin(bin_path)
    if not recs:
        print(f"  [건너뜀] {name}: 읽을 수 있는 묶음 없음")
        return None
    sync = read_csv(stem + "_timesync.csv")
    if not sync:
        print(f"  [건너뜀] {name}: {name}_timesync.csv 없음 (시각 계산 불가)")
        return None
    boot = sync[0]["boot_id"]
    off = min(datetime.fromisoformat(r["received_at"]) - timedelta(milliseconds=int(r["now_ms"])) for r in sync)
    evs = sorted({(e["type"], e["code"], int(e["seq"]), int(e["esp_ms"])) for e in read_csv(stem + "_eventlog.csv")},
                 key=lambda e: (e[3], e[2]))
    seqs = sorted(recs)
    first, last = seqs[0], seqs[-1]
    missing = (last - first + 1) - len(seqs)
    ovf = sum(1 for s in seqs if recs[s][2] & FLAG_OVERFLOW)
    # 샘플 간격: 다음 묶음 시작과의 차이 ÷ 200 (묶음 끝 시각(t1)은 읽은 시각이라 늦게 찍혀 쓰지 않음)
    gaps = [(recs[s + 1][0] - recs[s][0]) / 200.0 for s in seqs if s + 1 in recs and 900 < recs[s + 1][0] - recs[s][0] < 1200]
    med_step = sorted(gaps)[len(gaps) // 2] if gaps else 1000.0 / 194.0
    minutes = ((recs[last][0] - recs[first][0]) + 200 * med_step) / 60000
    parent = os.path.basename(os.path.dirname(os.path.abspath(raw_out)))
    shown = os.path.basename(raw_out) if len(parent) == 10 and parent[4] == "-" else f"{parent}/{os.path.basename(raw_out)}"
    row = {"file": shown, "boot_id": boot, "seq_first": first, "seq_last": last,
           "blocks": len(seqs), "minutes": f"{minutes:.1f}", "missing": missing, "overflow_blocks": ovf,
           "crc_bad": bad, "events": " / ".join(EV_TEXT.get((t, c), f"{t} {c}") for t, c, _, _ in evs)}

    if os.path.exists(raw_out) and os.path.getmtime(raw_out) >= os.path.getmtime(bin_path) and not force:
        print(f"  [최신] {name} (다시 만들려면 --force)")
        return row
    with open(raw_out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["pc_time", "boot_id", "seq", "i", "esp_ms", "x", "y", "z"])
        for s in seqs:
            t0, t1, flags, ov, data = recs[s]
            xyz = struct.unpack("<600h", data)
            step = (recs[s + 1][0] - t0) / 200.0 if (s + 1 in recs and 900 < recs[s + 1][0] - t0 < 1200) else med_step
            for i in range(200):
                ms = t0 + round(i * step)
                pc = off + timedelta(milliseconds=ms)
                w.writerow([pc.isoformat(timespec="milliseconds"), boot, s, i, ms,
                            xyz[3 * i], xyz[3 * i + 1], xyz[3 * i + 2]])
    with open(ev_out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["pc_time", "type", "text"])
        for t, c, seq, ms in evs:
            w.writerow([(off + timedelta(milliseconds=ms)).isoformat(timespec="milliseconds"), "auto",
                        EV_TEXT.get((t, c), f"{t} {c}")])
    print(f"  {name}  #{first}~#{last}  {len(seqs)}묶음 {minutes:.1f}분"
          f"{f'  빠진 묶음 {missing}' if missing else ''}{f'  버퍼넘침 {ovf}' if ovf else ''}"
          f"{f'  CRC 틀림 {bad}' if bad else ''}  이벤트 {len(evs)}개")
    return row


def main():
    ap = argparse.ArgumentParser(description="원본 바이너리 → raw.csv")
    ap.add_argument("day", nargs="?", help="날짜 폴더 YYYY-MM-DD (없으면 전부)")
    ap.add_argument("device", nargs="?", help="기기 이름 (없으면 전부)")
    ap.add_argument("--data", default="data", help="server.py의 DATA_DIR (기본 data)")
    ap.add_argument("--force", action="store_true", help="이미 있는 CSV도 다시 만들기")
    a = ap.parse_args()
    days = [os.path.join(a.data, a.day)] if a.day else sorted(
        d for d in glob.glob(os.path.join(a.data, "????-??-??")) if os.path.isdir(d))
    if not days or not os.path.isdir(days[0]):
        sys.exit(f"날짜 폴더가 없어요: {days[0] if days else a.data}")
    for d in days:
        pattern = f"{a.device}_*_raw.bin" if a.device else "*_raw.bin"
        # 사이클 폴더(<시작시각>_<기기>/) 안과, 폴더 없이 날짜 폴더에 바로 있는 예전 파일 모두
        bins = sorted(glob.glob(os.path.join(d, "*", pattern)) + glob.glob(os.path.join(d, pattern)))
        if not bins:
            continue
        print(f"[{os.path.basename(d)}]")
        rows = [r for r in (convert_cycle(b, a.force) for b in bins) if r]
        if rows:
            # 기존 목록에서 이번에 변환한 파일 줄만 바꿔 넣음 (한 기기만 변환해도 다른 기기 줄은 유지)
            path = os.path.join(d, "변환목록.csv")
            old = []
            if os.path.exists(path):
                with open(path, encoding="utf-8-sig") as f:
                    old = list(csv.DictReader(f))
            done = {r["file"] for r in rows}
            merged = sorted([r for r in old if r.get("file") not in done] + rows, key=lambda r: r["file"])
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), extrasaction="ignore")
                w.writeheader()
                w.writerows(merged)


if __name__ == "__main__":
    main()
