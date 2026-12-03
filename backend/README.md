# 백엔드

**실행 환경** — Windows, Python 3.13, FastAPI, MySQL

## 소스 코드 구성

```text
backend/
├─ app/              API, 센서 데이터 처리, 모델 추론 및 종료 알림
├─ sql/schema.sql    MySQL 테이블 정의
├─ requirements.txt  Python 패키지 목록
├─ .env.example      환경 변수 설정 예시
└─ start.cmd         로컬 서버 실행
```

## 실행 방법

1. MySQL을 실행한다. 최초 실행 시 프로젝트 루트에서 다음 명령을 실행한다.

   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   ```

2. `.env`에 MySQL 계정(`DB_USER`, `DB_PASSWORD`)을 입력한다. 센서·모델·알림 시연에는 `IOT_TOKEN`, `MODEL_PATH`(학습 모델 경로), `VAPID_*` 항목을 설정한다. VAPID 키는 `.\.venv\Scripts\python.exe -m app.generate_keys`로 생성한다.

3. `backend` 폴더에서 `.\start.cmd --port 3000`을 실행한다. 실행 스크립트가 로컬 개발 DB(`laundryhub_dev`)와 시연용 데이터를 준비한다.

4. 브라우저에서 [DB 연결 상태](http://127.0.0.1:3000/health/db)와 [API 문서](http://127.0.0.1:3000/docs)를 확인한다.
