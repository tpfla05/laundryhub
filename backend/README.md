# LaundryHub 백엔드

Python 3.13, FastAPI, SQLAlchemy, PyMySQL을 사용합니다.
MySQL 연결 확인과 나래관 남자 세탁실 현황 조회를 제공합니다.

## 1. 패키지 설치

PowerShell에서 실행합니다. 가상환경을 활성화할 필요 없이 해당 Python을 직접 사용합니다.

```powershell
cd D:\project\laundryhub\backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`.venv`가 이미 준비되어 있다면 생성 명령은 생략하셔도 됩니다.

## 2. DB 접속 정보 입력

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

## 3. 로컬 개발 DB 준비

MySQL이 실행 중인 상태에서 `backend` 폴더에서 아래 명령을 실행합니다. MySQL 계정에 개발 DB와 테이블을 생성할 권한이 필요합니다.

```powershell
$seed = .\.venv\Scripts\python.exe -m app.dev_setup | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw "개발 DB 준비에 실패했습니다." }
$env:DB_NAME = $seed.database
$env:NARAE_MALE_ROOM_ID = [string]$seed.roomId
```

이 명령은 로컬 `laundryhub_dev`에 나래관 남자 세탁실, 예시 세탁기 4대와 세탁 사이클 1건을 준비합니다. 기존 테스트 데이터는 보존하고, 실행할 때마다 1시간짜리 토큰을 하나 발급합니다. 토큰 원문은 `$seed.token`에 있고 DB에는 해시만 저장합니다.

## 4. 서버 실행

개발 DB를 준비한 같은 PowerShell 창에서 실행합니다.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

서버를 종료할 때는 터미널에서 `Ctrl+C`를 누릅니다.
DB 설정을 수정한 뒤에는 서버를 종료하고 다시 실행합니다.

## 5. API 확인

| 주소 | 확인 내용 | 정상 결과 |
| --- | --- | --- |
| http://127.0.0.1:8000/health | 서버 실행 | `{"status":"ok"}` |
| http://127.0.0.1:8000/health/db | MySQL 연결 및 `SELECT 1` 실행 | `{"status":"ok","database":"connected"}` |
| http://127.0.0.1:8000/docs | API 문서 및 호출 | Swagger UI |
| http://127.0.0.1:8000/api/rooms/narae-male | Bearer 토큰으로 세탁실 현황 조회 | `roomId`, `updatedAt`, `reportUrl`, `machines` |

DB 비밀번호가 비어 있거나 MySQL에 연결할 수 없으면 `/health/db`는 HTTP 503을 반환합니다.
DB 연결이 안 되어도 `/health`와 `/docs`로 서버 실행 여부를 확인할 수 있습니다.
DB 연결 확인은 조회만 수행하며 기존 테이블을 생성하거나 변경하지 않습니다.

서버를 켜 둔 상태에서 다른 PowerShell 창을 열고 `backend` 폴더에서 요청을 보냅니다.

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
- `app/rooms.py`: Bearer 인증과 세탁실 현황 조회
- `app/dev_setup.py`: 로컬 테스트 데이터와 토큰 준비
- `sql/schema.sql`: Workbench에서 실행하는 테이블 생성문

위치 인증, 센서 수신, 종료 알림은 이후에 구현합니다.
