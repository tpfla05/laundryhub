# iot — 센서 펌웨어 + 수집 서버

런드리허브의 IoT 부분입니다. 세탁기에 붙인 ESP32 + ADXL345가 진동 원본(약 194Hz, x·y·z)을 서버로 보내고,
서버는 이를 날짜별로 저장합니다. 저장한 원본은 분석해서 종료 판정 규칙·남은 시간 예측을 만드는 데 씁니다.

## 구성

| 경로 | 역할 |
|---|---|
| `feature_sensor/` | 특징값 + 원본 펌웨어 (`fs-1.1`). 1초·10초·1분 특징값을 계산해 `/feat`로 30초마다 보내고, 원본도 그대로 보냄 (실기기 검증·데이터 모으기용) → [README](feature_sensor/README.md) |
| `feature_only/` | 특징값만 보내는 펌웨어 (`fs-1.1-feat`). feature_sensor에서 원본 전송만 뺀 시연용 판 → [README](feature_only/README.md) |
| `raw_data_collect/` | 원본 상시 수집 펌웨어 (`rc-1.2`). 판정과 상관없이 원본을 항상 전송, 시작·탈수·종료는 이벤트로만 기록 → [README](raw_data_collect/README.md) |
| `laundry_sensor/` | 판정 기반 펌웨어 (`lh` 계열). 세탁기가 동작할 때만 원본 전송, 대기 중엔 생존 신호만 → [README](laundry_sensor/README.md) |
| `server.py` | 수집·판정 서버 (`v9`). `/feat`(특징값), `/raw`(원본), `/heartbeat`(생존 신호), `/`(현황 페이지), `/status`, `/latest` |
| `realtime.py` | 서버의 실시간 판정 부분 — 특징값 저장, 판정, 원본으로 펌웨어 계산 검증, 현황 페이지, 백엔드 전송 |
| `backend_link.py` | 백엔드 전송 — 판정 사건(백엔드가 꺼져 있으면 살아날 때까지 다시 보냄), 센서 생존 신호 |
| `phase_model.py` | 판정 모델(rf_ens) 클래스. `ai/models/rf_ens.joblib`을 열 때 필요 (ai의 실험 코드 없이 열림) |
| `judge.py` | 판정 엔진 (시작·헹굼·탈수·고속탈수·종료). 모델은 `../ai/models/rf_ens.joblib` |
| `fw_features.py` | 펌웨어 특징값 계산의 파이썬 기준 구현 (펌웨어 `featmath.cpp`와 같은 정의) |
| `tools/featmath_test/` | 펌웨어 계산(`featmath.cpp`)을 PC에서 컴파일해 파이썬 값과 비교하는 시험 |
| `server_config.example.py` | 서버 설정 예시 → `server_config.py`로 복사해서 사용 |
| `raw_to_csv.py` | 저장된 원본(`.bin`) → 사이클별 분석용 CSV 변환 |
| `tools/clean_by_labels.py` | 라벨 CSV 기준으로 사이클 구간을 잘라 정제 |

비밀값이 들어가는 `secrets.h`(펌웨어), `server_config.py`(서버)와 수집 데이터 `data/`는 깃에 올리지 않습니다 (`.gitignore`).

## 동작 흐름

```
ADXL345 ─ ESP32 ──(HTTPS POST /raw, 5분마다 묶어서)──▶ ngrok ──▶ server.py ──▶ data/<날짜>/
               └─(POST /heartbeat, 30분마다)────────▶
```

- ESP32는 1초마다 원본 200샘플을 만들어 **플래시 링버퍼**(약 30분치)에 기록합니다. 네트워크가 끊겨도 링버퍼 범위 안에서는 나중에 다시 보냅니다.
- 생존 신호에는 상태값, 전송 실패 기록, 지난 구간의 1초 rms가 실려 옵니다.
- 전송 형식(`"LHR1"` 머리 + 이벤트 + 1224바이트 묶음, 묶음마다 CRC32)은 각 펌웨어 README의 "전송 형식"에 있습니다. 펌웨어와 서버를 같이 고쳐야 합니다.

## 펌웨어 올리기

1. 사용할 펌웨어 폴더의 `secrets.example.h`를 같은 폴더에 `secrets.h`로 복사하고 값을 채웁니다.
   - `DEVICE_NAME`(washer-1 ~ washer-4), `SERVER_BASE`(ngrok 주소, 끝에 `/` 없이), `WIFI_SSID`, `WIFI_PASS`, `TOKEN`
2. Arduino IDE에서 `.ino`를 엽니다 (`secrets.h`, `partitions.csv`가 같은 폴더에 있어야 함).
3. 보드 **NodeMCU-32S**(또는 ESP32 Dev Module), Flash Size **4MB**, 코어 ESP32 Arduino 3.3.x.
4. 배선: ADXL345 SDA→21, SCL→22, **INT1→33**.
5. 시리얼 모니터(115200)에서 부팅 메시지에 `링버퍼 ... 묶음`이 나오면 정상입니다. `rawbuf 파티션 없음`이면 `partitions.csv`가 적용되지 않은 것입니다.

판정 규칙·설정값은 각 폴더의 `config.h`, 시리얼 명령은 각 README를 보세요.

## 실시간 판정 (server.py v9 + feature_sensor fs-1.0)

```
ADXL345 ─ ESP32(fs-1.1) ──POST /feat (특징값, 30초마다)──▶ ngrok ──▶ server.py ──판정 사건──▶ 백엔드 (설정 시)
                        └─POST /raw (원본, 검증·보관용)─────────▶           └─ 현황 페이지 GET /
```

- 서버를 켜면 `../ai/models/rf_ens.joblib`(ai/export_best_model.py로 만든 것)을 불러옵니다. 못 불러오면 판정 없이 수집만 합니다.
  - 모델은 scikit-learn 버전이 같아야 안전합니다. 서버 PC의 `ai` 폴더에서 `python export_best_model.py`를 한 번 실행해 다시 만드세요.
- 판정 입력은 펌웨어 특징값(`JUDGE_SOURCE = "fw"`). 원본이 오면 서버가 같은 값을 다시 계산해 비교하고 `data/<날짜>/<기기>_featcheck.csv`에 남깁니다. 펌웨어 계산이 이상하면 `JUDGE_SOURCE = "raw"`로 바꿔 원본 기준으로 판정할 수 있습니다.
- 현황 페이지: `http://localhost:8000/` (ngrok 주소로도 열림). 센서별 현재 단계, 사이클 기록, 단계 확률, 펌웨어 계산 검증, 판정 기록.
- 판정 기록: `data/<날짜>/<기기>_judge.csv`, 특징값: `<기기>_feat_sec.csv`, `_feat_ten.csv`, `_feat_min.csv`
- 백엔드 전송: `server_config.py`에 `BACKEND_URL`, `BACKEND_TOKEN`(백엔드 `.env`의 `IOT_TOKEN`)을 넣으면 사건을 `POST /api/iot/observations`로 보냅니다 (`start`, `rinse`, `spin`, `high`, `end`). 백엔드는 `high`(고속탈수) 시각에 `HIGH_SPIN_REMAINING_SECONDS`(기본 360초)를 더해 예상 종료시간을 갱신합니다. 세탁 완료는 `end`를 받으면 처리합니다.
- 센서 생존 신호(30분마다)와 최근 측정한 특징값(30초마다)을 받을 때 `POST /api/iot/heartbeat`도 보냅니다. `JUDGE = False`여도 보냅니다. 센서 이름(`DEVICE_NAME`)이 그대로 백엔드 세탁기 이름이 되므로, 붙인 세탁기 번호에 맞춥니다.
- 판정 규칙은 `judge.py` 맨 위 설명

## 서버 실행

1. `server_config.example.py`를 `server_config.py`로 복사하고 `TOKEN`, `PUBLIC_URL`(ngrok 주소), 필요하면 `PORT`를 채웁니다. `TOKEN`은 펌웨어 `secrets.h`의 값과 같아야 합니다.
2. 창 1: `python server.py` / 창 2: `ngrok http 8000 --url=<고정 도메인>`
3. 확인: `curl http://localhost:8000/latest`

같은 서버에서 팀원 ngrok용으로 하나 더 띄울 때는 다른 폴더에 복사해서 그 폴더의 `server_config.py`에서 `PORT`·`PUBLIC_URL`을 바꿉니다 (data 폴더가 섞이지 않게).

### 저장 위치 (`server.py`를 실행한 폴더 기준, 날짜 = 서버가 받은 시각)

```
data/<YYYY-MM-DD>/
  <기기>_raw.bin         그날 받은 원본 전부 (묶음 = boot_id 4바이트 + 펌웨어 묶음 1224바이트)
                         재전송 때문에 순서가 섞일 수 있음 → 분석할 때 (boot_id, seq)로 정렬
  <기기>_cycles.csv      사이클 이벤트 START / SPIN / END
  <기기>_eventlog.csv    그 밖의 이벤트 (BOOT 등)
  <기기>_timesync.csv    ESP 시각 → PC 시각 계산용
  <기기>_heartbeat.csv   생존 신호 (전송 실패 기록 포함)
  <기기>_rms_1s.csv      1초 rms (대기 구간 포함)
```

## 분석용 CSV로 변환

```
python raw_to_csv.py                         data 아래 전부
python raw_to_csv.py 2026-11-18              그날만
python raw_to_csv.py 2026-11-18 washer-1     그날 그 기기만
python raw_to_csv.py --data D:/수집/data      data 폴더 위치 지정
python raw_to_csv.py --force                 이미 만든 CSV도 다시 만들기
```

- 사이클 구간: START 약 2분 전 ~ END 약 2분 뒤 (같은 boot_id 안에서, 자정을 넘겨도 이어 붙임)
- 결과: `data/<START 날짜>/cycles/<기기>_<HHMMSS>_raw.csv`, `_events.csv`, 날짜 폴더의 `변환목록.csv`
- `raw.csv` 열: `pc_time, boot_id, seq, i, esp_ms, x, y, z` (x·y·z는 원본 정수, 1 = 0.0039g)
- 예전 서버(v6·v6.1)의 사이클 폴더 형식도 읽습니다.

## 라벨 기준 정제

```
python tools/clean_by_labels.py labels_20261102_1907.csv 2026-11-02
python tools/clean_by_labels.py labels.csv 2026-11-02 --margin 2 --out data/2026-11-02/정제
```

라벨 CSV의 start~end를 한 사이클로 보고, `raw_to_csv.py`가 만든 raw.csv에서 앞뒤 여유를 두고 잘라 저장합니다 (먼저 `raw_to_csv.py`를 실행해 두어야 함). pandas가 필요합니다.

## 알아둘 것

- 샘플링은 200Hz 설정이지만 **실제로는 약 194Hz**입니다. 주파수 계산은 묶음 간격으로 보정한 값을 써야 합니다.
- ngrok 무료 플랜은 월 요청 수·데이터량 제한이 있습니다.
