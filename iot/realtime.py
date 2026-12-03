"""server.py의 실시간 판정 부분 — 특징값 받기, 판정, 펌웨어 계산 검증, 현황 페이지, 백엔드 전송

server.py가 부르는 것
  rt = Realtime(설정)                      서버 시작할 때 한 번
  rt.on_feat(device, data, received_at)   POST /feat (펌웨어 특징값 JSON)
  rt.on_raw(device, boot, now_ms, recs, received_at)   POST /raw 저장이 끝난 뒤 (원본 묶음)
  rt.on_heartbeat(device, data)           POST /heartbeat
  rt.status() / rt.page()                 GET /status (JSON), GET / (현황 페이지)

판정에 쓰는 값 (설정 JUDGE_SOURCE)
  "fw"  : 펌웨어가 보낸 특징값 (시연 구조: 센서 → 요약값 → 판정)
  "raw" : 서버가 원본으로 다시 계산한 같은 값 (펌웨어 계산이 이상할 때 바꿔서 씀)
어느 쪽이든 원본이 오면 두 값을 비교해 data/<날짜>/<기기>_featcheck.csv에 남김

저장 (data/<날짜>/)
  <기기>_feat_sec.csv / _feat_ten.csv / _feat_min.csv   펌웨어 특징값
  <기기>_judge.csv       판정 사건 (시작·헹굼·탈수·고속탈수·종료)
  <기기>_featcheck.csv   펌웨어 값 vs 원본으로 다시 계산한 값 (기록마다 최대 상대오차)
"""
import csv
import json
import os
import queue
import struct
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timedelta

import numpy as np

import fw_features as F

REC_HEAD = struct.Struct("<HBBIIIHHI")
SEC_FIELDS = ["est_pc_time", "boot_id", "seq", "rms", "peak"]
TEN_FIELDS = ["est_pc_time", "boot_id", "seq", "fs", "spin", "rinse"]
MIN_FIELDS = ["est_pc_time", "boot_id", "seq", "fs"] + F.MINUTE_COLUMNS
JUDGE_FIELDS = ["time", "cycle", "event", "text", "source", "logged_at"]
CHECK_FIELDS = ["est_pc_time", "boot_id", "kind", "seq", "max_rel", "worst"]
BACKEND_EVENTS = {"start": "start", "rinse": "rinse", "spin": "spin", "end": "end"}   # 고속탈수(high)는 보내지 않음
CHECK_KEEP = 4000          # 기기별로 기억할 펌웨어/원본 기록 수 (비교용)
REF_JUMP = 120             # 원본 묶음이 이만큼 앞서가도 빈 번호가 안 채워지면 건너뜀


def _write(path, fields, rows):
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerows(rows)


def _iso(t):
    return t.isoformat(timespec="milliseconds")


class RefStream:
    """원본 묶음 → fw_features.FeatureStream (seq 순서대로, 빈 번호는 잠깐 기다림)."""

    def __init__(self, boot):
        self.boot, self.stream, self.next = boot, F.FeatureStream(), None
        self.buf = {}

    def add(self, blocks):
        """blocks: [(seq, t0, xyz)] → 새로 만든 기록들 [(kind, seq, t0, ...)]"""
        for seq, t0, xyz in blocks:
            if self.next is None or seq >= self.next:
                self.buf[seq] = (t0, xyz)
        if self.next is None and self.buf:
            self.next = min(self.buf)
        out = []
        while True:
            if self.next in self.buf:
                t0, xyz = self.buf.pop(self.next)
                out += self.stream.push(self.next, t0, xyz)
                self.next += 1
            elif self.buf and max(self.buf) - self.next > REF_JUMP:
                self.next = min(self.buf)          # 빈 번호를 포기하고 건너뜀 (FeatureStream이 창을 새로 셈)
            else:
                break
        return out


class Backend:
    """판정 사건 → 백엔드 POST /api/iot/observations (뒤에서 차례로, 실패하면 다시)."""

    def __init__(self, url, token):
        self.url = url.rstrip("/") + "/api/iot/observations" if url else ""
        self.token = token
        self.q = queue.Queue()
        self.log = deque(maxlen=20)
        self.sent = self.failed = 0
        self.last_at = {}                    # 기기별 마지막으로 보낸 시각 (백엔드는 같거나 이른 시각을 stale로 버림)
        if self.url:
            threading.Thread(target=self._run, daemon=True).start()

    def send(self, device, event, t, cycle_id):
        if not self.url or event not in BACKEND_EVENTS:
            return
        t = t.replace(microsecond=0)
        last = self.last_at.get(device)
        if last is not None and t <= last:   # 예: 탈수와 종료가 같은 시각 → 1초씩 뒤로 밀어서 보냄
            t = last + timedelta(seconds=1)
        self.last_at[device] = t
        body = {"device": device, "bootId": "laundryhub-judge",
                "eventId": f"{device}-{t.strftime('%Y%m%d')}-{cycle_id}-{event}",
                "measuredAt": t.astimezone().isoformat(timespec="seconds"),
                "event": BACKEND_EVENTS[event]}
        self.q.put(body)

    def _run(self):
        while True:
            body = self.q.get()
            for attempt in range(5):
                try:
                    req = urllib.request.Request(self.url, data=json.dumps(body).encode(), method="POST",
                                                 headers={"Content-Type": "application/json", "X-Token": self.token})
                    with urllib.request.urlopen(req, timeout=10) as r:
                        text = r.read(200).decode(errors="replace")
                        result = f"{r.status} {text}"
                    if '"stale"' in text:
                        result += "  [경고] 백엔드가 이전 시각이라 버림 (단계 반영 안 됨)"
                    self.sent += 1
                    break
                except urllib.error.HTTPError as e:
                    result = f"HTTP {e.code} {e.read(200).decode(errors='replace')}"
                    if 400 <= e.code < 500:          # 형식 문제 → 다시 보내도 같음
                        self.failed += 1
                        break
                except OSError as e:
                    result = f"연결 실패 {e}"
                time.sleep(min(60, 5 * 2 ** attempt))
            else:
                self.failed += 1
            line = f"{datetime.now():%H:%M:%S} {body['device']} {body['event']} → {result}"
            self.log.append(line)
            print(f"[백엔드] {line}", flush=True)


class Realtime:
    def __init__(self, data_dir, ai_dir, model_path=None, source="fw", start_mode="shock", shock_ratio=8.0,
                 check=True, backend_url="", backend_token=""):
        self.data_dir, self.source, self.check = data_dir, source, check
        self.clock = datetime.now            # 재생·시험 모드에서 바꿔 씀 (현황 페이지의 '지금', 판정까지 걸린 시간)
        self.banner = ""                     # 현황 페이지 제목 옆 표시 (재생 모드 안내)
        self.start_mode, self.shock_ratio = start_mode, shock_ratio
        self.lock = threading.RLock()
        self.judges, self.refs = {}, {}
        self.fw_store, self.ref_store, self.check_rows = {}, {}, {}
        self.feat_info, self.hb_info = {}, {}
        self.events = deque(maxlen=60)
        self.backend = Backend(backend_url, backend_token)
        self.model, self.model_error = None, None
        try:
            import judge as J
            self.J = J
            self.model = J.Model(ai_dir, model_path)
            print(f"판정 모델: {self.model.path}  (판정 입력: {'펌웨어 특징값' if source == 'fw' else '원본으로 다시 계산한 값'}, "
                  f"시작 방식: {start_mode}{' ' + str(shock_ratio) + '배' if start_mode == 'shock' else ''})", flush=True)
        except Exception as e:                           # 모델이 없어도 수집은 계속
            self.model_error = f"{type(e).__name__}: {e}"
            print(f"[알림] 판정 모델을 못 불러옴 - 판정 없이 수집만 함 ({self.model_error})", flush=True)
        if self.backend.url:
            print(f"백엔드 전송: {self.backend.url}", flush=True)

    # ------------------------------------------------ 공통
    def _day_path(self, t, device, kind):
        d = os.path.join(self.data_dir, t.strftime("%Y-%m-%d"))
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, f"{device}_{kind}.csv")

    def _judge(self, device):
        if self.model is None:
            return None
        if device not in self.judges:
            self.judges[device] = self.J.DeviceJudge(device, self.model, self._on_event,
                                                     start_mode=self.start_mode, shock_ratio=self.shock_ratio)
        return self.judges[device]

    def _on_event(self, device, state, t, text, cycle_id):
        now = self.clock()
        row = {"time": _iso(t), "cycle": cycle_id, "event": state, "text": text, "source": self.source,
               "logged_at": _iso(now)}
        _write(self._day_path(t, device, "judge"), JUDGE_FIELDS, [row])
        self.events.append({"device": device, **row})
        delay = (now - t).total_seconds()
        print(f"\n>>> [판정] {t:%H:%M:%S} {device}  {text}   (판정까지 {delay:.0f}초)\n", flush=True)
        self.backend.send(device, state, t, cycle_id)

    # ------------------------------------------------ 펌웨어 특징값
    def on_feat(self, device, data, received_at):
        rx = datetime.fromisoformat(received_at)
        self.last_rx = rx
        boot = str(data["boot_id"])
        off = rx - timedelta(milliseconds=int(data["now_ms"]))
        secs = [("sec", int(r[0]), off + timedelta(milliseconds=int(r[1])), float(r[2]), float(r[3]))
                for r in data.get("sec", [])]
        tens = [("ten", int(r[0]), off + timedelta(milliseconds=int(r[1])), float(r[2]), float(r[3]), float(r[4]))
                for r in data.get("ten", [])]
        mins = []
        for r in data.get("min", []):
            if len(r) != 3 + len(F.MINUTE_COLUMNS):
                raise ValueError(f"min 항목 길이 {len(r)}")
            mins.append(("min", int(r[0]), off + timedelta(milliseconds=int(r[1])), float(r[2]), [float(v) for v in r[3:]]))
        with self.lock:
            self._save_feat(device, boot, secs, tens, mins)
            self.feat_info[device] = {"received_at": received_at, "fw": data.get("fw"), "boot_id": boot,
                                      "drop": data.get("drop"), "ms_max": data.get("ms_max"),
                                      "n": [len(secs), len(tens), len(mins)],
                                      "last_seq": max([r[1] for r in secs], default=None)}
            for r in secs + tens + mins:
                self._remember(self.fw_store, device, boot, r)
                self._compare(device, boot, r[0], r[1])
            if self.source == "fw":
                j = self._judge(device)
                if j is not None:
                    j.add(boot, secs + tens + mins)
        return len(secs), len(tens), len(mins)

    def _save_feat(self, device, boot, secs, tens, mins):
        by = {}
        for kind, rows in (("feat_sec", secs), ("feat_ten", tens), ("feat_min", mins)):
            for r in rows:
                if kind == "feat_sec":
                    row = {"est_pc_time": _iso(r[2]), "boot_id": boot, "seq": r[1], "rms": r[3], "peak": r[4]}
                elif kind == "feat_ten":
                    row = {"est_pc_time": _iso(r[2]), "boot_id": boot, "seq": r[1], "fs": r[3], "spin": r[4], "rinse": r[5]}
                else:
                    row = {"est_pc_time": _iso(r[2]), "boot_id": boot, "seq": r[1], "fs": r[3],
                           **dict(zip(F.MINUTE_COLUMNS, r[4]))}
                by.setdefault((self._day_path(r[2], device, kind), kind), []).append(row)
        fields = {"feat_sec": SEC_FIELDS, "feat_ten": TEN_FIELDS, "feat_min": MIN_FIELDS}
        for (path, kind), rows in by.items():
            _write(path, fields[kind], rows)

    # ------------------------------------------------ 원본 → 같은 계산 → 비교 (+ JUDGE_SOURCE="raw"면 판정)
    def on_raw(self, device, boot_int, now_ms, recs, received_at):
        if not self.check and self.source != "raw":
            return
        boot = f"{boot_int:08X}"
        off = datetime.fromisoformat(received_at) - timedelta(milliseconds=now_ms)
        blocks = []
        for seq, rec, flags, ovf in recs:
            t0 = REC_HEAD.unpack_from(rec, 0)[4]
            blocks.append((seq, t0, np.frombuffer(rec, dtype="<i2", count=600, offset=REC_HEAD.size).reshape(200, 3)))
        with self.lock:
            ref = self.refs.get(device)
            if ref is None or ref.boot != boot:
                ref = self.refs[device] = RefStream(boot)
            made = ref.add(blocks)
            records = []
            for r in made:
                t = off + timedelta(milliseconds=r[2])
                rec = (r[0], r[1], t, *r[3:]) if r[0] == "sec" else (r[0], r[1], t, *r[4:])
                records.append(rec)
                self._remember(self.ref_store, device, boot, rec)
                self._compare(device, boot, rec[0], rec[1])
            if self.source == "raw" and records:
                j = self._judge(device)
                if j is not None:
                    j.add(boot, records)

    def _remember(self, store, device, boot, rec):
        d = store.setdefault(device, {})
        d[(boot, rec[0], rec[1])] = rec
        if len(d) > CHECK_KEEP:
            for k in list(d)[: len(d) - CHECK_KEEP]:
                del d[k]

    def _compare(self, device, boot, kind, seq):
        key = (boot, kind, seq)
        a = self.fw_store.get(device, {}).get(key)
        b = self.ref_store.get(device, {}).get(key)
        if a is None or b is None:
            return
        if kind == "sec":
            names, va, vb = ["rms", "peak"], a[3:5], b[3:5]
        elif kind == "ten":
            names, va, vb = ["fs", "spin", "rinse"], a[3:6], b[3:6]
        else:
            names, va, vb = ["fs"] + F.MINUTE_COLUMNS, [a[3], *a[4]], [b[3], *b[4]]
        va, vb = np.asarray(va, float), np.asarray(vb, float)
        rel = np.abs(va - vb) / np.maximum(np.abs(vb), 1e-6)
        worst = int(np.argmax(rel))
        row = {"est_pc_time": _iso(b[2]), "boot_id": boot, "kind": kind, "seq": seq,
               "max_rel": float(rel[worst]), "worst": names[worst]}
        _write(self._day_path(b[2], device, "featcheck"), CHECK_FIELDS, [row])
        rows = self.check_rows.setdefault(device, {"sec": deque(maxlen=600), "ten": deque(maxlen=60), "min": deque(maxlen=10)})
        rows[kind].append(row)
        del self.fw_store[device][key]
        del self.ref_store[device][key]

    def on_heartbeat(self, device, data):
        with self.lock:
            self.hb_info[device] = {k: data.get(k) for k in ("fw", "fs", "free_heap", "min_heap", "rssi", "feat_ok", "feat_q",
                                                              "feat_drop", "feat_busy", "feat_fail_min", "feat_ms_max")}
            self.hb_info[device]["received_at"] = datetime.now().isoformat(timespec="seconds")

    # ------------------------------------------------ 표시
    def status(self):
        with self.lock:
            devices = sorted(set(self.judges) | set(self.feat_info) | set(self.refs) | set(self.hb_info))
            out = {"now": self.clock().isoformat(timespec="seconds"), "banner": self.banner, "source": self.source,
                   "start_mode": self.start_mode, "shock_ratio": self.shock_ratio,
                   "model": str(self.model.path) if self.model else None, "model_error": self.model_error,
                   "backend": {"url": self.backend.url, "sent": self.backend.sent, "failed": self.backend.failed,
                               "log": list(self.backend.log)},
                   "devices": {}, "events": list(self.events)[-30:]}
            for d in devices:
                j = self.judges.get(d)
                chk = {}
                for kind, rows in self.check_rows.get(d, {}).items():
                    if rows:
                        worst = max(rows, key=lambda r: r["max_rel"])
                        chk[kind] = {"n": len(rows), "max_rel": worst["max_rel"], "worst": worst["worst"],
                                     "at": worst["est_pc_time"][11:19]}
                out["devices"][d] = {"judge": j.status() if j else None, "feat": self.feat_info.get(d),
                                     "heartbeat": self.hb_info.get(d), "check": chk}
            return out

    def page(self):
        return PAGE.encode("utf-8")


PAGE = r"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>런드리허브 실시간 판정</title>
<style>
body{font-family:system-ui,-apple-system,"Malgun Gothic",sans-serif;margin:16px;background:#f6f7f9;color:#1d2330}
h1{font-size:20px;margin:0 0 4px} .sub{color:#667;font-size:13px;margin-bottom:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:12px}
.card{background:#fff;border:1px solid #dde1e8;border-radius:10px;padding:14px}
.name{font-weight:600;font-size:15px}.state{font-size:28px;font-weight:700;margin:6px 0}
.idle{color:#8a93a3}.wash{color:#2a6fdb}.rinse{color:#0f9d8a}.spin{color:#c77700}.high{color:#d14b2f}.end{color:#555}
table{border-collapse:collapse;width:100%;font-size:13px} td{padding:3px 4px;border-top:1px solid #eef0f3;vertical-align:top}
td:first-child{color:#667;width:30%;white-space:nowrap}.bar{height:8px;background:#e6e9ef;border-radius:4px;overflow:hidden;display:flex}
.bar span{display:block;height:100%}.ok{color:#1a7f37}.bad{color:#c62828}.muted{color:#8a93a3}
.log{background:#fff;border:1px solid #dde1e8;border-radius:10px;padding:10px 14px;margin-top:14px;font-size:13px}
.log div{padding:2px 0;border-top:1px solid #f0f2f5}
</style></head><body>
<h1>런드리허브 실시간 판정</h1><div class="sub" id="sub">불러오는 중…</div>
<div class="grid" id="grid"></div>
<div class="log"><b>판정 기록</b><div id="events"></div></div>
<div class="log"><b>백엔드 전송</b><div id="backend"></div></div>
<script>
const NAMES={wash:"세탁",rinse:"헹굼",spin:"탈수"};const COL={wash:"#2a6fdb",rinse:"#0f9d8a",spin:"#c77700"};
let NOW=Date.now();
function ago(s){if(!s)return"-";const d=(NOW-new Date(s))/1000;return d<90?Math.round(d)+"초 전":Math.round(d/60)+"분 전"}
function pct(x){return x==null?"-":(x*100).toExponential(1)+"%"}
function esc(s){return String(s??"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]))}
async function load(){
 let s;try{s=await (await fetch("status",{cache:"no-store"})).json()}catch(e){document.getElementById("sub").textContent="서버 연결 안 됨";return}
 NOW=new Date(s.now).getTime();
 document.getElementById("sub").textContent=(s.banner?s.banner+" · ":"")+`${s.now.replace("T"," ")} · 판정 입력: ${s.source=="fw"?"펌웨어 특징값":"원본 재계산"} · 시작: ${s.start_mode=="shock"?"충격 "+s.shock_ratio+"배":"rms 규칙"}`+(s.model_error?" · 모델 오류: "+s.model_error:"");
 let html="";
 for(const [d,v] of Object.entries(s.devices)){
  const j=v.judge||{},st=j.state||"idle",l=j.last||{},f=v.feat||{},hb=v.heartbeat||{};
  let ev=Object.entries(j.cycle_events||{}).map(([k,t])=>`${({start:"시작",rinse:"헹굼",spin:"탈수",high:"고속탈수",end:"종료"})[k]||k} ${t.slice(11,19)}`).join(" → ");
  let pr="";if(j.proba){pr='<div class="bar">'+j.proba.map((p,i)=>`<span style="width:${p*100}%;background:${COL[["wash","rinse","spin"][i]]}" title="${NAMES[["wash","rinse","spin"][i]]} ${(p*100).toFixed(0)}%"></span>`).join("")+"</div>"+j.proba.map((p,i)=>NAMES[["wash","rinse","spin"][i]]+" "+(p*100).toFixed(0)+"%").join(" · ")}
  let chk=Object.entries(v.check||{}).map(([k,c])=>`<span class="${c.max_rel<1e-3?"ok":"bad"}">${({sec:"1초",ten:"10초",min:"1분"})[k]} ${c.n}개 최대 ${c.max_rel.toExponential(1)} (${esc(c.worst)})</span>`).join("<br>")||'<span class="muted">원본 대기</span>';
  let done=(j.done||[]).slice(-3).reverse().map(c=>`${c.start.slice(11,16)}~${c.end?c.end.slice(11,16):"?"} ${esc(c.ended_by||"")}`).join("<br>")||"-";
  html+=`<div class="card"><div class="name">${esc(d)} <span class="muted">${esc(f.fw||hb.fw||"")}</span></div>
  <div class="state ${st}">${esc(j.state_name||"판정 없음")}</div>
  <table><tr><td>이번 사이클</td><td>${ev||"-"}</td></tr>
  <tr><td>단계 확률</td><td>${pr||"-"}</td></tr>
  <tr><td>특징값 수신</td><td>${ago(f.received_at)} · 1초 ${f.n?f.n[0]:"-"} / 10초 ${f.n?f.n[1]:"-"} / 1분 ${f.n?f.n[2]:"-"}</td></tr>
  <tr><td>rms 5초 / 기준선</td><td>${l.rms5??"-"} / ${l.base??"-"}</td></tr>
  <tr><td>충격 비율</td><td>${l.shock_ratio??"-"}${j.shock_pending?" · 시작 확인 중 ("+j.shock_pending.slice(11,19)+")":""}</td></tr>
  <tr><td>26.8Hz / 샘플링</td><td>${l.spin??"-"} / ${l.fs??"-"}Hz</td></tr>
  <tr><td>계산 검증</td><td>${chk}</td></tr>
  <tr><td>센서 상태</td><td>${hb.received_at?ago(hb.received_at)+" · RSSI "+hb.rssi+" · 메모리 "+hb.free_heap+" (최저 "+hb.min_heap+") · 계산 최대 "+hb.feat_ms_max+"ms · 버림 "+hb.feat_drop:"생존 신호 대기"}</td></tr>
  <tr><td>지난 사이클</td><td>${done}</td></tr></table></div>`}
 document.getElementById("grid").innerHTML=html||'<div class="muted">아직 받은 특징값이 없어요</div>';
 document.getElementById("events").innerHTML=s.events.slice().reverse().map(e=>`<div>${e.time.slice(11,19)} <b>${esc(e.device)}</b> ${esc(e.text)} <span class="muted">(판정 ${e.logged_at.slice(11,19)})</span></div>`).join("")||'<div class="muted">없음</div>';
 const b=s.backend;document.getElementById("backend").innerHTML=b.url?`<div>${esc(b.url)} · 성공 ${b.sent} · 실패 ${b.failed}</div>`+b.log.slice().reverse().map(x=>`<div>${esc(x)}</div>`).join(""):'<div class="muted">꺼짐 (server_config.py의 BACKEND_URL)</div>';
}
load();setInterval(load,5000);
</script></body></html>"""
