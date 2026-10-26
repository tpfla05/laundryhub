# server.py 설정 예시 — 이 파일을 server_config.py로 복사해서 값을 채우세요.
# server_config.py는 깃에 올리지 않습니다 (.gitignore).
PORT = 8000
PUBLIC_URL = "https://<ngrok 고정 도메인>"   # 출력용
TOKEN = "<팀에서 정한 토큰>"                  # 펌웨어 secrets.h의 TOKEN과 같은 값. ""면 토큰 검사 안 함
