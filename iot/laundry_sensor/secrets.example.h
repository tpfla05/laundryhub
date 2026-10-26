// 이 파일을 secrets.h로 복사해서 값을 채우세요. secrets.h는 깃에 올리지 않습니다 (.gitignore).
// 업로드할 때 기기마다 DEVICE_NAME, SERVER_BASE만 바꿉니다.
#pragma once

#define DEVICE_NAME  "washer-1"                          // washer-1 ~ washer-4
#define SERVER_BASE  "https://<ngrok 고정 도메인>"        // 끝에 / 없이. 기기별로 받는 서버(ngrok 계정)가 다름
#define WIFI_SSID    "<WiFi 이름>"
#define WIFI_PASS    "<WiFi 비밀번호>"
#define TOKEN        "<팀에서 정한 토큰>"                 // server_config.py의 TOKEN과 같은 값 (X-Token 헤더)
