# LaundryHub 백엔드

Python 3.13, FastAPI, SQLAlchemy, PyMySQL을 사용합니다.
MySQL 연결, 캠퍼스 위치 인증, 세탁실 현황, 센서 수신, 모델 추론, 사이클 관리, 종료 Web Push를 제공합니다.

## 현재 구현 범위

백엔드 안의 `센서 입력 API → 특징 추출/모델 추론 → MySQL → 현황 API/종료 푸시`를 구현했습니다.
`frontend/`와 `iot/`는 변경하지 않습니다. 기존 IoT 수집 서버는 CSV/원본 파일을 저장하며 이 백엔드 API로 자동 전달하지 않습니다. 실제 데이터 전달 연결은 별도 통합 작업입니다. 실제 모델 파일과 발송 설정도 필요하며, 학습 정확도와 브라우저 도착 시간은 현장에서 측정해야 합니다.

## 매번 실행할 명령

MySQL이 켜져 있고 처음 설정을 마쳤다면, 프로젝트 루트에서 실행합니다.

```powershell
.\backend\start.cmd
```

이 명령은 로컬 `laundryhub_dev`에 테이블과 테스트 세탁기 4대를 준비하고 FastAPI를 `http://127.0.0.1:8000`에 띄웁니다. 기존 개발 데이터는 보존합니다. `backend` 폴더 안에서는 `.\start.cmd`로 실행합니다. 종료는 `Ctrl+C`입니다.

## 처음 한 번 · 패키지 설치

PowerShell에서 실행합니다. 가상환경을 활성화할 필요 없이 해당 Python을 직접 사용합니다.

```powershell
cd D:\project\laundryhub\backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`.venv`가 이미 준비되어 있다면 생성 명령은 생략하셔도 됩니다.

## 처음 한 번 · DB 접속 정보 입력

```powershell
Copy-Item .env.example .env
```

이미 `.env`가 있으면 복사하지 말고 기존 파일을 수정합니다.
`.env`의 `DB_USER`, `DB_PASSWORD`에 Workbench에서 사용하는 로컬 MySQL 접속 정보를 입력합니다.
포트를 변경해 사용하신다면 `DB_PORT`도 맞춥니다. 기본 DB 이름은 `laundryhub`입니다.
비밀번호에 `#`, 공백 등이 들어가면 따옴표 안에 입력합니다.
환경변수가 설정되어 있으면 `.env`보다 환경변수를 우선 사용합니다.

`.env`와 `.venv`는 Git에서 제외됩니다. 실제 비밀번호는 코드나 `.env.example`에 적지 않습니다.
현재 예시는 로컬 접속 확인용 `root` 계정이며, 애플리케이션용 계정을 만들면 `DB_USER`를 변경합니다.

## 위치 인증

프론트 실시간 모드에서 **위치 인증 시작**을 누르고 브라우저 위치 권한을 허용합니다. 브라우저가 전송한 `latitude`, `longitude`, `accuracy`로 허용 범위를 판정합니다. 정확도 오차가 100m를 넘거나 오차 범위가 허용 반경을 벗어나면 `403`을 반환합니다. 통과하면 12시간짜리 토큰을 발급하고 DB에는 토큰 해시와 만료 시각을 저장합니다. 좌표는 판정에만 사용합니다.

로컬 실행 명령은 안성캠퍼스 일대에 중심 좌표 `37.011667, 127.264072`, 반경 `300m`의 시험 범위를 사용합니다. 현장 확인 후 `.env`의 `CAMPUS_LATITUDE`, `CAMPUS_LONGITUDE`, `CAMPUS_RADIUS_M` 세 값을 함께 설정하면 범위를 바꿀 수 있습니다. `uvicorn app.main:app`으로 직접 실행할 때는 위치 인증을 위해 세 값을 명시합니다. [한경국립대학교 안성캠퍼스 안내](https://www.hknu.ac.kr/kor/694/subview.do)

## API 확인

| 주소 | 확인 내용 | 정상 결과 |
| --- | --- | --- |
| http://127.0.0.1:8000/health | 서버 실행 | `{"status":"ok"}` |
| http://127.0.0.1:8000/health/db | MySQL 연결 및 `SELECT 1` 실행 | `{"status":"ok","database":"connected"}` |
| http://127.0.0.1:8000/docs | API 문서 및 호출 | Swagger UI |
| http://127.0.0.1:8000/api/auth/location | 위치 확인 후 토큰 발급 (`POST`) | `token`, `expiresAt` |
| http://127.0.0.1:8000/api/rooms/narae-male | Bearer 토큰으로 세탁실 현황 조회 | `roomId`, `updatedAt`, `reportUrl`, `machines` |

DB 비밀번호가 비어 있거나 MySQL에 연결할 수 없으면 `/health/db`는 HTTP 503을 반환합니다.
DB 연결이 안 되어도 `/health`와 `/docs`로 서버 실행 여부를 확인할 수 있습니다.
DB 연결 확인은 조회만 수행하며 기존 테이블을 생성하거나 변경하지 않습니다.

현황 API만 따로 확인할 때는 서버를 켜 두고, 다른 PowerShell 창의 `backend` 폴더에서 1시간짜리 개발 토큰을 발급합니다.

```powershell
$seed = .\.venv\Scripts\python.exe -m app.dev_setup | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw "테스트 토큰을 발급하지 못했습니다." }
$headers = @{ Authorization = "Bearer $($seed.token)" }
Invoke-RestMethod http://127.0.0.1:8000/api/rooms/narae-male -Headers $headers
```

Swagger에서 확인할 때는 **Authorize**에 `$seed.token`의 값을 입력합니다. 토큰 없이 호출하거나 만료된 토큰을 보내면 `401`, 설정된 세탁실이 DB에 없으면 `404`, DB에 연결할 수 없으면 `503`입니다.

## 현재 구성

- `app/main.py`: FastAPI 앱과 상태 확인 API
- `app/config.py`: `.env` 기반 설정
- `app/database.py`: MySQL 연결 엔진
- `app/location_auth.py`: 캠퍼스 범위 판정과 위치 인증 API
- `app/tokens.py`: 익명 Bearer 토큰 발급과 해시
- `app/rooms.py`: Bearer 인증과 세탁실 현황 조회
- `app/dev_setup.py`: 로컬 테스트 데이터와 토큰 준비
- `start.cmd`: 로컬 개발 백엔드 실행
- `sql/schema.sql`: Workbench에서 실행하는 테이블 생성문

## 센서·모델·푸시 연결

추가 패키지가 있으므로 기존 가상환경에서도 `pip install -r requirements.txt`를 한 번 실행합니다. 아래 명령은 `backend` 폴더 기준입니다.

### 1. DB 준비

개발 실행은 기존처럼 `start.cmd`를 사용합니다. `laundryhub_dev`에 기존 데이터와 함께 누락된 런타임 테이블을 추가합니다.
운영 DB에는 `.env`의 `DB_NAME`과 `NARAE_MALE_ROOM_ID`를 지정하고 다음 명령을 한 번 실행합니다.

```powershell
.\.venv\Scripts\python.exe -m app.schema
```

기존 테이블과 행을 보존하며 `device_runtime`, `iot_receipt`, `sensor_block`, `notification_delivery`를 추가합니다. 기존 SQL 파일로 기본 테이블만 만들었다면 이 명령도 필요합니다. 운영 기기 등록은 실제 `device.room_id`, `machine_number`, 배치 좌표를 사용합니다. 개발용 시드나 토큰을 운영에 복사하지 않습니다.

### 2. 학습 결과 내보내기

현재 AI 실험 코드는 평가만 하고 모델을 저장하지 않았으므로, 같은 특징을 사용하는 내보내기 명령을 추가했습니다.

```powershell
.\.venv\Scripts\python.exe -m app.export_model "D:\path\to\labelled-data"
```

각 기록은 `<이름>.csv`(또는 `.csv.gz`)와 `<이름>_events.csv` 한 쌍입니다. 진동 열은 `pc_time,x,y,z`, 이벤트 열은 `event,time`이며 이벤트는 `start,rinse,spin,end`가 하나씩 필요합니다. 전체 기록은 최소 두 건입니다. 수집 서버의 자동 이벤트 CSV는 정답 라벨 CSV와 형식이 다르므로 직접 정답으로 사용하지 않습니다.

출력은 `backend/models/phases.joblib`입니다. 이미 학습한 모델은 `app/export_model.py`와 동일한 번들 형식으로 저장하거나 이 명령으로 내보냅니다. 경로가 다르면 `MODEL_PATH`를 지정하고 서버를 재시작합니다.

- 학습과 추론 모두 축별 표준편차, 벡터 크기의 표준편차/IQR, 6개 주파수 대역 비율을 사용합니다. 원본 정수 단위도 동일해야 합니다.
- 기본 60초 구간, 다음 단계 확률 0.5 이상을 2개 연속 구간에서 확인하면 `wash → rinse → spin → end`로 전진합니다. 데이터 공백은 연속 확인을 끊습니다.
- 시작은 펌웨어 START 이벤트로 확정합니다. 펌웨어 SPIN/END 이벤트도 실제 관측 이벤트로 반영합니다. 외부 분석기가 관측 API로 `rinse` 이벤트를 보내면 모델 없이도 헹굼 단계를 반영합니다.
- 잔여 시간은 학습 라벨의 단계별 남은 시간 중앙값으로 보정합니다. 예상 시각 경과만으로 종료시키지 않습니다. 실측 오차 보장은 별도 현장 검증 대상입니다.
- 모델이 없으면 원본/펌웨어 이벤트는 수신하지만 AI 단계와 예상 시간을 만들어 내지 않습니다. `/health/ready`의 `model`은 `false`입니다.
- 모델은 로컬 관리자가 제공한 신뢰할 수 있는 파일만 사용합니다. 학습·실행 scikit-learn 버전은 같아야 하며 번들에서 검사합니다. [scikit-learn 모델 저장 안내](https://scikit-learn.org/stable/model_persistence)

### 3. 센서 입력 API 연결 계약

백엔드 `.env`의 `IOT_TOKEN`에 충분히 긴 무작위 문자열을 설정합니다. 입력을 전달하는 쪽은 동일한 값을 `X-Token` 헤더로 보내야 합니다.

백엔드가 받는 형식은 `POST /api/iot/raw`의 LHR1 원본 바이너리, `POST /api/iot/heartbeat`의 생존 신호 JSON, `POST /api/iot/observations`의 관측/특징 JSON입니다. 자세한 계약은 아래 표와 `/docs`에 있습니다. 기존 IoT의 `/raw`, `/heartbeat` 저장 동작만으로는 이 API에 데이터가 들어오지 않습니다. 데이터 전달 방식·URL·재시도 정책은 IoT 담당자와 합의해야 합니다. 기존 `/data` 요약값만으로는 원본 축 기반 단계 모델의 특징을 만들 수 없습니다.

기존 IoT 수집 서버와 이 백엔드는 모두 기본 포트가 `8000`이므로 같은 PC에서 함께 실행할 때 백엔드 실행 포트를 다르게 지정합니다. 기존 수집 서버 파일이나 설정을 변경하지 않고, 예를 들어 프로젝트 루트에서 `.\backend\start.cmd --port 3000`으로 실행할 수 있습니다.

기기 이름 `washer-1`은 설정된 세탁실의 `machine_number=1`에 매핑합니다. 앱 응답은 `washer-01`입니다. 현재 대상은 나래관 남자 세탁실 한 곳입니다.

### 4. 종료 푸시 설정

```powershell
.\.venv\Scripts\python.exe -m app.generate_keys
```

출력된 `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`를 같은 쌍으로 `.env`에 저장하고, `VAPID_SUBJECT`를 실제 운영 연락처 `mailto:운영자이메일` 또는 운영 HTTPS 도메인으로 설정합니다. 이는 푸시 서비스에 등록하는 서버 연락처이며 이용자에게 이메일을 보내는 기능이 아닙니다. 키는 한 번 생성한 뒤 유지합니다. 키를 바꾸면 기존 브라우저 구독은 다시 등록해야 합니다. 키 쌍이나 연락처가 잘못되면 `/health/ready`의 `push`는 `false`이고 구독 등록은 `503`입니다.

FastAPI 시작 시 발송 워커가 함께 실행됩니다. 발송할 때마다 DB의 완료된 사이클과 대기 신청을 확인하고, 브라우저 구독별 발송 기록을 남깁니다. 타임아웃/일시 오류와 워커 중단 복구를 포함해 기본 최대 5번 발송을 시도하며, `404/410`은 해당 발송을 실패로 종료합니다. 재시작 후에도 기록이 남습니다. 전송 성공 직후 프로세스가 중단되면 재전송될 수 있으므로 푸시 `tag`를 사이클별로 고정해 같은 알림을 교체합니다. 브라우저 수신까지의 정확히 한 번 전송을 보장하지는 않습니다. [사용 라이브러리](https://github.com/web-push-libs/pywebpush)

브라우저는 HTTPS 또는 localhost에서 알림 권한을 허용한 후 실행 중인 세탁기에 알림을 신청합니다. 백엔드는 서버 Push를 발송합니다. 기존 프론트에도 폴링 기반 로컬 알림이 있으므로 앱이 열려 있으면 서버 푸시와 중복 표시될 수 있습니다. 이 백엔드 변경은 해당 프론트 동작을 수정하지 않습니다.

같은 브라우저가 위치 인증 후 기존 endpoint를 새 토큰으로 다시 등록하면, 해당 endpoint의 대기 신청도 새 인증으로 이어받습니다. 다른 endpoint의 신청은 이전 사용자에게 유지하고, 새 사용자에게 같은 사이클의 신청이 있으면 합칩니다. 발송 기록 ID·성공 상태·재시도 횟수·발송 중 임대 시각은 유지합니다. 종료 전에 만들어진 발송 기록은 실제 사이클 종료까지 발송하지 않습니다. 이전 신청이 이미 취소되었거나 최종 처리되었다면 되살리지 않습니다. 이어받은 신청은 `GET /api/notifications/requests`로 확인할 수 있으며, 프론트의 로컬 신청 목록을 자동 동기화하는 기능은 별도입니다.

전달 자료 `LaundryHub_Notification_Backend`의 API와 수동 발송 검증 방식은 기존 구조에 맞춰 통합했습니다. SQLite 저장소, `.venv` 안의 PEM 키, 별도의 인증 없는 API는 사용하지 않습니다. 기존 MySQL 테이블과 `.env` VAPID 설정을 사용하며, 이 변경을 위한 스키마 변경은 없습니다.

#### 특정 브라우저에 수동 테스트 알림 보내기

브라우저에서 구독을 등록한 뒤 `POST /api/push/subscriptions` 응답의 `subscriptionId`를 사용합니다. 브라우저 개발자 도구의 Network에서 응답을 확인할 수 있습니다. 또는 해당 개발 DB에서 `SELECT subscription_id, user_id, created_at FROM push_subscription ORDER BY subscription_id DESC;`로 ID를 조회합니다. endpoint와 암호화 키는 공유하지 않습니다.

아래는 `backend` 폴더 기준이며, `123`을 확인한 ID로 바꿉니다.

```powershell
# 구독 존재 여부와 설정 확인만 수행합니다. 기본값은 미발송입니다.
.\.venv\Scripts\python.exe -m app.test_push --subscription-id 123
# --send를 명시해야 해당 구독에 테스트 알림을 한 번 발송합니다.
.\.venv\Scripts\python.exe -m app.test_push --subscription-id 123 --send
```

서버를 `start.cmd`로 실행했다면 개발 DB 이름은 `laundryhub_dev`입니다. 별도 터미널의 수동 명령도 같은 DB를 사용하도록 `$env:DB_NAME = 'laundryhub_dev'`를 설정한 뒤 실행합니다. 운영 DB를 시험하려는 경우에는 해당 환경의 DB 설정을 사용합니다.

수동 명령은 실제 세탁 종료와 구분되는 테스트 문구와 `laundryhub-test-<구독ID>` 태그를 사용합니다. 실제 알림 신청·발송 기록을 변경하지 않습니다. `Push accepted by the push service`는 외부 푸시 서비스의 접수 결과이며, 기기 수신 성공은 대상 브라우저에서 별도로 확인합니다. 존재하지 않는 ID, 설정 누락, DB 연결 오류, 전송 실패는 실패 종료하며 endpoint·개인키를 출력하지 않습니다.

#### 프론트부터 실제 종료 알림까지 확인하기

1. VAPID 세 값과 `IOT_TOKEN`을 설정하고 `.\backend\start.cmd --port 3000`으로 실행합니다. 키는 기존 구독과 같은 키를 유지합니다.
2. 프론트 Live 모드에서 위치 인증 후 알림 권한을 허용하고, 센서가 정상 연결된 실행 중 세탁기에 종료 알림을 신청합니다.
3. Network에서 구독 등록과 알림 신청이 성공했는지, 신청 응답의 `cycleId`가 현황 API의 실행 사이클과 같은지 확인합니다.
4. 먼저 수동 테스트 명령으로 대상 기기의 수신을 확인합니다. 실제 종료 연동 검증에서는 센서의 정상 `end` 관측 또는 모델의 종료 확정으로 사이클이 완료된 후 서버 알림이 도착하는지 확인합니다. 예상 시간 경과나 통신 끊김은 종료 조건이 아닙니다.
5. 별도 사이클에서 신청 취소 후 미발송을 확인합니다. 재인증 검증 시에는 같은 endpoint를 새 토큰으로 다시 등록한 뒤 신청 목록과 취소·수신을 확인합니다.

### 5. 실행 및 준비 상태

```powershell
# 프로젝트 루트: 기존 프론트의 기본 프록시 포트(3000)에 맞춰 백엔드 실행
.\backend\start.cmd --port 3000
```

기존 프론트 기본 API 프록시는 `http://127.0.0.1:3000`입니다. 위처럼 백엔드 포트를 맞추면 프론트 파일 수정 없이 연결할 수 있습니다. 백엔드를 기본 `8000`으로 실행하는 경우에는 프론트 실행 프로세스의 `LAUNDRYHUB_BACKEND_URL` 환경변수를 맞춥니다. `/health/ready`가 `200`이고 모든 `checks`가 `true`인지 확인합니다. 설정이나 모델이 빠지면 `503`과 실패한 항목을 반환합니다. 이는 구성/로컬 파일 준비 확인이며 실제 IoT 입력 수신이나 외부 푸시 서비스 도착 확인을 대체하지 않습니다.

센서가 180초 이상 응답하지 않거나 `sensor_ok=false`이면 현황은 `offline`이고 단계·예상 시간은 숨깁니다. 통신 끊김은 종료로 판정하지 않습니다. 새 부팅에서 새 관측이 오면 이전 사이클은 `interrupted`로 종료하고 이전 알림 신청은 취소합니다. 세탁 완료 상태는 다음 START 또는 명시적인 `cleared` 관측까지 유지하며, 진동만으로 세탁물을 꺼냈는지는 알 수 없습니다.

## 추가 API

브라우저 API는 기존 위치 인증 Bearer 토큰을 사용하고, 센서 API는 `X-Token: IOT_TOKEN`을 사용합니다.

| API | 역할 |
| --- | --- |
| `POST /api/iot/raw` | `X-Device`, LHR1 원본 바이너리 수신, CRC 검사·중복 제거·추론 |
| `POST /api/iot/heartbeat` | `{device,sensor_ok,receivedAt?}` 생존/센서 이상 반영 |
| `POST /api/iot/observations` | `{device,bootId,eventId,measuredAt,event?,features?}` 외부 분석기/관측 연동 |
| `GET /api/push/config` | 브라우저용 VAPID 공개키 |
| `POST /api/push/subscriptions` | `{subscription:{endpoint,keys:{p256dh,auth}}}` 등록 |
| `GET /api/notifications/requests` | 현재 사용자·실행 사이클의 대기 신청 목록 |
| `POST /api/notifications/requests` | `{machineId,cycleId?}` 실행 사이클 종료 알림 신청 |
| `DELETE /api/notifications/requests?machineId=washer-01` | 해당 사용자 신청 취소 |

관측 `event`는 `start,rinse,spin,end,cleared` 중 하나입니다. `features`는 번들의 정확한 특징 열을 가진 유한 숫자 객체입니다. `measuredAt`, `receivedAt`, 원본 요청의 `X-Received-At`은 시간대를 포함한 ISO 8601 형식입니다. 미래 30초 초과 시각은 거부합니다. 관측 중복 키와 오래된 상태는 DB에서 처리합니다. 원본 4MiB 초과 요청은 거부합니다. DB는 추론용 원본 버퍼 1일·중복 기록 7일을 기기 수신 시 정리하며, 전체 원본 아카이브는 기존 수집 서버에 남습니다.

## 검증

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
# 선택: 로컬 MySQL에서도 같은 테스트 실행. 무작위 이름의 전용 테스트 DB를 만들고 삭제합니다.
$env:LAUNDRYHUB_TEST_MYSQL = "1"
.\.venv\Scripts\python.exe -m pytest -q
Remove-Item Env:LAUNDRYHUB_TEST_MYSQL
```

테스트는 위치/토큰, 실제 모델 로딩·원본 특징 추론, 학습/실행 특징 일치, 재전송·CRC, 단계 연속 확인, 오래된 데이터·센서 오류·재부팅, 구독 중복·알림 취소·발송 재시도를 확인합니다. 재인증에 따른 신청 이전·같은 사이클 병합·다른 endpoint 보존·종료 전 미발송·발송 중 기록 유지와 수동 명령의 기본 미발송·성공·실패 처리도 검증합니다. 테스트용 모델과 발송 대역은 테스트 안에서만 사용합니다. 실제 IoT 연결, 학습 성능이나 브라우저 수신 성공으로 보고하지 않습니다.
