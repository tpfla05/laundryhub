# LaundryHub — Frontend (Premium App 2)

## 개발 범위
- 한경국립대학교 로고, 기숙사 8개 표시 (안성/평택)
- 나래관(안성) 남자 세탁실 대시보드, 여자 세탁실 준비 중 화면
- 3D 스타일 세탁기와 회전하는 GIF 드럼 애니메이션
- 원형 타이머, 세탁 단계 세탁/헹굼/탈수, 알림 UI, 데모/라이브 전환
- 설정: 한국어/English, 모바일용 PWA

## Windows에서 실행
Node.js 20 이상 필요. `start_windows.bat` 실행 또는 CMD에서:

```cmd
cd frontend
npm.cmd start
```

브라우저 `http://localhost:5173` — 데모 모드는 백엔드 없이 동작합니다.
실제 API를 테스트하려면 백엔드에서 `http://localhost:3000` 등 별도로 실행하세요.
백엔드 주소를 바꿀 경우 Windows CMD:

```cmd
set LAUNDRYHUB_BACKEND_URL=http://127.0.0.1:3000
npm.cmd start
```

## 백엔드 연동 계약
Frontend는 같은 origin의 `GET /api/rooms/narae-male`로 데이터를 요청하고,
개발 서버는 이를 `LAUNDRYHUB_BACKEND_URL`에 프록시합니다. 권장 응답:

```json
{
  "roomId": "narae-male",
  "updatedAt": "2026-11-12T05:00:00.000Z",
  "machines": [{
    "id": "washer-01",
    "name": "세탁기 01",
    "type": "washer",
    "status": "running",
    "phase": "wash",
    "remainingSeconds": 900,
    "lastSeen": "2026-11-12T05:00:00.000Z"
  }]
}
```

status: `available | running | finished | offline`.
phase: `wash | rinse | spin | null` (세탁/헹굼/탈수).
**중요:** 실제 센서가 단계를 측정 또는 판정하지 않으면 null로 보내세요.
데모 모드의 단계는 예시용 시간 추정이며 실측값이 아닙니다.

## GitHub 협업
팀 저장소 `tpfla05/laundryhub`의 `frontend/` 디렉터리에 이 폴더의 내용을 복사합니다.
`backend/`, `iot/`는 변경하지 마세요. `feature/frontend-ui` 브랜치에 커밋/푸시하고 PR을 생성하세요.
프론트엔드에 비밀번호/API 토큰을 넣지 마세요.
이 개발 서버는 프론트엔드 테스트용으로, 팀의 정식 백엔드 서버를 대체하지 않습니다.
