# LaundryHub Premium App 3 — frontend (`feature/frontend-ui`)

**범위:** 순수 프론트엔드(HTML, CSS, JavaScript), 추가 서버/IoT 파일 없음. 기존 Premium App 2의 카드 UI, 3D 회전 GIF, 링 타이머, 세탁/헹굼/탈수 표시, 한국어/영어, PWA 유지.

## 새 기능

- **즐겨찾기 (RF-APP-108):** 나래관 남자 세탁실 별표 등록/해제, 즐겨찾기 목록에서 원터치 이동. 브라우저 `localStorage` 기반. 서버 사용자별 동기화는 미연동.
- **고장 제보 안내 (RF-APP-109):** 기숙사/세탁실/기기번호 확인 및 복사, 관리자 제공 `reportUrl` 또는 설정에서 공식 URL을 입력하면 외부 신고 페이지 열기. **실제 신고 등록 자체는 수행하지 않음.** URL이 없으면 버튼 비활성화하며 임의 링크를 만들지 않음.
- **세탁실 배치도 (RF-APP-104):** 카드 보기와 배치도 전환, `layoutRow/layoutColumn` 사용. 데모 배치는 예시이며 실측이 아님. 라이브에서 좌표 없으면 빈 상태 표시.
- **시작 및 예상 종료 시각 (RF-APP-105):** 실행 중인 세탁기 카드/상세에 시간 표시, 값이 없으면 `미확인`. 라이브에서 임의 추측하지 않음.
- **학교/기숙사/방별 현황 요약 (RF-APP-103):** 지원 중인 나래관 남자 세탁실의 빈 세탁기와 최소 대기시간 표시. **다른 7개 기숙사 현황은 연결되지 않았으므로 합산하지 않음.** 데모 데이터는 예시라고 표기.
- **위치 인증 프론트엔드 (RF-APP-101):** Live 모드 진입 시 `navigator.geolocation`으로 명시적 위치 동의를 요청, 좌표를 백엔드로 제출, 백엔드 발급 12시간 이하 익명 토큰만 `sessionStorage`에 저장. 프론트엔드에서 학교 범위를 판정하거나 토큰을 위조하지 않음. 백엔드 없으면 **인증 불가**. Demo 모드는 인증을 요구하지 않음.
- **Web Push 프론트엔드 (RF-APP-106/107):** Live 모드에서 브라우저 권한 확인, 백엔드 VAPID 공개키로 PushManager 구독, 서버에 구독과 기기별 알림 신청 전송. 서비스워커 `push` 이벤트 처리/알림 클릭. **백엔드 푸시 발송 및 센서 종료 감지는 별도 구현이 필요**. Demo 알림은 기존과 동일하게 앱이 열려 있을 때만 동작.
- **사이드 내비게이션:** 학교/기숙사/현황/즐겨찾기/고장 제보/알림/설정 바로가기.

## Windows 실행

Node.js 20+ 필요. ZIP에서 `frontend` 폴더를 추출 후:

```cmd
cd frontend
npm.cmd run check
npm.cmd start
```

브라우저: `http://localhost:5173` (데모 모드는 백엔드 불필요). `start_windows.bat` 실행도 가능.

팀 레포 `tpfla05/laundryhub`: ZIP 안 `frontend/` 디렉터리 **내부 파일**을 기존 `laundryhub/frontend/`에 복사합니다. `backend`, `iot` 수정 금지. 업로드 전 별도 브랜치에서 변경사항을 검토하세요.

## 백엔드 팀에 공유할 API 계약 (제안, 확정 필요)

개발 서버가 `/api/*`를 환경변수 `LAUNDRYHUB_BACKEND_URL` (기본 `http://127.0.0.1:3000`)로 프록시합니다.

| API | 요청/응답 | 현재 역할 |
|---|---|---|
| `POST /api/auth/location` | `{latitude,longitude,accuracy}` → `{token,expiresAt}` | 서버가 학교 범위 검증 + 최대 12시간 토큰 발행 |
| `GET /api/rooms/narae-male` | `Authorization: Bearer <token>` → `{updatedAt,reportUrl?,machines:[...]}` | 실시간 상태/시각/위치, 서버가 인증 검증 |
| `GET /api/push/config` | `{publicKey: VAPID_PUBLIC_KEY}` | PushManager 설정 |
| `POST /api/push/subscriptions` | `Authorization` + `{subscription: PushSubscription.toJSON()}` | 서버에 푸시 endpoint/키 저장 |
| `POST /api/notifications/requests` | `Authorization` + `{machineId,cycleId?}` | 해당 실행 사이클의 종료 알림 신청 |
| `DELETE /api/notifications/requests?machineId=...` | `Authorization` | 신청 취소 |

예시 실시간 응답:

```json
{
  "roomId":"narae-male",
  "updatedAt":"2026-11-12T05:00:00.000Z",
  "reportUrl":null,
  "machines":[
    {"id":"washer-01","name":"세탁기 01","status":"running", "phase":"rinse", "remainingSeconds":800,"totalSeconds":2400,"startedAt":"2026-11-12T04:20:00.000Z","estimatedEndAt":"2026-11-12T05:15:00.000Z", "lastSeen":"2026-11-12T05:00:00.000Z", "layoutRow":1,"layoutColumn":2,"cycleId":10}
  ]
}
```

기기 `status`는 `available | running | finished | offline`, 단계는 `wash | rinse | spin | null`. 백엔드 응답에서 `device_id`, `machine_number`, `layout_row`, `layout_column`, `started_at`, `estimated_end_at`, `last_received_at`, `current_stage` 등 snake_case도 일부 수용합니다. **서버가 측정/판별하지 않은 단계와 시각은 null**, 기기 오프라인 시 현재 측정값인 것처럼 표시하지 않습니다.

**보안/성능:** 백엔드는 토큰 해시 및 만료를 검증해야 합니다. GPS 좌표를 서버로 전송하는 것은 인증 클릭 시에만 진행됩니다. 개발 서버는 production 인증/보안 서비스를 제공하지 않습니다. 10초 푸시 도착, 잔여시간 평균 5분 오차, 종료 오탐 5% 등의 목표는 IoT+백엔드 통합 실험으로 검증해야 합니다.

## 공식 고장 제보 링크

정확한 신청 페이지 URL은 확인되지 않았습니다. 학교 관리자가 검증한 `https://...hknu.ac.kr/...` 링크를 Settings에서 설정하거나, 백엔드가 `reportUrl`을 제공해야 활성화됩니다. 실제 접수 완료를 표시하는 기능은 포함되지 않습니다.
