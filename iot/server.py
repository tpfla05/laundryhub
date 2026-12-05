"""
런드리허브 수집·판정 서버 (v9 - 특징값 수신 + 실시간 단계 판정 + 현황 페이지)

v9에서 더한 것 (자세한 내용은 realtime.py 맨 위 설명)
  POST /feat   펌웨어(feature_sensor fs-1.0) 특징값 JSON → 저장 + 실시간 판정 (judge.py, 모델은 ai/models/rf_ens.joblib)
  POST /raw    원본은 예전처럼 저장하고, 같은 특징값을 서버에서 다시 계산해 펌웨어 값과 비교 (featcheck.csv)
  GET  /       현황 페이지 (센서별 현재 단계, 사이클 기록, 펌웨어 계산 검증) — 5초마다 새로고침
  GET  /status 현황 JSON
  판정 사건은 설정(BACKEND_URL)이 있으면 백엔드 POST /api/iot/observations로도 보냄
  필요한 파일: 같은 폴더의 realtime.py, judge.py, fw_features.py + ai 폴더(compare_models.py 등, models/rf_ens.joblib)

저장 위치 (server.py를 실행한 폴더 기준, 날짜 = 서버가 받은 시각)
  data/<YYYY-MM-DD>/
    <기기>_raw.bin           그날 받은 원본 전부 (CRC 맞는 묶음만, 같은 boot_id+seq는 한 번만)
                             한 묶음 = boot_id(u32 LE) 4바이트 + 펌웨어 묶음 1224바이트 = 1228바이트
                             ※ 재전송 때문에 파일 안 순서가 seq 순서가 아닐 수 있음 → 분석할 때 (boot_id, seq)로 정렬
    <기기>_cycles.csv        사이클 이벤트 START/SPIN/END 한 줄씩 (received_at, boot_id, type, code, seq, esp_ms, est_pc_time)
    <기기>_eventlog.csv      그 밖의 이벤트 (BOOT 등), 칸은 cycles.csv와 같음
    <기기>_timesync.csv      ESP 시각 → PC 시각 계산용 (received_at, boot_id, now_ms, nrec)
    <기기>_heartbeat.csv     그날 받은 생존 신호
    <기기>_rms_1s.csv        1초 rms (생존 신호에 실려 옴, 날짜는 각 값의 추정 시각)
    <기기>_summary.csv       예전 펌웨어(lh-4.0) 요약값 (/data)

  사이클 구간은 cycles.csv의 START seq ~ END seq로 raw.bin에서 잘라 씀 (같은 boot_id 안에서)
  est_pc_time = 받은 시각 - now_ms + esp_ms (이 전송 기준 추정, 수 초 오차)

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

v7 변경점
- 사이클별 폴더·_cycles.json 없앰. 원본은 data/<날짜>/<기기>_raw.bin 하나로 (날짜 = 받은 시각)
  (예전엔 재부팅·END 이후 묶음·31묶음 넘는 공백·늦게 온 재전송마다 사이클 폴더가 새로 생겼음)
- 묶음 앞에 boot_id 4바이트를 붙여 저장 (재부팅으로 seq가 다시 시작해도 구분)
- 사이클 이벤트는 <기기>_cycles.csv에 한 줄씩. 같은 이벤트가 재전송되면 한 번만 기록
- 중복 확인은 오늘·어제 파일 기준 (자정 직후 재전송 대비)

v8 변경점 (2026-11-21)
- 생존 신호의 전송 실패 기록(펌웨어 rc-1.1·rc-1.2)을 heartbeat.csv에 저장 (HB_TX_FIELDS)
  예전 펌웨어는 빈 값. 그날 파일의 열 이름 줄이 예전 것이면 새 열로 한 번 바꿔 씀 (예전 줄은 새 칸이 빈 값)
- [생존] 출력 줄에 전송 기록 한 줄 추가 (rc-1.1 이상만)
- 본문이 잘려 온 원본은 '본문 잘림'으로 표시. 보낸 쪽이 이미 끊은 연결에 400을 쓰다 나던 오류 출력(traceback)은 숨김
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
from pathlib import Path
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
FIELDS = ["received_at", "device", "fw", "seq", "uptime_ms", "rms", "peak",
          "f_dom", "hi_ratio", "samples", "fifo_full"]
HB_FIELDS = ["received_at", "device", "fw", "boot_id", "uptime_ms", "state",
             "pending", "dropped", "rssi", "free_heap", "sensor_ok", "reset_reason",
             "base_mg", "cycles", "wr_seq", "ovf_blocks", "fs", "erase_ms_max", "compute_ms_max"]
# 전송 실패 기록 (펌웨어 rc-1.1부터, tls_new·reuse_drop·post_retry는 rc-1.2부터). 예전 펌웨어는 빈 값
HB_TX_FIELDS = ["tx_req", "tx_ok", "wifi_fail", "conn_fail", "body_timeout", "body_short", "noresp", "http_err",
                "last_err", "last_err_ago_s", "last_err_rssi", "last_err_bytes", "tls_err", "min_heap",
                "tls_new", "reuse_drop", "post_retry"]
HB_FIELDS += HB_TX_FIELDS
# 특징값 펌웨어(fs-1.0) 상태. 예전 펌웨어는 빈 값
HB_FEAT_FIELDS = ["feat_ok", "feat_q", "feat_drop", "feat_busy", "feat_fail_min", "feat_ms_max"]
HB_FIELDS += HB_FEAT_FIELDS
HB_EXTRA = HB_FIELDS[12:]

# 원본 형식 (펌웨어 lh-5.0과 같아야 함)
RAW_MAGIC = b"LHR1"
RAW_HEAD = struct.Struct("<4sIIHH")          # 16바이트
RAW_EVENT = struct.Struct("<BBHII")          # 12바이트
REC_HEAD = struct.Struct("<HBBIIIHHI")       # 24바이트
REC_SIZE = REC_HEAD.size + 200 * 6           # 1224바이트
BOOT_PREFIX = struct.Struct("<I")            # 저장할 때 묶음 앞에 붙이는 boot_id
STORED_SIZE = BOOT_PREFIX.size + REC_SIZE    # 1228바이트
REC_MAGIC = 0x484C
EV_NAMES = {1: "START", 2: "SPIN", 3: "END", 4: "BOOT"}

# 실시간 판정 설정 (server_config.py에 없으면 기본값)
HERE = Path(__file__).resolve().parent
JUDGE = getattr(_cfg, "JUDGE", True)                          # False면 판정 없이 수집만
AI_DIR = getattr(_cfg, "AI_DIR", str(HERE.parent / "ai"))     # compare_models.py, models/rf_ens.joblib가 있는 폴더
MODEL_PATH = getattr(_cfg, "MODEL_PATH", None)                # 없으면 AI_DIR/models/rf_ens.joblib
JUDGE_SOURCE = getattr(_cfg, "JUDGE_SOURCE", "fw")            # "fw" 펌웨어 특징값 / "raw" 원본으로 다시 계산한 값
START_MODE = getattr(_cfg, "START_MODE", "shock")             # "shock" 충격+동작 / "rule" rms 규칙만
SHOCK_RATIO = getattr(_cfg, "SHOCK_RATIO", 8)
CHECK_FEATURES = getattr(_cfg, "CHECK_FEATURES", True)        # 원본으로 펌웨어 특징값 검증
BACKEND_URL = getattr(_cfg, "BACKEND_URL", "")                # 예: "http://127.0.0.1:3000" (비우면 안 보냄)
BACKEND_TOKEN = getattr(_cfg, "BACKEND_TOKEN", "")            # 백엔드 .env의 IOT_TOKEN
rt = None                                                     # realtime.Realtime (main에서 만듦)
backend = None                                                # backend_link.Backend (BACKEND_URL이 있을 때 main에서 만듦)
SIM_CLOCK = os.environ.get("LH_SIM_CLOCK") == "1"             # 시험용: X-Sim-Time 헤더를 받은 시각으로 씀 (평소엔 꺼짐)


def now_iso(handler):
    """받은 시각 (시험 모드면 X-Sim-Time 헤더)."""
    if SIM_CLOCK and handler.headers.get("X-Sim-Time"):
        return datetime.fromisoformat(handler.headers["X-Sim-Time"]).isoformat(timespec="milliseconds")
    return datetime.now().isoformat(timespec="milliseconds")

latest = {}      # 기기별 마지막으로 저장한 요약값
latest_hb = {}   # 기기별 마지막 생존 신호
latest_raw = {}  # 기기별 원본 수신 상태
recent = {}      # 기기별 최근 (seq, uptime_ms) - 재전송으로 같은 값이 또 오면 무시
last_item = {}   # 기기별 마지막으로 저장한 (seq, uptime_ms) - 공백 검사용
raw_seen = {}    # (날짜, 기기) → 그날 raw.bin에 저장한 (boot_id, seq) 집합 (재전송 중복 방지)
raw_last = {}    # 기기 → 마지막으로 저장한 (boot_id, seq) - 빠진 묶음 검사용
ev_seen = {}     # 기기 → 최근 받은 이벤트 (boot_id, type, code, seq, esp_ms) - 재전송 중복 방지
cycle_now = {}   # 기기 → 진행 중인 사이클 {"boot_id", "start_seq", "start_at"} (/latest 표시용)
EVENT_FIELDS = ["received_at", "boot_id", "type", "code", "seq", "esp_ms", "est_pc_time"]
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


def upgrade_header(path, fields):
    """이미 있는 파일의 열 이름 줄이 fields와 다르면 새 열로 다시 씀 (lock 안에서 호출)
    예전 열은 이름으로 옮기고, 없는 칸은 빈 값. 열이 바뀔 때 한 번만 일어남"""
    with open(path, newline="", encoding="utf-8") as f:
        head = next(csv.reader(f), None)
    if head is None or head == fields:
        return
    with open(path, newline="", encoding="utf-8") as f:
        old = list(csv.DictReader(f))
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(old)
    os.replace(tmp, path)
    print(f"[알림] {path} 열 이름을 새 형식으로 바꿈 ({len(head)}열 → {len(fields)}열, {len(old)}줄 옮김)", flush=True)


def save_csv(path, fields, rows):
    new_file = not os.path.exists(path)
    if not new_file:
        upgrade_header(path, fields)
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


def feat_is_fresh(data, received_at):
    """특징값 중 가장 최근 1초 기록이 받기 전 FRESH_S초 안에 측정한 것인지 (밀려서 늦게 온 묶음은 생존으로 안 침)"""
    from backend_link import FRESH_S
    try:
        last_ms = max(int(r[1]) for r in data.get("sec", []))
        age_s = (int(data["now_ms"]) - last_ms) / 1000
    except (ValueError, KeyError, TypeError, IndexError):
        return False
    return -5 <= age_s <= FRESH_S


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


# ---- 원본 하루 파일 (모두 lock 안에서 호출)
def raw_path(day, device):
    return os.path.join(DATA_DIR, day, f"{safe_name(device)}_raw.bin")


def seen_of(day, device):
    """그날 raw.bin에 이미 저장한 (boot_id, seq). 서버를 다시 켰으면 파일에서 읽음"""
    key = (day, device)
    if key not in raw_seen:
        seen = set()
        p = raw_path(day, device)
        if os.path.exists(p):
            with open(p, "rb") as f:
                while True:
                    r = f.read(STORED_SIZE)
                    if len(r) < STORED_SIZE:
                        break
                    seen.add((BOOT_PREFIX.unpack_from(r, 0)[0], REC_HEAD.unpack_from(r, BOOT_PREFIX.size)[3]))
        raw_seen[key] = seen
    return raw_seen[key]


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

    def _send_error_quiet(self, code, msg):
        # 보낸 쪽이 이미 연결을 끊었으면 응답을 못 씀 → 오류 출력 없이 넘어감
        try:
            self.send_error(code, msg)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            self.close_connection = True

    def _client_ip(self):
        # 터널을 거치면 client_address는 127.0.0.1이라 터널이 붙여준 헤더를 씀
        fwd = self.headers.get("X-Forwarded-For")
        if fwd:
            return fwd.split(",")[0].strip()
        return self.headers.get("CF-Connecting-IP", self.client_address[0])

    def do_POST(self):
        path = self.path.split("?")[0]
        if path not in ("/data", "/heartbeat", "/raw", "/feat"):
            self.send_error(404)
            return
        if TOKEN and self.headers.get("X-Token") != TOKEN:
            print(f"[거부] 토큰 불일치 요청 {path} ({self._client_ip()})", flush=True)
            self.send_error(403)
            return
        if path == "/data":
            self._handle_data()
        elif path == "/feat":
            self._handle_feat()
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
            received_at = now_iso(self)
            boot, now_ms, events, recs, bad = parse_raw(body)
        except (ValueError, struct.error) as e:
            m = re.match(r"length (\d+) != (\d+)", str(e))
            sent = int(self.headers.get("Content-Length", 0) or 0)
            if m and int(m.group(1)) < int(m.group(2)) and int(m.group(1)) < sent:
                # Content-Length보다 덜 왔음 = 보낸 쪽(ESP)이 본문을 다 못 보내고 끊음 (펌웨어 body_timeout/body_short)
                print(f"[거부] 원본 본문 잘림: {m.group(1)} / {m.group(2)}바이트만 옴 - 기기가 보내다 끊음 "
                      f"({device or '?'}, {self._client_ip()})", flush=True)
            else:
                print(f"[거부] 잘못된 원본: {e} ({device or '?'}, {self._client_ip()})", flush=True)
            self._send_error_quiet(400, f"bad raw: {e}")
            return

        boot_hex = f"{boot:08X}"
        rx = datetime.fromisoformat(received_at)
        off = rx - timedelta(milliseconds=now_ms)        # ESP 시각 → PC 시각 (이 전송 기준, 수 초 오차)
        day = received_at[:10]
        yday = (rx - timedelta(days=1)).strftime("%Y-%m-%d")
        prefix = BOOT_PREFIX.pack(boot)
        new, gap, reboot = [], 0, False
        with lock:
            seen, seen_y = seen_of(day, device), seen_of(yday, device)
            for k in [k for k in raw_seen if k[1] == device and k[0] not in (day, yday)]:
                del raw_seen[k]                          # 오늘·어제 것만 메모리에 둠
            chunks = []
            for seq, rec, flags, ovf in sorted(recs, key=lambda r: r[0]):
                key = (boot, seq)
                if key in seen or key in seen_y:
                    continue
                seen.add(key)
                chunks.append(prefix + rec)
                new.append((seq, flags, ovf))
                prev = raw_last.get(device)
                if prev is None or prev[0] != boot:
                    reboot = prev is not None
                    raw_last[device] = key
                elif seq > prev[1]:
                    gap += seq - prev[1] - 1
                    raw_last[device] = key
            if chunks:
                day_dir(day)
                with open(raw_path(day, device), "ab") as f:
                    f.write(b"".join(chunks))

            save_csv(day_file(received_at, device, "timesync"), SYNC_FIELDS,
                     [{"received_at": received_at, "boot_id": boot_hex, "now_ms": now_ms, "nrec": len(recs)}])

            evs = ev_seen.setdefault(device, deque(maxlen=200))
            cyc_rows, other_rows, new_ev = [], [], []
            for typ, code, seq, ms in events:
                k = (boot, typ, code, seq, ms)
                if k in evs:
                    continue
                evs.append(k)
                new_ev.append((typ, code, seq, ms))
                est = (off + timedelta(milliseconds=ms)).isoformat(timespec="milliseconds")
                row = {"received_at": received_at, "boot_id": boot_hex, "type": EV_NAMES.get(typ, str(typ)),
                       "code": code, "seq": seq, "esp_ms": ms, "est_pc_time": est}
                (cyc_rows if typ in (1, 2, 3) else other_rows).append(row)
                if typ == 1:
                    cycle_now[device] = {"boot_id": boot_hex, "start_seq": seq, "start_at": est}
                elif typ == 3 or typ == 4:
                    cycle_now.pop(device, None)
            if cyc_rows:
                save_csv(day_file(received_at, device, "cycles"), EVENT_FIELDS, cyc_rows)
            if other_rows:
                save_csv(day_file(received_at, device, "eventlog"), EVENT_FIELDS, other_rows)

            last = raw_last.get(device)
            latest_raw[device] = {"received_at": received_at, "fw": fw, "boot_id": boot_hex,
                                  "file": raw_path(day, device),
                                  "last_seq": last[1] if last and last[0] == boot else None,
                                  "cycle": cycle_now.get(device)}

        t = received_at[11:19]
        dup = len(recs) - len(new)
        ovf = sum(1 for r in new if r[2])
        msg = f"{t}  {device}({fw or 'fw?'})  원본 "
        msg += f"#{new[0][0]}~#{new[-1][0]} {len(new)}묶음 저장" if new else f"{len(recs)}묶음"
        if reboot:
            msg += "  새 부팅"
        if dup:
            msg += f"  중복 {dup}개 무시"
        if gap:
            msg += f"  빠진 묶음 {gap}"
        if bad:
            msg += f"  CRC 틀림 {bad}개 버림"
        if ovf:
            msg += f"  버퍼넘침 {ovf}"
        for typ, code, seq, _ in new_ev:
            msg += f"  [{EV_NAMES.get(typ, typ)}{'' if typ in (2, 4) else f' {code}'} #{seq}]"
        if device in cycle_now:
            msg += f"  (사이클 진행 중, #{cycle_now[device]['start_seq']}부터)"
        print(msg, flush=True)
        self._reply(200, b"OK", "text/plain")
        if rt is not None and recs:
            try:
                rt.on_raw(device, boot, now_ms, recs, received_at)
            except Exception as e:                       # 판정 쪽 문제로 수집이 멈추지 않게
                print(f"[판정 오류] 원본 처리: {type(e).__name__}: {e}", flush=True)

    def _handle_feat(self):
        device = self.headers.get("X-Device", "")
        try:
            data = json.loads(self._read_body())
            device = str(data.get("device") or device)
            if not device:
                raise ValueError("device missing")
            received_at = now_iso(self)
        except (ValueError, KeyError, TypeError) as e:
            print(f"[거부] 잘못된 특징값: {e} ({device or '?'}, {self._client_ip()})", flush=True)
            self._send_error_quiet(400, f"bad feat: {e}")
            return
        if backend is not None and feat_is_fresh(data, received_at):
            backend.beat(device)                     # 펌웨어 생존 신호는 30분마다라, 30초마다 오는 특징값으로 살아 있음을 알림
        if rt is None:
            self._reply(200, b"OK", "text/plain")
            return
        try:
            n_sec, n_ten, n_min = rt.on_feat(device, data, received_at)
        except (ValueError, KeyError, TypeError, IndexError) as e:
            print(f"[거부] 특징값 형식 오류: {e} ({device})", flush=True)
            self._send_error_quiet(400, f"bad feat: {e}")
            return
        except Exception as e:
            print(f"[판정 오류] 특징값 처리: {type(e).__name__}: {e} ({device})", flush=True)
            self._reply(200, b"OK", "text/plain")       # 저장 이후 판정 쪽 오류 → 다시 보내도 소용없으니 받은 걸로
            return
        drop = data.get("drop") or []
        extra = f"  버림 {drop}" if any(drop[:3]) else ""
        print(f"{received_at[11:19]}  {device}({data.get('fw', '?')})  특징 1초 {n_sec} · 10초 {n_ten} · 1분 {n_min}{extra}", flush=True)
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

        if rt is not None:
            rt.on_heartbeat(hb["device"], data)
        if backend is not None:
            ok = data.get("sensor_ok", True)         # 칸이 없는 펌웨어는 정상으로 봄 (CSV 기록은 예전대로)
            backend.beat(hb["device"], ok in (True, 1, "1", "true"))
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
        if "tx_req" in data:                         # rc-1.1 이상: 전송 기록 (부팅 후 누적)
            g = lambda k: data.get(k, "-")
            tx = (f'          전송 요청={g("tx_req")} 성공={g("tx_ok")}')
            if "tls_new" in data:
                tx += f'  새연결={g("tls_new")} 끊긴연결={g("reuse_drop")} 재시도={g("post_retry")}'
            tx += (f'  실패[WiFi {g("wifi_fail")} 연결 {g("conn_fail")} 시간초과 {g("body_timeout")} '
                   f'잘림 {g("body_short")} 무응답 {g("noresp")} http {g("http_err")}]  최소heap={g("min_heap")}')
            if data.get("last_err"):
                tx += (f'  마지막 실패={g("last_err")}({g("last_err_ago_s")}초 전, RSSI {g("last_err_rssi")}, '
                       f'{g("last_err_bytes")}바이트 보냄, TLS {g("tls_err")})')
            print(tx, flush=True)
        self._reply(200)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/" and rt is not None:
            self._reply(200, rt.page(), "text/html; charset=utf-8")
            return
        if path == "/status" and rt is not None:
            body = json.dumps(rt.status(), ensure_ascii=False, default=str).encode("utf-8")
            self._reply(200, body, "application/json; charset=utf-8")
            return
        if path != "/latest":
            self.send_error(404)
            return
        with lock:
            body = json.dumps({"data": latest, "heartbeat": latest_hb, "raw": latest_raw},
                              ensure_ascii=False, indent=2).encode("utf-8")
        self._reply(200, body, "application/json; charset=utf-8")

    def log_message(self, *args):
        pass  # 기본 접속 로그는 숨김


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    if BACKEND_URL:
        from backend_link import Backend
        backend = Backend(BACKEND_URL, BACKEND_TOKEN)
        print(f"백엔드 전송: {BACKEND_URL}  (판정 사건·생존 신호)", flush=True)
    if JUDGE:
        import realtime
        rt = realtime.Realtime(DATA_DIR, AI_DIR, MODEL_PATH, source=JUDGE_SOURCE, start_mode=START_MODE,
                               shock_ratio=SHOCK_RATIO, check=CHECK_FEATURES,
                               backend_url=BACKEND_URL, backend_token=BACKEND_TOKEN,
                               backend=backend)
        if SIM_CLOCK:
            rt.clock = lambda: getattr(rt, "last_rx", datetime.now())
            print("[시험 모드] X-Sim-Time 헤더를 받은 시각으로 씀", flush=True)
    print(f"ESP32 SERVER_BASE: {PUBLIC_URL}  (특징값 /feat, 원본 /raw, 생존 신호 /heartbeat, 예전 요약값 /data)")
    print(f"현황 페이지: http://localhost:{PORT}/  (ngrok 주소로도 열림)")
    print(f"서버 시작: 포트 {PORT}  (종료: Ctrl+C)")
    print(f"토큰 검사: {'사용 (X-Token 헤더 필요)' if TOKEN else '사용 안 함'}")
    print(f"저장 위치: {os.path.abspath(os.path.join(DATA_DIR, '<날짜>'))}  (분석용 변환: python raw_to_csv.py)\n", flush=True)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버 종료")
