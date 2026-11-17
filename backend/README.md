# LaundryHub 백엔드

Python 3.13, FastAPI, SQLAlchemy, PyMySQL을 사용합니다.
MySQL 연결 확인, 캠퍼스 위치 인증, 나래관 남자 세탁실 현황 조회를 제공합니다.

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

센서 수신과 종료 알림은 이후에 구현합니다.
