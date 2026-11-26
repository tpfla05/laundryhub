"""
런드리허브 - 원본 바이너리 → 사이클별 raw.csv 변환 (server.py v7)

server.py v7이 센서마다 하루 파일 하나로 모은 원본(data/<날짜>/<기기>_raw.bin)에서
사이클 이벤트(<기기>_cycles.csv)의 START~END 구간을 잘라 logger.py와 같은 형식의 CSV로 만듭니다.
laundry_analyze.py에 그대로 넣을 수 있어요.

실행 (server.py를 실행한 폴더에서)
  python raw_to_csv.py                         data 아래 모든 날짜·기기
  python raw_to_csv.py 2026-11-18              그날만 (그날 받은 START 기준)
  python raw_to_csv.py 2026-11-18 washer-1     그날 그 기기만
  python raw_to_csv.py --data D:/수집/data      data 폴더 위치 지정
  python raw_to_csv.py --force                 이미 만든 CSV도 다시 만들기

사이클 구간
  START 묶음 120개 전(약 2분, 펌웨어 PRE_S와 같음) ~ END 묶음 120개 뒤(약 2분), 같은 boot_id 안에서
  END가 없으면(도중 재부팅·아직 진행 중) 그 부팅의 다음 START 직전 또는 마지막 묶음까지 만들고 '종료 없음'으로 표시
  자정을 넘긴 사이클도 앞뒤 날짜의 raw.bin에서 묶음을 찾아 이어 붙임

만드는 파일 (data/<START 날짜>/cycles/)
  <기기>_<START 시각 HHMMSS>_raw.csv     pc_time, boot_id, seq, i, esp_ms, x, y, z  (x,y,z 원본 정수, 1 = 0.0039g)
  <기기>_<START 시각 HHMMSS>_events.csv  pc_time, type, text  (그 구간의 시작·탈수·종료 이벤트, type=auto)
  data/<날짜>/변환목록.csv               사이클별 상태·묶음 수·길이·빠진 묶음·버퍼넘침·이벤트 요약

시각
  pc_time = ESP 시각(esp_ms) + 기준 차이
  기준 차이 = 같은 boot_id의 전송들 중 (서버가 받은 시각 - 보낸 순간 ESP 시각)이 가장 작은 값 (지연이 가장 적은 전송)
  → 수 초 정도 늦게 찍힐 수 있음. 길이·간격은 esp_ms 기준이라 정확함

예전 형식 (server.py v6·v6.1의 사이클 폴더 <시작시각>_<기기>/ 와 날짜 폴더의 <기기>_<시각>_raw.bin)도
그대로 변환함 (그 폴더 안에 _raw.csv·_events.csv, 변환목록.csv에 함께 기록)
"""
import argparse
import csv
import glob
import os
import re
import struct
import sys
import zlib
from datetime import date, datetime, timedelta

REC_HEAD = struct.Struct("<HBBIIIHHI")
REC_SIZE = REC_HEAD.size + 200 * 6          # 1224 (펌웨어 묶음)
BOOT_PREFIX = struct.Struct("<I")
STORED_SIZE = BOOT_PREFIX.size + REC_SIZE   # 1228 (v7: boot_id + 묶음)
REC_MAGIC = 0x484C
FLAG_OVERFLOW = 8
PRE_REC = 120                               # START 앞 묶음 수 (펌웨어 PRE_S)
POST_REC = 120                              # END 뒤 묶음 수
EV_TEXT = {
    ("START", "1"): "자동 시작(진동 크기)", ("START", "2"): "자동 시작(60Hz)", ("START", "9"): "수동 시작",
    ("SPIN", "0"): "자동 탈수 판정", ("SPIN", "1"): "종료①(탈수 후 2분 조용, 기록만)",
    ("END", "1"): "자동 종료①(탈수 후 5분)", ("END", "2"): "자동 종료②(30분 조용)",
    ("END", "3"): "자동 종료③(2시간)", ("END", "9"): "수동 종료",
}
LIST_FIELDS = ["file", "status", "boot_id", "seq_first", "seq_last", "blocks", "minutes", "missing",
               "overflow_blocks", "crc_bad", "events"]


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def ev_text(t, c):
    return EV_TEXT.get((t, str(c)), f"{t} {c}")


def check_rec(rec):
    """묶음 하나 → (seq, t0, flags, ovf, xyz바이트) 또는 None(CRC·형식 틀림)"""
    magic, ver, flags, seq, t0, t1, n, ovf, crc = REC_HEAD.unpack_from(rec, 0)
    if magic != REC_MAGIC or n != 200 or zlib.crc32(rec[:20] + b"\0\0\0\0" + rec[24:]) != crc:
        return None
    return seq, t0, flags, ovf, rec[REC_HEAD.size:]


def med_step_of(recs):
    seqs = sorted(recs)
    gaps = [(recs[s + 1][0] - recs[s][0]) / 200.0 for s in seqs if s + 1 in recs and 900 < recs[s + 1][0] - recs[s][0] < 1200]
    return sorted(gaps)[len(gaps) // 2] if gaps else 1000.0 / 194.0


def stats(recs):
    """(첫 seq, 끝 seq, 묶음 수, 분, 빠진 묶음, 버퍼넘침 묶음)"""
    seqs = sorted(recs)
    first, last = seqs[0], seqs[-1]
    minutes = ((recs[last][0] - recs[first][0]) + 200 * med_step_of(recs)) / 60000
    return first, last, len(seqs), minutes, (last - first + 1) - len(seqs), sum(1 for s in seqs if recs[s][1] & FLAG_OVERFLOW)


def write_cycle(raw_out, ev_out, boot, recs, off, evs):
    """recs: {seq: (t0, flags, ovf, xyz)} / evs: [(type, code, seq, esp_ms)]"""
    seqs = sorted(recs)
    med_step = med_step_of(recs)
    with open(raw_out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["pc_time", "boot_id", "seq", "i", "esp_ms", "x", "y", "z"])
        for s in seqs:
            t0, flags, ov, data = recs[s]
            xyz = struct.unpack("<600h", data)
            # 샘플 간격: 다음 묶음 시작과의 차이 ÷ 200 (묶음 끝 시각(t1)은 읽은 시각이라 늦게 찍혀 쓰지 않음)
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
            w.writerow([(off + timedelta(milliseconds=ms)).isoformat(timespec="milliseconds"), "auto", ev_text(t, c)])
    return stats(recs)


# ---------------------------------------------------------------- v7 (하루 파일)
class DeviceDays:
    """한 기기의 여러 날 파일을 필요할 때만 읽어 둠 (raw.bin은 위치만 기억)"""

    def __init__(self, data_dir, device):
        self.data_dir, self.device = data_dir, device
        self.index = {}       # (boot, seq) → (path, 위치)
        self.bad = {}         # path → CRC 틀린 묶음 수
        self.loaded = set()
        self.offsets = {}     # boot_hex → 기준 차이
        self.events = set()   # (boot_hex, type, code, seq, esp_ms)

    def path(self, day, kind, ext="csv"):
        return os.path.join(self.data_dir, day, f"{self.device}_{kind}.{ext}")

    def load(self, day):
        if day in self.loaded:
            return
        self.loaded.add(day)
        p = self.path(day, "raw", "bin")
        if os.path.exists(p):
            bad = 0
            with open(p, "rb") as f:
                pos = 0
                while True:
                    head = f.read(BOOT_PREFIX.size + REC_HEAD.size)
                    if len(head) < BOOT_PREFIX.size + REC_HEAD.size:
                        break
                    boot = BOOT_PREFIX.unpack_from(head, 0)[0]
                    magic, _, _, seq = REC_HEAD.unpack_from(head, BOOT_PREFIX.size)[:4]
                    if magic == REC_MAGIC:
                        self.index.setdefault((boot, seq), (p, pos))
                    else:
                        bad += 1
                    pos += STORED_SIZE
                    f.seek(pos)
            self.bad[p] = bad
        for r in read_csv(self.path(day, "timesync")):
            off = datetime.fromisoformat(r["received_at"]) - timedelta(milliseconds=int(r["now_ms"]))
            b = r["boot_id"]
            if b not in self.offsets or off < self.offsets[b]:
                self.offsets[b] = off
        for kind in ("cycles", "eventlog"):
            for e in read_csv(self.path(day, kind)):
                self.events.add((e["boot_id"], e["type"], e["code"], int(e["seq"]), int(e["esp_ms"])))

    def get(self, boot, seqs):
        """(boot, seq) 묶음들을 읽어 {seq: (t0, flags, ovf, xyz)} + CRC 틀린 수"""
        out, bad, files = {}, 0, {}
        for s in seqs:
            loc = self.index.get((boot, s))
            if not loc:
                continue
            f = files.get(loc[0]) or files.setdefault(loc[0], open(loc[0], "rb"))
            f.seek(loc[1] + BOOT_PREFIX.size)
            r = check_rec(f.read(REC_SIZE))
            if r is None:
                bad += 1
                continue
            out[r[0]] = r[1:]
        for f in files.values():
            f.close()
        return out, bad

    def last_seq(self, boot):
        s = [q for (b, q) in self.index if b == boot]
        return max(s) if s else None

    def mtime(self, days):
        ps = [self.path(d, "raw", "bin") for d in days] + [self.path(d, "cycles") for d in days]
        return max((os.path.getmtime(p) for p in ps if os.path.exists(p)), default=0)


def day_shift(day, n):
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


def convert_v7(data_dir, day, device, force, done_keys):
    """그날 cycles.csv에 START가 있는 사이클 변환 → {날짜: [변환목록 줄]}"""
    dd = DeviceDays(data_dir, device)
    days = [day_shift(day, -1), day, day_shift(day, 1)]
    for d in days:
        dd.load(d)
    starts = sorted({(e["boot_id"], int(e["seq"]), int(e["esp_ms"]), e["code"])
                     for e in read_csv(dd.path(day, "cycles")) if e["type"] == "START"}, key=lambda x: (x[0], x[2]))
    rows = {}
    for boot_hex, start_seq, start_ms, start_code in starts:
        key = (device, boot_hex, start_seq)
        if key in done_keys:
            continue
        done_keys.add(key)
        boot = int(boot_hex, 16)
        if boot_hex not in dd.offsets:
            print(f"  [건너뜀] {device} START #{start_seq}: boot_id {boot_hex}의 timesync 없음 (시각 계산 불가)")
            continue
        off = dd.offsets[boot_hex]
        bevs = sorted((e for e in dd.events if e[0] == boot_hex), key=lambda e: (e[4], e[3]))
        end = next((e for e in bevs if e[1] == "END" and e[4] >= start_ms), None)
        nxt = next((e for e in bevs if e[1] == "START" and e[4] > start_ms), None)
        if end and nxt and nxt[4] < end[4]:
            end = None                                    # END 전에 다음 START가 옴 → 이 사이클은 종료 없음
        first = max(1, start_seq - PRE_REC)
        if end:
            last, status = end[3] + POST_REC, "완료"
        else:                                             # 다음 START의 앞 2분 직전 또는 그 부팅의 마지막 묶음까지
            last = (nxt[3] - PRE_REC - 1) if nxt else (dd.last_seq(boot) or start_seq)
            last, status = max(last, start_seq), "종료 없음"
        recs, bad = dd.get(boot, range(first, last + 1))
        if not recs:
            print(f"  [건너뜀] {device} START #{start_seq}: 구간 #{first}~#{last}의 묶음이 raw.bin에 없음")
            continue
        start_pc = off + timedelta(milliseconds=start_ms)
        out_day = start_pc.strftime("%Y-%m-%d")
        out_dir = os.path.join(data_dir, out_day, "cycles")
        os.makedirs(out_dir, exist_ok=True)
        name = f"{device}_{start_pc:%H%M%S}"
        # 같은 초에 시작한 다른 부팅의 사이클과 겹치면 _2, _3 (같은 사이클을 다시 만들 때는 그대로)
        base, k = name, 2
        while True:
            mark = os.path.join(out_dir, name + "_raw.csv")
            if not os.path.exists(mark):
                break
            with open(mark, encoding="utf-8") as f:
                f.readline()
                line = f.readline().split(",")
            if len(line) > 1 and line[1] == boot_hex:
                break
            name, k = f"{base}_{k}", k + 1
        raw_out = os.path.join(out_dir, name + "_raw.csv")
        ev_out = os.path.join(out_dir, name + "_events.csv")
        evs = [(e[1], e[2], e[3], e[4]) for e in bevs if first <= e[3] <= last and e[1] in ("START", "SPIN", "END")]
        ev_sum = " / ".join(ev_text(t, c) for t, c, _, _ in evs)
        fresh = os.path.exists(raw_out) and os.path.getmtime(raw_out) >= dd.mtime(days)
        if fresh and not force:
            print(f"  [최신] {name} (다시 만들려면 --force)")
            f1, l1, n, minutes, missing, ovf = stats(recs)
        else:
            f1, l1, n, minutes, missing, ovf = write_cycle(raw_out, ev_out, boot_hex, recs, off, evs)
        rows.setdefault(out_day, []).append(
            {"file": f"cycles/{name}_raw.csv", "status": status, "boot_id": boot_hex, "seq_first": f1, "seq_last": l1,
             "blocks": n, "minutes": f"{minutes:.1f}", "missing": missing, "overflow_blocks": ovf, "crc_bad": bad,
             "events": ev_sum})
        if fresh and not force:
            continue
        print(f"  {name}  {status}  #{f1}~#{l1}  {n}묶음 {minutes:.1f}분"
              f"{f'  빠진 묶음 {missing}' if missing else ''}{f'  버퍼넘침 {ovf}' if ovf else ''}"
              f"{f'  CRC 틀림 {bad}' if bad else ''}  이벤트 {len(evs)}개")
    return rows


# ---------------------------------------------------------------- 예전 형식 (v6, v6.1)
def convert_legacy(bin_path, force):
    stem = bin_path[:-len("_raw.bin")]
    name = os.path.basename(stem)
    raw_out, ev_out = stem + "_raw.csv", stem + "_events.csv"
    recs, bad = {}, 0
    with open(bin_path, "rb") as f:
        while True:
            rec = f.read(REC_SIZE)
            if len(rec) < REC_SIZE:
                break
            r = check_rec(rec)
            if r is None:
                bad += 1
            else:
                recs[r[0]] = r[1:]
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
    parent = os.path.basename(os.path.dirname(os.path.abspath(raw_out)))
    shown = os.path.basename(raw_out) if re.fullmatch(r"\d{4}-\d\d-\d\d", parent) else f"{parent}/{os.path.basename(raw_out)}"
    row = {"file": shown, "status": "예전 형식", "boot_id": boot, "crc_bad": bad,
           "events": " / ".join(ev_text(t, c) for t, c, _, _ in evs)}
    if os.path.exists(raw_out) and os.path.getmtime(raw_out) >= os.path.getmtime(bin_path) and not force:
        f1, l1, n, minutes, missing, ovf = stats(recs)
        row.update(seq_first=f1, seq_last=l1, blocks=n, minutes=f"{minutes:.1f}", missing=missing, overflow_blocks=ovf)
        print(f"  [최신] {name} (다시 만들려면 --force)")
        return row
    f1, l1, n, minutes, missing, ovf = write_cycle(raw_out, ev_out, boot, recs, off, evs)
    row.update(seq_first=f1, seq_last=l1, blocks=n, minutes=f"{minutes:.1f}", missing=missing, overflow_blocks=ovf)
    print(f"  {name}  (예전 형식)  #{f1}~#{l1}  {n}묶음 {minutes:.1f}분"
          f"{f'  빠진 묶음 {missing}' if missing else ''}{f'  버퍼넘침 {ovf}' if ovf else ''}"
          f"{f'  CRC 틀림 {bad}' if bad else ''}  이벤트 {len(evs)}개")
    return row


def save_list(day_dir, rows):
    """기존 목록에서 이번에 변환한 파일 줄만 바꿔 넣음 (한 기기만 변환해도 다른 기기 줄은 유지)"""
    path = os.path.join(day_dir, "변환목록.csv")
    old = []
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            old = list(csv.DictReader(f))
    done = {r["file"] for r in rows}
    merged = sorted([r for r in old if r.get("file") not in done] + rows, key=lambda r: r["file"])
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=LIST_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(merged)


def main():
    ap = argparse.ArgumentParser(description="원본 바이너리 → 사이클별 raw.csv")
    ap.add_argument("day", nargs="?", help="날짜 폴더 YYYY-MM-DD (없으면 전부)")
    ap.add_argument("device", nargs="?", help="기기 이름 (없으면 전부)")
    ap.add_argument("--data", default="data", help="server.py의 DATA_DIR (기본 data)")
    ap.add_argument("--force", action="store_true", help="이미 있는 CSV도 다시 만들기")
    a = ap.parse_args()
    days = [os.path.join(a.data, a.day)] if a.day else sorted(
        d for d in glob.glob(os.path.join(a.data, "????-??-??")) if os.path.isdir(d))
    if not days or not os.path.isdir(days[0]):
        sys.exit(f"날짜 폴더가 없어요: {days[0] if days else a.data}")
    done_keys = set()
    for d in days:
        day = os.path.basename(d)
        by_day = {}
        # v7: <기기>_cycles.csv (START가 있는 날 기준)
        devs = sorted(os.path.basename(p)[:-len("_cycles.csv")] for p in glob.glob(os.path.join(d, "*_cycles.csv")))
        if a.device:
            devs = [x for x in devs if x == a.device]
        # 예전 형식: 사이클 폴더 안, 또는 날짜 폴더에 바로 있는 <기기>_<HHMMSS>_raw.bin
        pattern = f"{a.device}_*_raw.bin" if a.device else "*_raw.bin"
        legacy = sorted(p for p in glob.glob(os.path.join(d, "*", pattern)) + glob.glob(os.path.join(d, pattern))
                        if re.search(r"_\d{6}(_\d+)?_raw\.bin$", p) and os.path.basename(os.path.dirname(p)) != "cycles")
        if not devs and not legacy:
            continue
        print(f"[{day}]")
        for dev in devs:
            for out_day, rows in convert_v7(a.data, day, dev, a.force, done_keys).items():
                by_day.setdefault(out_day, []).extend(rows)
        rows = [r for r in (convert_legacy(b, a.force) for b in legacy) if r]
        if rows:
            by_day.setdefault(day, []).extend(rows)
        for out_day, rows in by_day.items():
            save_list(os.path.join(a.data, out_day), rows)


if __name__ == "__main__":
    main()
