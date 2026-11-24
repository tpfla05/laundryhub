# 런드리허브 원본 상시 수집 펌웨어 (rc-1.2)

`D:\swProj\downloadData (2)\laundry_sensor`의 상시 수집 버전(lh-1.1, 라이트슬립 끔·ALWAYS_REC 1)을 복사해 만든 폴더입니다. 버전은 rc-1.0부터 다시 셉니다.

## 변경 이력

- rc-1.2 (2026-11-20): 전송 개선. ① 원본 POST가 실패해도 세션을 바로 끝내지 않고 2초 쉬고 최대 3번 다시 보냄 (`POST_RETRY_N`, `POST_RETRY_GAP_MS`). 그래도 실패하면 예전처럼 세션 종료 → 30초·60초·120초·300초 대기. ② 한 세션 안에서 TLS 연결을 다시 씀 (`Connection: keep-alive`). 응답에 `Content-Length`가 있고 `Connection: close`가 아닐 때만 다시 쓰고, 다시 쓰려던 연결이 끊겨 있으면 새로 연결해서 한 번 더 보냄(실패로 세지 않음). 세션이 끝나면 연결을 닫음. 11-20 washer-1·2에서 POST 1~2개 뒤 실패 → 재시도 대기 반복으로 링버퍼가 넘쳐 원본을 버리던 문제 때문. 생존 신호에 `tls_new`, `reuse_drop`, `post_retry` 추가. 판정 규칙·원본 형식은 그대로
- rc-1.1 (2026-11-18): 생존 신호에 전송 실패 기록 추가 (시리얼 없이 서버 로그로 원인 확인). 아래 'POST /heartbeat' 참고. 전송 동작·판정 규칙·원본 형식은 그대로
- rc-1.0 (2026-11-18): 상시 수집 lh-1.1에서 시작. 전송 묶음 `BATCH_REC`를 120 → 30으로 줄임 (POST 하나 약 147KB → 약 37KB). 업로드가 느린 센서(washer-2)에서 원본 POST가 30초 시간 초과로 계속 실패하고 생존 신호만 오던 문제 때문. 4대 모두 같은 값. 판정 규칙·전송 형식·파티션은 그대로

세탁기에 붙인 ESP32 + ADXL345로 진동 원본을 모아 서버로 보내는 펌웨어입니다. 이 단계에서는 원본 데이터를 수집하는 데 집중합니다.

## 주요 기능

- 원본(1초 묶음 = 200샘플 x,y,z)을 바이너리로 서버 `/raw`에 보냄
- 원본은 플래시 링버퍼(`partitions.csv`의 `rawbuf`, 약 30분치)에 계속 기록
- 판정과 상관없이 원본을 항상 전송 (`ALWAYS_REC 1`). START/SPIN/END는 이벤트로만 기록
- 시작/종료는 ESP가 판단 (규칙은 `config.h`, 2026-10-26 기존 6사이클을 시뮬레이션해서 정한 값)

## 동작

- **메인 루프 (코어 1)**: 깨어남 → FIFO 비우기 → 1초 묶음이 차면 플래시 기록 + 판정 → 전송 일정 → 라이트슬립
- **전송 태스크 (코어 0)**: WiFi 연결 이후의 TLS + POST만 맡음
- 라이트슬립은 끔 (`USE_LIGHT_SLEEP 0`). 1로 바꾸면 WiFi가 꺼져 있을 때 라이트슬립

## 파일 구성

| 파일 | 내용 |
|---|---|
| `raw_data_collect.ino` | setup / loop |
| `config.h` | 설정값 전부 (동작 설정, **판정 규칙**, 핀, 링버퍼, 전송) + secrets.h 확인 |
| `types.h` | 공용 타입 (RecHdr, Event, State, Out …) |
| `shared.h/.cpp` | 공용 상태 (mux로 보호되는 링버퍼 번호·상태) + 재부팅 원인 |
| `events.h/.cpp` | 이벤트 대기열 (시작/탈수/종료/부팅) |
| `ringbuf.h/.cpp` | 플래시 링버퍼 + CRC32 |
| `sensor.h/.cpp` | ADXL345, FIFO 읽기 → 1초 묶음 |
| `spectral.h/.cpp` | 주파수 분석 (26.7Hz, 60Hz 두드러짐) |
| `detect.h/.cpp` | 판정 (기준선, 시작/탈수/종료) |
| `net.h/.cpp` | 전송 태스크 (TLS, POST `/raw`, `/heartbeat`) |
| `tx.h/.cpp` | 전송 일정 (WiFi 켜고 끄기, 재시도) |
| `power.h/.cpp` | 대기 / 라이트슬립 |
| `serial_cmd.h/.cpp` | 시리얼 명령 |
| `secrets.h` | 기기별·비밀 설정 (깃에 안 올림, `secrets.example.h` 복사해서 작성) |
| `partitions.csv` | 플래시 파티션 (`rawbuf` 포함) |

판정 규칙의 설명과 값은 `config.h`의 "판정 규칙" 구역에 있고, 판정 코드는 `detect.cpp`에 있습니다.

## 업로드 전 확인

- `secrets.example.h`를 `secrets.h`로 복사해서 `DEVICE_NAME`, `SERVER_BASE`, `WIFI_SSID`, `WIFI_PASS`, `TOKEN`을 채울 것. 기기(washer-1~4)마다 `DEVICE_NAME`·`SERVER_BASE`만 바꿔서 업로드
- `partitions.csv`가 `.ino`와 같은 폴더에 있어야 함 (Arduino IDE가 자동으로 사용)
  - 부팅 메시지에 "링버퍼 ... 묶음"이 나와야 정상. "rawbuf 파티션 없음"이면 파티션이 안 들어간 것
- 보드: NodeMCU-32S 또는 ESP32 Dev Module, Flash Size 4MB
- ADXL345 INT1 → D33 연결 (없어도 140ms 타이머로 동작하지만 배선 경고가 나옴)
- 코어: ESP32 Arduino 3.3.x

## 시리얼 (115200bps, 줄 끝 Enter)

| 명령 | 동작 |
|---|---|
| `show` | 상태 |
| `flush` | 지금 전송 |
| `start` | 강제 시작 (테스트용) |
| `end` | 강제 종료 (테스트용) |
| `sleep off` / `sleep on` | 라이트슬립 끄기/켜기 (잡음 원인 확인용, 재부팅하면 원래대로) |

## 전송 형식

### POST /raw (application/octet-stream)

본문 = 머리(16) + 이벤트 nev개(각 12) + 원본 묶음 nrec개(각 1224)

| 부분 | 형식 |
|---|---|
| 머리 | `"LHR1"`, boot_id(u32), now_ms(u32), nrec(u16), nev(u16) |
| 이벤트 | type(u8) code(u8) 0(u16) seq(u32) ms(u32) |
| 묶음 | magic 0x484C, ver 1, flags, seq, t0_ms, t1_ms, n=200, ovf, crc32 + x,y,z int16 ×200 |

- 이벤트 type: 1=START(code 1 rms, 2 60Hz, 9 수동) 2=SPIN(code 0 탈수 판정, 1 탈수 후 조용 2분 = 종료① 판정, 녹화는 계속) 3=END(code 2~3 종료②③, 9 수동) 4=BOOT
- crc32 = zlib crc32 (crc 칸을 0으로 두고 머리+데이터 전체)
- 한 번에 최대 30묶음(약 37KB)씩 나눠 보냄 (`BATCH_REC`). 5분마다 WiFi 켜서 쌓인 것 전송
- 한 세션 안에서는 TLS 연결 하나를 계속 씀 (rc-1.2). POST 하나가 실패하면 2초 쉬고 최대 3번 다시 보냄. 그래도 실패하면 세션 종료 후 30초·60초·120초·300초 뒤 다시
- 종료 판정 직후에는 바로 남은 것 전송

### POST /heartbeat (JSON)

- 30분마다 보냄
- 상태 칸: `device`, `fw`, `boot_id`, `uptime_ms`, `state`, `pending`, `dropped`, `rssi`, `free_heap`, `sensor_ok`, `reset_reason`, `base_mg`, `cycles`, `wr_seq`, `ovf_blocks`, `fs`, `erase_ms_max`, `compute_ms_max`
- 전송 실패 기록 (rc-1.1, 부팅 후 누적):
  - `tx_req` 서버에 연결된 POST 수, `tx_ok` 성공 수
  - `wifi_fail` AP 연결 실패(15초), `conn_fail` 서버(TLS) 연결 실패, `body_timeout` 본문 보내다 30초 초과, `body_short` 본문 쓰기 실패(다 못 씀), `noresp` 응답 없음, `http_err` 200이 아닌 응답
  - `last_err` 마지막 실패 종류(`wifi_st<상태>`, `conn`, `body_timeout`, `body_short`, `noresp`, `http<코드>`), `last_err_ago_s` 몇 초 전(-1 없음), `last_err_rssi` 그때 RSSI(연결 전이면 0), `last_err_bytes` 그때까지 보낸 바이트(헤더 포함), `tls_err` 마지막 TLS 연결 오류 코드, `min_heap` 부팅 후 최소 여유 heap
  - (rc-1.2) `tls_new` 새로 맺은 TLS 연결 수(`tx_req`보다 훨씬 작으면 연결 재사용이 되는 것), `reuse_drop` 다시 쓰려던 연결이 끊겨 있어 새로 연결한 수, `post_retry` 세션 안에서 다시 보낸 수
- 지난 신호 이후 1초 rms 기록 전체(대기·동작 모두, 최대 30분치)를 같이 보냄
  - `rms_from`(첫 묶음 seq), `rms_unit_g`(0.00001), `rms_hex`(묶음마다 16진수 4자리)
  - 원본을 안 보낸 대기 구간도 진동 크기가 남음 (놓친 시작 확인용)
