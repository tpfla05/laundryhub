"""판정 서버 → 백엔드 전송 (표준 라이브러리만 씀. JUDGE=False여도 생존 신호는 보내려고 realtime.py에서 분리)

사건 (POST /api/iot/observations)   start / rinse / spin / end
  - 차례대로 보냄. 백엔드가 꺼져 있거나 5xx면 살아날 때까지 계속 다시 보냄 (앞 사건이 안 가면 뒤 사건도 기다림)
    예전엔 5번(약 85초) 실패하면 버려서, start가 빠지면 뒤 사건이 받아져도 사이클이 생기지 않았음
  - 4xx(형식 문제)는 다시 보내도 같으니 버림
  - eventId = <기기>-<사건 시각>-<사이클>-<사건>. 예전엔 날짜+사이클 번호라, 판정 서버를 같은 날 다시 켜면
    사이클 번호가 1부터 다시 시작해 모두 duplicate로 무시됐음

생존 신호 (POST /api/iot/heartbeat)
  - 센서 생존 신호(30분마다)를 받을 때, 그리고 최근 측정한 특징값(30초마다)을 받을 때 보냄
  - sensor_ok는 생존 신호 값만 바꿈. 특징값은 '살아 있음'만 알리고 마지막 sensor_ok를 그대로 씀
    (펌웨어가 센서 오류를 알린 뒤 특징값이 와도 정상으로 덮지 않음)
  - 밀려서 늦게 온 특징값(측정 후 FRESH_S초 넘음)은 생존으로 치지 않음 → server.py가 판단
  - 기기마다 마지막 1개만 남겨 두고 보냄 (백엔드가 멈춰도 쌓이지 않음). 실패해도 다시 보내지 않음
"""
import json
import queue
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timedelta

BACKEND_EVENTS = {"start": "start", "rinse": "rinse", "spin": "spin", "end": "end"}   # 고속탈수(high)는 보내지 않음
RETRY_MAX_S = 30            # 사건 재시도 간격 최대
FRESH_S = 90                # 측정 후 이 시간 안에 받은 특징값만 생존으로 침 (server.py에서 씀)


class Backend:
    def __init__(self, url, token):
        base = url.rstrip("/") if url else ""
        self.url = base + "/api/iot/observations" if base else ""
        self.hb_url = base + "/api/iot/heartbeat" if base else ""
        self.token = token
        self.q = queue.Queue()
        self.log = deque(maxlen=20)
        self.sent = self.failed = 0
        self.retrying = None                 # 지금 다시 보내는 중인 사건 (현황 표시용)
        self.last_at = {}                    # 기기별 마지막으로 보낸 시각 (백엔드는 같거나 이른 시각을 stale로 버림)
        self.sensor_ok = {}                  # 기기별 마지막 생존 신호의 sensor_ok
        self.hb_pending, self.hb_error = {}, {}
        self.hb_lock, self.hb_wake = threading.Lock(), threading.Event()
        if base:
            threading.Thread(target=self._run, daemon=True).start()
            threading.Thread(target=self._run_heartbeat, daemon=True).start()

    def _post(self, url, body, timeout):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Token": self.token})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(200).decode(errors="replace")

    def _note(self, line):
        line = f"{datetime.now():%H:%M:%S} {line}"
        self.log.append(line)
        print(f"[백엔드] {line}", flush=True)

    # ------------------------------------------------ 사건
    def send(self, device, event, t, cycle_id):
        if not self.url or event not in BACKEND_EVENTS:
            return
        t = t.replace(microsecond=0)
        last = self.last_at.get(device)
        if last is not None and t <= last:   # 예: 탈수와 종료가 같은 시각 → 1초씩 뒤로 밀어서 보냄
            t = last + timedelta(seconds=1)
        self.last_at[device] = t
        body = {"device": device, "bootId": "laundryhub-judge",
                "eventId": f"{device}-{t:%Y%m%d%H%M%S}-{cycle_id}-{event}",
                "measuredAt": t.astimezone().isoformat(timespec="seconds"),
                "event": BACKEND_EVENTS[event]}
        self.q.put(body)

    def _run(self):
        while True:
            body = self.q.get()
            wait, tries = 5, 0
            while True:
                tries += 1
                try:
                    status, text = self._post(self.url, body, 10)
                    result = f"{status} {text}"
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
                if tries == 1 or tries % 10 == 0:
                    self._note(f"{body['device']} {body['event']} → {result}  (다시 보내는 중, {tries}번째)")
                self.retrying = f"{body['device']} {body['event']} ({tries}번 실패)"
                time.sleep(wait)
                wait = min(RETRY_MAX_S, wait * 2)
            self.retrying = None
            self._note(f"{body['device']} {body['event']} → {result}" + (f"  ({tries}번째)" if tries > 1 else ""))

    def pending(self):
        return self.q.qsize() + (1 if self.retrying else 0)

    # ------------------------------------------------ 생존 신호
    def beat(self, device, sensor_ok=None):
        """sensor_ok: True/False = 센서 생존 신호 값, None = 특징값으로 살아 있음만 확인 (마지막 값 유지)"""
        if not self.hb_url:
            return
        if sensor_ok is not None:
            self.sensor_ok[device] = bool(sensor_ok)
        with self.hb_lock:
            self.hb_pending[device] = {"device": device, "sensor_ok": self.sensor_ok.get(device, True)}   # 시각은 백엔드가 받은 때
        self.hb_wake.set()

    def _run_heartbeat(self):
        while True:
            self.hb_wake.wait()
            with self.hb_lock:
                items, self.hb_pending = list(self.hb_pending.values()), {}
                self.hb_wake.clear()
            for body in items:
                error = None
                try:
                    self._post(self.hb_url, body, 5)
                except urllib.error.HTTPError as e:
                    error = f"HTTP {e.code} {e.read(200).decode(errors='replace')}"
                except OSError as e:
                    error = f"연결 실패 {e}"
                device = body["device"]
                if error and error != self.hb_error.get(device):     # 같은 오류는 한 번만 출력
                    self._note(f"{device} 생존 신호 → {error}")
                elif not error and self.hb_error.get(device):
                    self._note(f"{device} 생존 신호 → 다시 정상")
                self.hb_error[device] = error
