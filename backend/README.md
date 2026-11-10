# LaundryHub 백엔드

Python 3.13 + FastAPI + SQLAlchemy + PyMySQL을 사용하는 기본 서버입니다.
현재 범위는 서버 실행과 MySQL 연결 확인입니다.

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

## 3. 서버 실행

`backend` 폴더에서 실행합니다.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

서버를 종료할 때는 터미널에서 `Ctrl+C`를 누릅니다.
DB 설정을 수정한 뒤에는 서버를 종료하고 다시 실행합니다.

## 4. 확인 주소

| 주소 | 확인 내용 | 정상 결과 |
| --- | --- | --- |
| http://127.0.0.1:8000/health | 서버 실행 | `{"status":"ok"}` |
| http://127.0.0.1:8000/health/db | MySQL 연결 및 `SELECT 1` 실행 | `{"status":"ok","database":"connected"}` |
| http://127.0.0.1:8000/docs | API 문서 및 호출 | Swagger UI |

DB 비밀번호가 비어 있거나 MySQL에 연결할 수 없으면 `/health/db`는 HTTP 503을 반환합니다.
DB 연결이 안 되어도 `/health`와 `/docs`로 서버 실행 여부를 확인할 수 있습니다.
DB 연결 확인은 조회만 수행하며 기존 테이블을 생성하거나 변경하지 않습니다.

## 현재 구성

- `app/main.py`: FastAPI 앱과 상태 확인 API
- `app/config.py`: `.env` 기반 설정
- `app/database.py`: MySQL 연결 엔진
- `sql/schema.sql`: Workbench에서 실행하는 테이블 생성문

조회·센서 수신·알림 API와 AI 연동은 이후에 구현합니다.
