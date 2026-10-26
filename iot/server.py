"""
런드리허브 수집 서버 (v6.1 - 원본 수신 /raw + 날짜/사이클 폴더 저장)

저장 위치 (server.py를 실행한 폴더 기준)
  data/<수집 날짜 YYYY-MM-DD>/
    <시작 시각 HHMMSS>_<기기>/               사이클마다 폴더 하나 (v6.1부터. 같은 초에 또 시작하면 _2, _3)
      <기기>_<시작 시각>_raw.bin             사이클 원본 (CRC 맞는 묶음만, 같은 seq는 한 번만)
      <기기>_<시작 시각>_eventlog.csv        펌웨어 이벤트 (received_at, boot_id, type, code, seq, esp_ms)
      <기기>_<시작 시각>_timesync.csv        ESP 시각 → PC 시각 계산용 (received_at, boot_id, now_ms, nrec)
      <기기>_<시작 시각>_raw.csv / _events.csv  raw_to_csv.py가 만드는 분석용 파일 (같은 폴더)
    <기기>_heartbeat.csv                     그날 받은 생존 신호
    <기기>_rms_1s.csv                        그날 1초 rms (생존 신호에 실려 옴, 대기 구간 포함)
    <기기>_eventlog.csv                      사이클에 속하지 않는 이벤트 (부팅 등)
    <기기>_summary.csv                       예전 펌웨어(lh-4.0) 요약값 (/data)
  data/_cycles.json                          서버를 다시 켜도 사이클을 이어 붙이기 위한 상태 (지우지 말 것)

  사이클 = 시작 판정 2분 전 ~ 종료 판정. 한 사이클의 파일은 모두 '시작한 날짜' 폴더에 모임 (자정을 넘겨도)
  사이클 나누기: 종료 이벤트 seq를 넘는 묶음, boot_id가 바뀜, 묶음이 SPLIT_GAP개 넘게 빠짐 → 새 사이클
  날짜 기준: 사이클 파일 = 첫 묶음의 추정 PC 시각 / 생존 신호·요약값 = 받은 시각 / 1초 rms = 각 값의 추정 시각

[원본] POST /raw   (X-Token, X-Device 헤더 필요, 펌웨어 lh-5.0)
  본문(바이너리) = 머리 16바이트 + 이벤트 nev개(각 12) + 원본 묶음 nrec개(각 1224)
    머리   : "LHR1", boot_id(u32), now_ms(u32), nrec(u16), nev(u16)    ※ 모두 리틀엔디언
    이벤트 : type(u8) code(u8) 0(u16) seq(u32) ms(u32)
             type 1=START(code 1 rms, 2 60Hz, 9 수동) 2=SPIN 3=END(code 1~3 종료①~③, 9 수동) 4=BOOT
    묶음   : magic 0x484C, ver, flags, seq, t0_ms, t1_ms, n=200, ovf, crc32 + x,y,z int16 x200
  분석할 때는 raw_to_csv.py로 사이클별 raw.csv(logger.py와 같은 형식)로 바꿔서 사용

[진동 요약값] POST /data   (X-Token 헤더 필요, 예전 펌웨어 lh-4.0용)
  {"device": "washer-1", "fw": "lh-4.0",
   "items": [{"seq":1, "uptime_ms":1000, "rms":0.0123, "peak":0.0456,
              "f_dom":25.0, "hi_ratio":0.12, "samples":200, "fifo_full":0}, ...]}
  → data/<날짜>/<기기>_summary.csv 에 한 줄씩 저장
    fw가 없는 예전 펌웨어(lh-3.1)도 받음 (fw 칸은 빈 값)

  rms, peak  : 1초 동안 진동 크기 [g]
  f_dom      : 가장 센 주파수 [Hz]
  hi_ratio   : 30Hz 이상 성분 비율 (0~1)
  uptime_ms  : ESP32 측정 시각 (부팅 후 ms)
  fifo_full  : 센서 버퍼 가득 참 횟수 (0이 아니면 일부 유실 가능)

[생존 신호] POST /heartbeat   (X-Token 헤더 필요, 펌웨어 3단계부터 보냄)
  {"device":"washer-1","fw":"lh-4.0","boot_id":"1A2B3C4D","uptime_ms":3600000,
   "state":"idle","pending":0,"dropped":0,"rssi":-61,"free_heap":152000,
   "sensor_ok":true,"reset_reason":"poweron"}
  → data/<날짜>/<기기>_heartbeat.csv 에 저장
  pending: 못 보낸 요약값 수 / dropped: 30분치를 넘어 버린 수
  reset_reason: poweron, sw, panic, task_wdt, brownout ...

측정 공백 검사 (묶음마다 출력)
  간격이상 : seq가 1 늘었는데 uptime_ms가 GAP_WARN_MS보다 벌어짐
             → ESP32가 전송하는 동안 측정이 끊겼다는 뜻 (정상이면 항상 0)
  빠진 seq : seq가 건너뜀 → ESP32가 30분 넘게 못 보내서 버린 값
  재부팅   : seq가 작아짐

실행 (GPU 서버, tmux 창 2개)
  창 0: python server.py
  창 1: ./ngrok http 8000 --url=<ngrok 고정 도메인>   (server_config.py의 PUBLIC_URL과 같은 값)
  ※ 같은 GPU 서버에서 팀원 ngrok용으로 하나 더 띄울 때는
    다른 폴더에 복사하고 그 폴더의 server_config.py에서 PORT·PUBLIC_URL을 바꿔서 실행 (data 폴더가 섞이지 않게)

확인: curl http://localhost:8000/latest  (기기별 마지막 요약값·생존 신호·원본 수신 상태)

주의
- received_at은 '서버가 받은 시각'이라 한 묶음 안의 줄은 모두 같은 값.
  실제 측정 순서·간격은 uptime_ms로 판단.
- ESP32가 재부팅하면 seq와 uptime_ms가 처음부터 다시 시작함.

v5 변경점
- fw 열 추가, 저장 파일 vibration_log_v3.csv
- POST /heartbeat + heartbeat_log.csv
- 측정 공백 검사 출력
- /latest 응답이 {"data": {...}, "heartbeat": {...}} 형태로 바뀜

v6 변경점
- POST /raw (원본 바이너리) 추가
- 생존 신호에 lh-5.0이 보내는 칸 추가 (base_mg, cycles, wr_seq, ovf_blocks, fs, erase_ms_max, compute_ms_max)
  예전 펌웨어는 이 칸이 빈 값으로 저장됨
- /latest 응답에 "raw" 추가
- 생존 신호의 rms_hex(1초 rms 기록)를 <기기>_rms_1s.csv에 저장 → 원본을 안 보낸 대기 구간 확인용
- 모든 저장 파일을 data/<날짜>/ 폴더로 (위 '저장 위치')
"""
import csv
import json
import os
import re
import struct
import sys
import threading
import zlib
from collections import deque
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 비밀값·기기별 값은 server_config.py에 둠 (깃에 올리지 않음. server_config.example.py를 복사해서 채우기)
try:
    import server_config as _cfg
except ImportError:
    sys.exit("server_config.py가 없어요. server_config.example.py를 server_config.py로 복사해서 TOKEN·PUBLIC_URL을 채워 주세요")
PORT = getattr(_cfg, "PORT", 8000)
PUBLIC_URL = getattr(_cfg, "PUBLIC_URL", "")   # 출력용 (ngrok 고정 도메인)
TOKEN = getattr(_cfg, "TOKEN", "")             # ESP32에서 X-Token 헤더로 같은 값을 보내야 함. ""면 검사 안 함
MAX_BODY = 4 * 1024 * 1024 # 본문 최대 크기 (원본 120묶음이 약 147KB)
MAX_ITEMS = 2000           # 한 묶음 최대 줄 수
DEDUP_KEEP = 5000          # 기기별로 기억해 둘 (seq, uptime_ms) 수 - 재전송 중복 확인용
NOISE_FLOOR_G = 0.012      # 가만히 둔 센서의 rms(약 0.008~0.009g)보다 조금 높게. 실측 후 조정
GAP_WARN_MS = 1100         # 연속한 seq의 uptime_ms 차이가 이보다 크면 '간격이상' (정상은 약 1000)
VERBOSE = False            # True면 저장하는 줄마다 화면에 출력
DATA_DIR = "data"          # 저장 폴더 (server.py를 실행한 폴더 기준)
SPLIT_GAP = 30             # 묶음이 이보다 많이 빠지면 다른 사이클로 봄
STATE_PATH = os.path.join(DATA_DIR, "_cycles.json")
FIELDS = ["received_at", "device", "fw", "seq", "uptime_ms", "rms", "peak",
          "f_dom", "hi_ratio", "samples", "fifo_full"]
HB_FIELDS = ["received_at", "device", "fw", "boot_id", "uptime_ms", "state",
             "pending", "dropped", "rssi", "free_heap", "sensor_ok", "reset_reason",
             "base_mg", "cycles", "wr_seq", "ovf_blocks", "fs", "erase_ms_max", "compute_ms_max"]
HB_EXTRA = HB_FIELDS[12:]

# 원본 형식 (펌웨어 lh-5.0과 같아야 함)
RAW_MAGIC = b"LHR1"
RAW_HEAD = struct.Struct("<4sIIHH")          # 16바이트
RAW_EVENT = struct.Struct("<BBHII")          # 12바이트
REC_HEAD = struct.Struct("<HBBIIIHHI")       # 24바이트
REC_SIZE = REC_HEAD.size + 200 * 6           # 1224바이트
REC_MAGIC = 0x484C
EV_NAMES = {1: "START", 2: "SPIN", 3: "END", 4: "BOOT"}

latest = {}      # 기기별 마지막으로 저장한 요약값
latest_hb = {}   # 기기별 마지막 생존 신호
latest_raw = {}  # 기기별 원본 수신 상태
recent = {}      # 기기별 최근 (seq, uptime_ms) - 재전송으로 같은 값이 또 오면 무시
last_item = {}   # 기기별 마지막으로 저장한 (seq, uptime_ms) - 공백 검사용
cycles = None    # 기기 → 최근 사이클 목록 [{boot, stem, folder, first, last, end_seq}] (_cycles.json과 같음)
cycle_seen = {}  # (folder, stem) → 이미 저장한 seq 집합 (재전송 중복 방지)
EVENT_FIELDS = ["received_at", "boot_id", "type", "code", "seq", "esp_ms"]
SYNC_FIELDS = ["received_at", "boot_id", "now_ms", "nrec"]
lock = threading.Lock()  # 여러 요청이 동시에 상태/CSV를 건드리지 않게


def safe_name(device):
    # 기기 이름을 파일 이름에 쓸 수 있는 글자만 남김 (영문·숫자·-·_)
    return re.sub(r"[^A-Za-z0-9_-]", "_", device)


def day_dir(day):
    """day: 'YYYY-MM-DD' → data/<day>/ (없으면 만듦)"""
    d = os.path.join(DATA_DIR, day)
    os.makedirs(d, exist_ok=True)
    return d


def day_file(when_iso, device, kind):
    """그날 폴더의 기기별 파일. when_iso의 앞 10글자가 날짜"""
    return os.path.join(day_dir(when_iso[:10]), f"{safe_name(device)}_{kind}.csv")


def save_csv(path, fields, rows):
    new_file = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        if new_file:
            writer.writeheader()
        writer.writerows(rows)


def parse_item(device, fw, received_at, it):
    if not isinstance(it, dict):
        raise TypeError("item is not an object")
    return {
        "received_at": received_at,
        "device": device,
        "fw": fw,
        "seq": int(it["seq"]),
        "uptime_ms": int(it.get("uptime_ms", 0)),
        "rms": float(it["rms"]),
        "peak": float(it["peak"]),
        "f_dom": float(it.get("f_dom", 0)),
        "hi_ratio": float(it.get("hi_ratio", 0)),
        "samples": int(it["samples"]),
        "fifo_full": int(it.get("fifo_full", 0)),
    }


def parse_heartbeat(data, received_at):
    if not isinstance(data, dict):
        raise TypeError("body is not an object")
    ok = data.get("sensor_ok", False)
    extra = {k: data.get(k, "") for k in HB_EXTRA}   # lh-5.0만 보내는 칸 (없으면 빈 값)
    return {
        **extra,
        "received_at": received_at,
        "device": str(data["device"]),
        "fw": str(data.get("fw", "")),
        "boot_id": str(data.get("boot_id", "")),
        "uptime_ms": int(data.get("uptime_ms", 0)),
        "state": str(data.get("state", "")),
        "pending": int(data.get("pending", 0)),
        "dropped": int(data.get("dropped", 0)),
        "rssi": int(data.get("rssi", 0)),
        "free_heap": int(data.get("free_heap", 0)),
        "sensor_ok": 1 if ok in (True, 1, "1", "true") else 0,
        "reset_reason": str(data.get("reset_reason", "")),
    }


RMS_FIELDS = ["est_pc_time", "boot_id", "seq", "rms_g"]


def parse_rms_history(data, hb, received_at):
    """생존 신호의 1초 rms 기록 → 행 목록 (lh-5.0부터. 없으면 빈 목록)
    est_pc_time: 신호를 받은 시각을 마지막 묶음(wr_seq) 시각으로 보고, 묶음 간격(200/fs초)으로 거꾸로 계산한 추정 시각"""
    hx = data.get("rms_hex")
    start = int(data.get("rms_from", 0) or 0)
    if not hx or not start:
        return []
    if len(hx) % 4:
        raise ValueError("rms_hex length")
    unit = float(data.get("rms_unit_g", 0.00001))
    last = int(data.get("wr_seq", 0) or 0)
    fs = float(data.get("fs", 0) or 0) or 194.17
    per = 200.0 / fs
    rx = datetime.fromisoformat(received_at)
    rows = []
    for i in range(len(hx) // 4):
        seq = start + i
        v = int(hx[4 * i:4 * i + 4], 16) * unit
        est = rx - timedelta(seconds=(last - seq) * per) if last else rx
        rows.append({"est_pc_time": est.isoformat(timespec="milliseconds"), "boot_id": hb["boot_id"],
                     "seq": seq, "rms_g": round(v, 5)})
    return rows


def parse_raw(body):
    """원본 본문 → (boot_id, now_ms, 이벤트 목록, 묶음 목록[(seq, bytes)], CRC 틀린 수). 형식이 틀리면 ValueError"""
    if len(body) < RAW_HEAD.size:
        raise ValueError("body too short")
    magic, boot, now_ms, nrec, nev = RAW_HEAD.unpack_from(body, 0)
    if magic != RAW_MAGIC:
        raise ValueError("bad magic")
    need = RAW_HEAD.size + nev * RAW_EVENT.size + nrec * REC_SIZE
    if len(body) != need:
        raise ValueError(f"length {len(body)} != {need} (nrec={nrec}, nev={nev})")
    off = RAW_HEAD.size
    events = []
    for _ in range(nev):
        typ, code, _, seq, ms = RAW_EVENT.unpack_from(body, off)
        events.append((typ, code, seq, ms))
        off += RAW_EVENT.size
    recs, bad = [], 0
    for _ in range(nrec):
        rec = body[off:off + REC_SIZE]
        off += REC_SIZE
        magic2, ver, flags, seq, t0, t1, n, ovf, crc = REC_HEAD.unpack_from(rec, 0)
        check = zlib.crc32(rec[:20] + b"\0\0\0\0" + rec[24:])
        if magic2 != REC_MAGIC or n != 200 or check != crc:
            bad += 1
            continue
        recs.append((seq, rec, flags, ovf))
    return boot, now_ms, events, recs, bad


# ---- 사이클 관리 (모두 lock 안에서 호출)
def load_state():
    global cycles
    if cycles is None:
        cycles = {}
        if os.path.exists(STATE_PATH):
            with open(STATE_PATH, encoding="utf-8") as f:
                cycles = json.load(f)


def save_state():
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cycles, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)


def cycle_dir(c):
    """사이클 폴더: data/<날짜>/<시작시각>_<기기>/  (v6 초기에 만든 사이클은 sub가 없어 날짜 폴더에 그대로)"""
    return os.path.join(DATA_DIR, c["folder"], c["sub"]) if c.get("sub") else os.path.join(DATA_DIR, c["folder"])


def cycle_label(c):
    return f'{c["folder"]}/{c["sub"]}' if c.get("sub") else f'{c["folder"]}/{c["stem"]}'


def cycle_path(c, kind, ext="csv"):
    return os.path.join(cycle_dir(c), f'{c["stem"]}_{kind}.{ext}')


def seen_of(c):
    """사이클에 이미 저장한 seq (서버를 다시 켰으면 .bin에서 읽음)"""
    key = (c["folder"], c.get("sub", ""), c["stem"])
    if key not in cycle_seen:
        seen = set()
        p = cycle_path(c, "raw", "bin")
        if os.path.exists(p):
            with open(p, "rb") as f:
                while True:
                    rec = f.read(REC_SIZE)
                    if len(rec) < REC_SIZE:
                        break
                    seen.add(REC_HEAD.unpack_from(rec, 0)[3])
        cycle_seen[key] = seen
    return cycle_seen[key]


def cycle_accepts(c, boot_hex, seq):
    if c["boot"] != boot_hex or seq < c["first"]:
        return False
    if c["end_seq"] is not None:
        return seq <= c["end_seq"]
    return seq <= c["last"] + SPLIT_GAP + 1


def find_cycle(device, boot_hex, seq):
    for c in reversed(cycles.get(device, [])):
        if cycle_accepts(c, boot_hex, seq):
            return c
    return None


def new_cycle(device, boot_hex, seq, start_pc):
    folder = start_pc.strftime("%Y-%m-%d")
    day_dir(folder)
    base = f"{safe_name(device)}_{start_pc:%H%M%S}"
    sub_base = f"{start_pc:%H%M%S}_{safe_name(device)}"
    sub, k = sub_base, 2
    while os.path.exists(os.path.join(DATA_DIR, folder, sub)):
        sub, k = f"{sub_base}_{k}", k + 1       # 같은 초에 시작한 사이클이 또 있으면 _2, _3 ...
    os.makedirs(os.path.join(DATA_DIR, folder, sub), exist_ok=True)
    stem = base
    c = {"boot": boot_hex, "stem": stem, "folder": folder, "sub": sub, "first": seq, "last": seq - 1, "end_seq": None}
    lst = cycles.setdefault(device, [])
    lst.append(c)
    del lst[:-5]                                 # 최근 5개만 기억 (늦게 온 재전송 대비)
    cycle_seen[(folder, sub, stem)] = set()
    return c


def apply_end_events(device, boot_hex, events):
    """종료 이벤트가 가리키는 사이클에 끝 seq를 기록. 적용된 이벤트 수"""
    # 종료 이벤트는 마지막 묶음보다 먼저 도착할 수 있음 → 아직 안 끝난 같은 boot의 가장 최근 사이클에 적용
    n = 0
    for typ, code, seq, _ in events:
        if typ != 3:
            continue
        for c in reversed(cycles.get(device, [])):
            if c["boot"] == boot_hex and c["first"] <= seq and c["end_seq"] is None:
                c["end_seq"] = seq
                n += 1
                break
    return n


def check_gaps(device, rows):
    """lock 안에서 호출. (간격이상 수, 최대 간격 ms, 빠진 seq 수, 재부팅 감지 수)"""
    gaps = max_gap = missing = resets = 0
    prev = last_item.get(device)
    for r in rows:
        if prev:
            ps, pu = prev
            if r["seq"] == ps + 1:
                d = r["uptime_ms"] - pu
                if d > GAP_WARN_MS:
                    gaps += 1
                    max_gap = max(max_gap, d)
            elif r["seq"] > ps + 1:
                missing += r["seq"] - ps - 1
            else:
                resets += 1
        prev = (r["seq"], r["uptime_ms"])
    last_item[device] = prev
    return gaps, max_gap, missing, resets


def row_detail(row):
    lost = f'  유실의심x{row["fifo_full"]}' if row["fifo_full"] else ""
    if row["rms"] < NOISE_FLOOR_G:
        detail = "f=   -    고주파=  -   (잡음 수준)"
    else:
        bar = "#" * min(int(row["rms"] * 800), 40)  # 0.05g면 40칸
        detail = f'f={row["f_dom"]:5.1f}Hz  고주파={row["hi_ratio"]*100:3.0f}%  {bar}'
    return f'{row["device"]}  #{row["seq"]:<5} rms={row["rms"]:.4f}g  {detail}{lost}'


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _reply(self, code, body=b"", content_type=None):
        self.send_response(code)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _read_body(self):
        # 터널을 거치며 Content-Length 대신 chunked로 올 수도 있어서 둘 다 처리
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            chunks, total = [], 0
            while True:
                size = int(self.rfile.readline().split(b";")[0].strip(), 16)
                if size == 0:
                    while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                        pass  # trailer 건너뛰기
                    break
                total += size
                if total > MAX_BODY:
                    raise ValueError("body too large")
                chunks.append(self.rfile.read(size))
                self.rfile.readline()  # 청크 끝의 \r\n
            return b"".join(chunks)

        length = int(self.headers.get("Content-Length", 0))
        if length > MAX_BODY:
            raise ValueError("body too large")
        return self.rfile.read(length)

    def _client_ip(self):
        # 터널을 거치면 client_address는 127.0.0.1이라 터널이 붙여준 헤더를 씀
        fwd = self.headers.get("X-Forwarded-For")
        if fwd:
            return fwd.split(",")[0].strip()
        return self.headers.get("CF-Connecting-IP", self.client_address[0])

    def do_POST(self):
        path = self.path.split("?")[0]
        if path not in ("/data", "/heartbeat", "/raw"):
            self.send_error(404)
            return
        if TOKEN and self.headers.get("X-Token") != TOKEN:
            print(f"[거부] 토큰 불일치 요청 {path} ({self._client_ip()})", flush=True)
            self.send_error(403)
            return
        if path == "/data":
            self._handle_data()
        elif path == "/raw":
            self._handle_raw()
        else:
            self._handle_heartbeat()

    def _handle_raw(self):
        device = self.headers.get("X-Device", "")
        fw = self.headers.get("X-Fw", "")
        try:
            if not device:
                raise ValueError("X-Device header missing")
            body = self._read_body()
            received_at = datetime.now().isoformat(timespec="milliseconds")
            boot, now_ms, events, recs, bad = parse_raw(body)
        except (ValueError, struct.error) as e:
            print(f"[거부] 잘못된 원본: {e} ({device or '?'}, {self._client_ip()})", flush=True)
            self.send_error(400, f"bad raw: {e}")
            return

        boot_hex = f"{boot:08X}"
        rx = datetime.fromisoformat(received_at)
        off = rx - timedelta(milliseconds=now_ms)        # ESP 시각 → PC 시각 (이 전송 기준, 수 초 오차)
        new, touched, gap = [], [], 0
        with lock:
            load_state()
            apply_end_events(device, boot_hex, events)   # 종료 seq를 먼저 반영해야 다음 사이클 묶음이 섞이지 않음
            for seq, rec, flags, ovf in sorted(recs, key=lambda r: r[0]):
                c = find_cycle(device, boot_hex, seq)
                if c is None:
                    t0 = REC_HEAD.unpack_from(rec, 0)[4]
                    c = new_cycle(device, boot_hex, seq, off + timedelta(milliseconds=t0))
                seen = seen_of(c)
                if seq in seen:
                    continue
                if c["last"] >= c["first"] and seq > c["last"] + 1:
                    gap += seq - c["last"] - 1
                with open(cycle_path(c, "raw", "bin"), "ab") as f:
                    f.write(rec)
                seen.add(seq)
                c["last"] = max(c["last"], seq)
                new.append((seq, rec, flags, ovf, c))
                if c not in touched:
                    touched.append(c)
            apply_end_events(device, boot_hex, events)   # 이번 전송에서 처음 생긴 사이클의 종료
            # 시각 기록: 이번에 묶음을 받은 사이클마다 (없으면 그날 기기 파일)
            sync = {"received_at": received_at, "boot_id": boot_hex, "now_ms": now_ms, "nrec": len(recs)}
            targets = touched or [c for c in [find_cycle(device, boot_hex, e[2]) for e in events] if c][:1]
            for c in targets:
                save_csv(cycle_path(c, "timesync"), SYNC_FIELDS, [sync])
            if not targets:
                save_csv(day_file(received_at, device, "timesync"), SYNC_FIELDS, [sync])
            for typ, code, seq, ms in events:
                row = {"received_at": received_at, "boot_id": boot_hex, "type": EV_NAMES.get(typ, str(typ)),
                       "code": code, "seq": seq, "esp_ms": ms}
                c = find_cycle(device, boot_hex, seq) if typ in (1, 2, 3) else None
                if c:
                    save_csv(cycle_path(c, "eventlog"), EVENT_FIELDS, [row])
                else:
                    save_csv(day_file(received_at, device, "eventlog"), EVENT_FIELDS, [row])
            save_state()
            last_c = touched[-1] if touched else None
            latest_raw[device] = {"received_at": received_at, "fw": fw, "boot_id": boot_hex,
                                  "cycle": cycle_label(last_c) if last_c else None,
                                  "cycle_seq": f'#{last_c["first"]}~#{last_c["last"]}' if last_c else None}

        t = received_at[11:19]
        dup = len(recs) - len(new)
        ovf = sum(1 for r in new if r[3])
        msg = f"{t}  {device}({fw or 'fw?'})  원본 "
        msg += (f"#{new[0][0]}~#{new[-1][0]} {len(new)}묶음 저장 → "
                + ", ".join(cycle_label(c) for c in touched) if new else f"{len(recs)}묶음")
        if dup:
            msg += f"  중복 {dup}개 무시"
        if gap:
            msg += f"  빠진 묶음 {gap}"
        if bad:
            msg += f"  CRC 틀림 {bad}개 버림"
        if ovf:
            msg += f"  버퍼넘침 {ovf}"
        for typ, code, seq, _ in events:
            msg += f"  [{EV_NAMES.get(typ, typ)}{'' if typ in (2, 4) else f' {code}'} #{seq}]"
        print(msg, flush=True)
        self._reply(200, b"OK", "text/plain")

    def _handle_data(self):
        try:
            data = json.loads(self._read_body())
            device = str(data["device"])
            fw = str(data.get("fw", ""))
            items = data["items"]
            if not isinstance(items, list) or not items:
                raise ValueError("items must be a non-empty list")
            if len(items) > MAX_ITEMS:
                raise ValueError(f"too many items ({len(items)} > {MAX_ITEMS})")
            received_at = datetime.now().isoformat(timespec="milliseconds")
            rows = [parse_item(device, fw, received_at, it) for it in items]
        except (ValueError, KeyError, TypeError) as e:
            print(f"[거부] 잘못된 데이터: {e} ({self._client_ip()})", flush=True)
            self.send_error(400, f"bad data: {e}")
            return

        # ESP32가 응답을 못 받으면 같은 묶음을 다시 보냄 -> 이미 받은 줄은 저장하지 않음
        with lock:
            seen = recent.setdefault(device, deque(maxlen=DEDUP_KEEP))
            new_rows = []
            for r in rows:
                key = (r["seq"], r["uptime_ms"])
                if key in seen:
                    continue
                seen.append(key)
                new_rows.append(r)
            gaps = max_gap = missing = resets = 0
            if new_rows:
                save_csv(day_file(received_at, device, "summary"), FIELDS, new_rows)
                latest[device] = new_rows[-1]
                gaps, max_gap, missing, resets = check_gaps(device, new_rows)

        dup = len(rows) - len(new_rows)
        t = received_at[11:19]
        if new_rows:
            if VERBOSE:
                for r in new_rows:
                    print(f"{t}  {row_detail(r)}")
            rms = [r["rms"] for r in new_rows]
            active = sum(v >= NOISE_FLOOR_G for v in rms)
            lost = sum(r["fifo_full"] for r in new_rows)
            msg = (f'{t}  {device}({fw or "fw?"})  #{new_rows[0]["seq"]}~#{new_rows[-1]["seq"]}  '
                   f'{len(new_rows)}개 저장  rms 평균={sum(rms)/len(rms):.4f}g '
                   f'최대={max(rms):.4f}g  진동 {active}초  간격이상 {gaps}')
            if gaps:
                msg += f"(최대 {max_gap}ms)"
            if missing:
                msg += f"  빠진seq {missing}"
            if resets:
                msg += "  재부팅감지"
            if dup:
                msg += f"  중복 {dup}개 무시"
            if lost:
                msg += f"  유실의심 {lost}"
            print(msg, flush=True)
        else:
            print(f"{t}  {device}  {len(rows)}개 모두 이미 받은 값 (재전송)", flush=True)

        self._reply(200)

    def _handle_heartbeat(self):
        try:
            data = json.loads(self._read_body())
            received_at = datetime.now().isoformat(timespec="milliseconds")
            hb = parse_heartbeat(data, received_at)
            rms_rows = parse_rms_history(data, hb, received_at)
        except (ValueError, KeyError, TypeError) as e:
            print(f"[거부] 잘못된 생존 신호: {e} ({self._client_ip()})", flush=True)
            self.send_error(400, f"bad data: {e}")
            return

        with lock:
            save_csv(day_file(received_at, hb["device"], "heartbeat"), HB_FIELDS, [hb])
            latest_hb[hb["device"]] = hb
            by_day = {}
            for r in rms_rows:                       # 자정을 걸치면 각 값의 날짜 폴더로 나눔
                by_day.setdefault(r["est_pc_time"][:10], []).append(r)
            for day, rows in by_day.items():
                save_csv(day_file(day, hb["device"], "rms_1s"), RMS_FIELDS, rows)

        t = received_at[11:19]
        rms_txt = ""
        if rms_rows:
            vals = [r["rms_g"] for r in rms_rows]
            rms_txt = f'  rms기록 {len(vals)}초(최대 {max(vals):.4f}g)'
        print(f'{t}  [생존] {hb["device"]}({hb["fw"] or "fw?"})  상태={hb["state"]}  '
              f'대기={hb["pending"]}  버림={hb["dropped"]}  RSSI={hb["rssi"]}  '
              f'heap={hb["free_heap"]}  센서={"정상" if hb["sensor_ok"] else "오류"}  '
              f'재부팅원인={hb["reset_reason"]}  가동={hb["uptime_ms"]/3600000:.1f}h{rms_txt}',
              flush=True)
        self._reply(200)

    def do_GET(self):
        if self.path.split("?")[0] != "/latest":
            self.send_error(404)
            return
        with lock:
            body = json.dumps({"data": latest, "heartbeat": latest_hb, "raw": latest_raw},
                              ensure_ascii=False, indent=2).encode("utf-8")
        self._reply(200, body, "application/json; charset=utf-8")

    def log_message(self, *args):
        pass  # 기본 접속 로그는 숨김


if __name__ == "__main__":
    print(f"ESP32 SERVER_BASE: {PUBLIC_URL}  (원본 /raw, 생존 신호 /heartbeat, 예전 요약값 /data)")
    print(f"서버 시작: 포트 {PORT}  (종료: Ctrl+C)")
    print(f"토큰 검사: {'사용 (X-Token 헤더 필요)' if TOKEN else '사용 안 함'}")
    print(f"저장 위치: {os.path.abspath(os.path.join(DATA_DIR, '<날짜>'))}  (분석용 변환: python raw_to_csv.py)\n", flush=True)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버 종료")
