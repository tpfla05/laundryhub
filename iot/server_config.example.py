# server.py 설정 예시 — 이 파일을 server_config.py로 복사해서 값을 채우세요.
# server_config.py는 깃에 올리지 않습니다 (.gitignore).
PORT = 8000
PUBLIC_URL = "https://<ngrok 고정 도메인>"   # 출력용
TOKEN = "<팀에서 정한 토큰>"                  # 펌웨어 secrets.h의 TOKEN과 같은 값. ""면 토큰 검사 안 함

# ---- 실시간 판정 (server.py v9). 없으면 아래 기본값
JUDGE = True                # False면 판정 없이 수집만
# AI_DIR = r"D:\swProj\laundryhub\ai"     # 기본: server.py 폴더의 ../ai
# MODEL_PATH = None          # 기본: AI_DIR/models/rf_ens.joblib
JUDGE_SOURCE = "fw"         # "fw" 펌웨어 특징값으로 판정 / "raw" 서버가 원본으로 다시 계산한 값으로 판정
START_MODE = "shock"        # "shock" 충격 + 동작 확인 / "rule" rms 규칙만
SHOCK_RATIO = 8             # 충격 시작: 직전 10분 중앙값의 몇 배
CHECK_FEATURES = True       # 원본으로 펌웨어 특징값 검증 (data/<날짜>/<기기>_featcheck.csv)
BACKEND_URL = ""            # 판정 사건을 보낼 백엔드 (예: "http://127.0.0.1:3000"). 비우면 안 보냄
BACKEND_TOKEN = ""          # 백엔드 .env의 IOT_TOKEN
