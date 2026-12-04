"""실시간 세탁 단계 판정 엔진 (server.py가 기기마다 하나씩 씀)

입력: 펌웨어 특징값 (또는 원본으로 다시 계산한 같은 값, fw_features.py)
  sec : 1초마다 rms, 최대 충격
  ten : 10초 창마다 수평 26.8Hz 세기(spin), 수직 40~70Hz 에너지(rinse)
  min : 1분 창마다 단계 모델 특징 21개
출력: 사건 (시작, 헹굼, 탈수, 고속탈수, 종료) → 콜백

판정 규칙 (ai/realtime_replay.py와 같은 값)
  시작   : 1초 최대 충격 ≥ 직전 10분 중앙값 × SHOCK_RATIO, 그 뒤 3분 안에
           5초 평균 rms ≥ 대기 기준선(최근 15분 대기 중 하위 20%) × 1.2 가 20초 유지 → 시작 (시작 시각 = 충격 시각)
           START_MODE = "rule"이면 충격 조건 없이 rms 조건만
  헹굼   : 시작 후 보호 시간이 지난 뒤, 수직 40~70Hz가 직전 3분 중앙값 × 2 이상인 10초 창이 30초 연속
           (헹굼 규칙이 안 걸려도 평소 세탁 시간이 지나면 모델로 넘어갈 수 있음)
  단계 모델 : rf_ens 확률. 다음 단계 확률 ≥ 0.5가 2분 연속 → 다음 단계. 평소보다 길어지면 1분에 0.05씩 낮춤(최저 0.3)
  고속탈수 : 탈수 단계에서 수평 26.8Hz ≥ 잡음 바닥 × 20 인 10초 창이 최근 90초 중 80% 이상
  종료   : 고속탈수 확정 뒤 26.8Hz가 2분 연속 약함
  보조 종료: 시작 후 30분이 지난 뒤 최근 30분 중 90%가 조용, 또는 시작 후 2시간

처리 순서: 기록을 묶음 번호(seq) 순서로 처리. 1분 기록은 계산이 조금 늦게 오므로
  '마지막 1분 창 끝 + 59' 또는 '가장 최근 묶음 - 90' 중 큰 번호까지만 처리하고 나머지는 기다림
"""
import heapq
import math
import sys
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

STATE_NAMES = {"idle": "대기", "wash": "세탁", "rinse": "헹굼", "spin": "탈수", "high": "고속탈수", "end": "종료"}
PHASES = ["wash", "rinse", "spin"]

# 시작
START_RATIO = 1.2
START_HOLD_S = 20
BASELINE_WINDOW = timedelta(minutes=15)
BASELINE_QUANTILE = 0.2
MIN_BASELINE_S = 30
SHOCK_BASELINE = timedelta(minutes=10)
SHOCK_CONFIRM = timedelta(minutes=3)
SHOCK_LAG = timedelta(seconds=10)          # 기준선은 지금 10초를 뺀 앞 10분
REFRACTORY = timedelta(minutes=2)
# 보조 종료
QUIET_WINDOW = timedelta(minutes=30)
QUIET_FRACTION = 0.9
MAX_CYCLE = timedelta(hours=2)
# 헹굼·고속탈수·종료
RINSE_RATIO = 2.0
RINSE_REQUIRED = 3                          # 10초 창 3개 = 30초
RINSE_LOOKBACK = timedelta(seconds=180)
SPIN_STRONG_RATIO = 20
SPIN_CONFIRM_N = 9                          # 90초
SPIN_CONFIRM_FRACTION = 0.8
QUIET_REQUIRED = 12                         # 120초
# 모델
THRESHOLD, RELAX_PER_MIN, MIN_THRESHOLD, CONFIRMATIONS = 0.5, 0.05, 0.3, 2
# 처리 대기
WAIT_SEQ = 90


class Model:
    """ai/models/rf_ens.joblib (ai/export_best_model.py로 만든 것)."""

    def __init__(self, ai_dir, model_path=None):
        import joblib
        ai_dir = Path(ai_dir).resolve()
        # 모델 안에는 "compare_models.AveragedForests"라는 이름만 들어 있음 → 같은 클래스를 둔 phase_model로 연결
        # (ai 폴더의 실험 코드 compare_models.py, train_transitions.py 없이 열림)
        import phase_model
        sys.modules.setdefault("compare_models", phase_model)
        path = Path(model_path) if model_path else ai_dir / "models" / "rf_ens.joblib"
        self.bundle = joblib.load(path)
        self.path = path
        self.columns = self.bundle["columns"]
        self.order = self.bundle["order"]
        self.typical = self.bundle["typical_min"]
        self.typical_short = self.bundle.get("typical_short_min", self.typical)
        self.guard = timedelta(minutes=self.bundle["rinse_guard_min"])

    def proba(self, features_by_name):
        import pandas as pd
        row = pd.DataFrame([[features_by_name[c] for c in self.columns]], columns=self.columns)
        return np.asarray(self.bundle["model"].predict_proba(row)[0])[self.order]


# 판정 방식 선택 (기본값 = 지금까지 방식). 실험(A·B·C)용
#   wash_hold   : "typical" 평소 세탁 시간 전엔 모델로 헹굼 안 넘어감 / "guard" 헹굼 규칙 보호 시간(약 4.5분)만 기다림 (A)
#   spin_memory : True면 헹굼 중 고속 회전(26.8Hz, 모델 탈수 확률 ≥ 0.3일 때)을 기억해 두었다가 탈수로 넘어갈 때 고속탈수로 인정 (B)
#   typical     : "median" 단계별 평소 시간 = 학습 기록 중앙값 / "short" 가장 짧은 기록 (C)
DEFAULT_OPTIONS = {"wash_hold": "typical", "spin_memory": True, "typical": "short"}   # 12/03 비교 후 B+C 채택
MEMORY_WINDOW = timedelta(minutes=8)       # B: 탈수 진입 전 이 시간 안의 고속 회전만 인정
MEMORY_MIN_SPIN_PROBA = 0.3


class Cycle:
    def __init__(self, start, model, emit, options=None):
        self.start, self.model, self.emit = start, model, emit
        self.opt = {**DEFAULT_OPTIONS, **(options or {})}
        self.typical = model.typical_short if self.opt["typical"] == "short" else model.typical
        self.burst_at, self.burst_quiet, self.burst_recent = None, 0, []
        self.state, self.entered = "wash", start
        self.events = {"start": start}
        self.consecutive, self.previous_first = 0, None
        self.rinse_run, self.rinse_base = 0, None
        self.recent_strong, self.quiet = [], 0
        self.ended_by = None
        self.base = None
        self.last_proba = None

    def on_ten(self, t_start, t_end, spin, rinse_history):
        """rinse_history: [(창 시작 시각, 값)] 최근 순서대로 (지금 창 포함)."""
        if self.state == "wash" and t_start >= self.start + self.model.guard:
            value = rinse_history[-1][1]
            history = [v for t, v in rinse_history[:-1] if t >= t_start - RINSE_LOOKBACK]
            if len(history) >= RINSE_LOOKBACK.total_seconds() // 10 * 0.8:
                if self.rinse_run == 0:
                    self.rinse_base = float(np.median(history))
                if value >= RINSE_RATIO * self.rinse_base:
                    self.rinse_run += 1
                    if self.rinse_run >= RINSE_REQUIRED:
                        self.move("rinse", t_end, "헹굼 진입 (수직 40~70Hz 계단)")
                else:
                    self.rinse_run = 0
        if self.state == "rinse" and self.opt["spin_memory"]:
            strong = spin >= SPIN_STRONG_RATIO
            self.burst_recent = (self.burst_recent + [strong])[-SPIN_CONFIRM_N:]
            p = self.last_proba
            if (len(self.burst_recent) == SPIN_CONFIRM_N and np.mean(self.burst_recent) >= SPIN_CONFIRM_FRACTION
                    and p is not None and p[2] >= MEMORY_MIN_SPIN_PROBA):
                if self.burst_at is None:
                    self.emit("note", t_end, "헹굼 중 고속 회전 기억 (탈수로 넘어가면 고속탈수로 인정)")
                self.burst_at, self.burst_quiet = t_end, 0
            elif self.burst_at is not None:
                self.burst_quiet = self.burst_quiet + 1 if not strong else 0
        if self.state in ("spin", "high"):
            strong = spin >= SPIN_STRONG_RATIO
            if self.state == "spin":
                self.recent_strong = (self.recent_strong + [strong])[-SPIN_CONFIRM_N:]
                if len(self.recent_strong) == SPIN_CONFIRM_N and np.mean(self.recent_strong) >= SPIN_CONFIRM_FRACTION:
                    self.move("high", t_end, "고속탈수 확정 (수평 26.8Hz)")
            else:
                self.quiet = self.quiet + 1 if not strong else 0
                if self.quiet >= QUIET_REQUIRED:
                    self.finish(t_end, "고속탈수 후 2분 조용")

    def on_minute(self, first_seq, t_end, proba):
        self.last_proba = proba
        if self.previous_first is not None and first_seq - self.previous_first != 60:
            self.consecutive = 0
        self.previous_first = first_seq
        index = {"wash": 0, "rinse": 1, "spin": 2}.get(self.state)
        if index is None or index >= 2:
            return
        typical = self.typical
        hold = timedelta(minutes=typical["wash"]) if self.opt["wash_hold"] == "typical" else self.model.guard
        if self.state == "wash" and (t_end - self.entered) < hold:
            return   # 세탁 초반은 헹굼 규칙에만 맡김
        overtime = (t_end - self.entered).total_seconds() / 60 - typical[PHASES[index]]
        needed = max(MIN_THRESHOLD, THRESHOLD - RELAX_PER_MIN * max(0.0, overtime))
        nxt = index + 1
        if int(np.argmax(proba)) == nxt and proba[nxt] >= needed:
            self.consecutive += 1
        else:
            self.consecutive = 0
        if self.consecutive >= CONFIRMATIONS:
            self.move(PHASES[nxt], t_end, f"{STATE_NAMES[PHASES[nxt]]} 진입 (모델)")

    def move(self, state, t, text):
        self.state, self.entered, self.consecutive = state, t, 0
        self.events.setdefault(state, t)
        self.emit(state, t, text)
        if state == "spin" and self.burst_at is not None and t - self.burst_at <= MEMORY_WINDOW:
            self.move("high", t, f"고속탈수 인정 ({self.burst_at:%H:%M:%S}에 기억한 고속 회전)")
            self.quiet = self.burst_quiet
            if self.quiet >= QUIET_REQUIRED:
                self.finish(t, "고속탈수 후 2분 조용 (기억한 고속 회전 기준)")

    def finish(self, t, reason):
        self.state, self.ended_by = "end", reason
        self.events["end"] = t
        self.emit("end", t, f"종료 ({reason})")


class DeviceJudge:
    def __init__(self, name, model, on_event, start_mode="shock", shock_ratio=8.0, options=None):
        self.name, self.model, self.on_event = name, model, on_event
        self.options = options
        self.start_mode, self.shock_ratio = start_mode, float(shock_ratio)
        self.pending = []                     # (끝 seq, 종류 순서, 번호, 기록)
        self.counter = 0
        self.boot = None
        self.newest_seq, self.last_min_end = 0, None
        self.processed_seq = 0
        self.secs = deque()                   # (t, rms, peak)
        self.rms5 = deque(maxlen=5)
        self.idle_rms5 = deque()              # (t, 값)
        self.rinse = deque()                  # (창 시작, 값)
        self.cycle, self.done = None, []
        self.run, self.run_start, self.cooldown = 0, None, None
        self.shock_at, self.shock_value = None, None
        self.last = {}                        # 상태 표시용
        self.cycle_id = 0

    # ------------------------------------------------ 입력
    def add(self, boot, records):
        """records: 같은 부팅의 기록들
           ("sec", seq, t, rms, peak) / ("ten", first_seq, t_start, fs, spin, rinse) / ("min", first_seq, t_start, fs, [21개])"""
        if self.boot is not None and boot != self.boot:
            self.flush()                      # 앞 부팅 것을 다 처리하고 새로 셈
            self.newest_seq, self.last_min_end, self.processed_seq = 0, None, 0
        self.boot = boot
        for r in records:
            kind, seq = r[0], r[1]
            end = seq if kind == "sec" else seq + (9 if kind == "ten" else 59)
            if kind != "min" and end <= self.processed_seq:
                continue                      # 이미 지나간 것 (늦게 온 재전송). 1분 기록은 늦어도 처리
            self.counter += 1
            heapq.heappush(self.pending, (end, {"sec": 0, "ten": 1, "min": 2}[kind], self.counter, r))
            self.newest_seq = max(self.newest_seq, end)
            if kind == "min":
                self.last_min_end = max(self.last_min_end or 0, end)
        upto = self.newest_seq - WAIT_SEQ
        if self.last_min_end is not None:
            upto = max(upto, self.last_min_end + 59)
        self._process(upto)

    def flush(self):
        self._process(float("inf"))

    def _process(self, upto):
        while self.pending and self.pending[0][0] <= upto:
            end, _, _, r = heapq.heappop(self.pending)
            if r[0] != "min":
                self.processed_seq = max(self.processed_seq, end)
            getattr(self, "_on_" + r[0])(r)

    # ------------------------------------------------ 처리
    def _emit(self, state, t, text):
        self.on_event(self.name, state, t, text, self.cycle_id)

    def _on_sec(self, r):
        _, seq, t, rms, peak = r
        self.secs.append((t, rms, peak))
        while self.secs and self.secs[0][0] < t - QUIET_WINDOW - timedelta(minutes=1):
            self.secs.popleft()
        self.rms5.append(rms)
        rms5 = sum(self.rms5) / len(self.rms5) if len(self.rms5) == 5 else None
        self.last.update(time=t, rms=rms, peak=peak, rms5=rms5)
        if self.cycle is None and self.start_mode != "none":
            self._check_start(t, rms5, peak)
        elif self.cycle is None and rms5 is not None:
            self.idle_rms5.append((t, rms5))
        if seq % 10 == 0 and self.cycle is not None:
            self._check_fallback(t)
        self._close_if_ended(t)

    def _check_start(self, t, rms5, peak):
        if rms5 is not None:
            self.idle_rms5.append((t, rms5))
            while self.idle_rms5 and self.idle_rms5[0][0] < t - BASELINE_WINDOW:
                self.idle_rms5.popleft()
        if self.cooldown is not None and t < self.cooldown:
            return
        if self.start_mode == "shock":
            history = [p for ts, _, p in self.secs if t - SHOCK_LAG - SHOCK_BASELINE <= ts < t - SHOCK_LAG]
            if len(history) >= 60:
                level = float(np.median(history))
                ratio = peak / level if level > 0 else 0.0
                self.last["shock_ratio"] = ratio
                if ratio >= self.shock_ratio and self.shock_at is None:
                    self.shock_at, self.shock_value = t, ratio
            if self.shock_at is not None and t - self.shock_at > SHOCK_CONFIRM:
                self.shock_at, self.run = None, 0
            if self.shock_at is None:
                return
        history = [v for ts, v in self.idle_rms5 if ts < t - SHOCK_LAG]
        if len(history) < MIN_BASELINE_S or rms5 is None:
            return
        base = float(np.quantile(history, BASELINE_QUANTILE))
        self.last["base"] = base
        if rms5 >= START_RATIO * base:
            if self.run == 0:
                self.run_start = t
            self.run += 1
            if self.run >= START_HOLD_S:
                self.cycle_id += 1
                if self.start_mode == "shock":
                    start = self.shock_at
                    text = (f"시작 (충격 {self.shock_value:.0f}배 → "
                            f"{(self.run_start - self.shock_at).total_seconds():.0f}초 뒤 동작 확인)")
                else:
                    start, text = self.run_start, f"시작 (rms 규칙, 기준선 {base:.2f})"
                self.shock_at = None
                self.cycle = Cycle(start, self.model, self._emit, self.options)
                self.cycle.base = base
                self._emit("start", start, text)
        else:
            self.run = 0

    def force_start(self, t, text="시작 (수동)"):
        if self.cycle is None:
            self.cycle_id += 1
            self.cycle = Cycle(t, self.model, self._emit, self.options)
            vals = [v for _, v in self.idle_rms5]
            self.cycle.base = float(np.quantile(vals, BASELINE_QUANTILE)) if len(vals) >= MIN_BASELINE_S else None
            self._emit("start", t, text)

    def _check_fallback(self, t):
        c = self.cycle
        if c.state == "end":
            return
        if t - c.start >= MAX_CYCLE:
            c.finish(t, "시작 후 2시간")
            return
        if t - c.start < QUIET_WINDOW or c.base is None:
            return
        window = [r for ts, r, _ in self.secs if ts >= t - QUIET_WINDOW]
        if len(window) > 0.8 * QUIET_WINDOW.total_seconds():
            r5 = np.convolve(window, np.ones(5) / 5, mode="valid")
            if np.mean(r5 < START_RATIO * c.base) >= QUIET_FRACTION:
                c.finish(t, "30분 중 90% 조용")

    def _on_ten(self, r):
        _, seq, t_start, fs, spin, rinse = r
        t_end = t_start + timedelta(seconds=10)
        self.rinse.append((t_start, rinse))
        while self.rinse and self.rinse[0][0] < t_start - timedelta(minutes=10):
            self.rinse.popleft()
        self.last.update(spin=spin, rinse=rinse, fs=fs)
        if self.cycle is not None and self.cycle.state != "end":
            self.cycle.on_ten(t_start, t_end, spin, list(self.rinse))
        self._close_if_ended(t_end)

    def _on_min(self, r):
        _, seq, t_start, fs, values = r
        t_end = t_start + timedelta(seconds=60)
        if self.cycle is None or self.cycle.state == "end":
            return
        if t_start < self.cycle.start - timedelta(seconds=30):
            return
        import fw_features as F
        features = dict(zip(F.MINUTE_COLUMNS, values))
        if any(not math.isfinite(v) for v in values):
            return
        proba = self.model.proba(features)
        self.last["proba"] = [round(float(p), 3) for p in proba]
        self.cycle.on_minute(seq, t_end, proba)
        self._close_if_ended(t_end)

    def _close_if_ended(self, t):
        if self.cycle is not None and self.cycle.state == "end":
            self.done.append(self.cycle)
            self.done = self.done[-20:]
            self.cycle, self.cooldown, self.run = None, t + REFRACTORY, 0

    # ------------------------------------------------ 표시
    def status(self):
        c = self.cycle
        return {
            "state": c.state if c else "idle",
            "state_name": STATE_NAMES[c.state if c else "idle"],
            "cycle_start": c.start.isoformat(timespec="seconds") if c else None,
            "cycle_events": {k: v.isoformat(timespec="seconds") for k, v in c.events.items()} if c else {},
            "proba": (c.last_proba.round(3).tolist() if c is not None and c.last_proba is not None else None),
            "shock_pending": self.shock_at.isoformat(timespec="seconds") if self.shock_at else None,
            "last": {k: (v.isoformat(timespec="seconds") if isinstance(v, datetime) else
                         (round(v, 4) if isinstance(v, float) else v)) for k, v in self.last.items()},
            "done": [{"start": d.start.isoformat(timespec="seconds"),
                      "end": d.events.get("end").isoformat(timespec="seconds") if d.events.get("end") else None,
                      "ended_by": d.ended_by,
                      "events": {k: v.isoformat(timespec="seconds") for k, v in d.events.items()}} for d in self.done[-5:]],
        }
