# 런드리허브 특징값 전송 펌웨어 (fs-1.2-feat, feature_only)

`feature_sensor`(fs-1.1)에서 **원본 전송만 뺀 판**입니다. 시연용 — 센서는 특징값만 보내고, 서버가 판정합니다.

| | feature_sensor (fs-1.2) | feature_only (fs-1.2-feat) |
|---|---|---|
| 특징값 `/feat` | 보냄 | 보냄 |
| 원본 `/raw` | 보냄 (서버가 펌웨어 계산 검증, 분석용 보관) | 안 보냄 (링버퍼에 기록만 — 10초·1분 특징 계산에 씀) |
| 이벤트(시작·탈수·종료 기록) | 원본과 함께 | 원본 없이 `/raw`로 이벤트만 |
| 용도 | 첫 실기기 검증, 데이터 모으기 | 시연 |

- 서버 현황 페이지의 "계산 검증"은 원본이 있어야 나오므로 이 판에서는 "원본 대기"로 남음
- 특징 계산·전송·메모리는 feature_sensor와 같음. **둘 중 하나를 고치면 다른 폴더도 같이 고칠 것** (`net.cpp`의 전송 부분, `config.h`의 `FW_VERSION`만 다름)
- 아래는 feature_sensor README와 같은 내용

---

# (참고) feature_sensor README

`raw_data_collect` rc-1.2를 복사해서 만든 폴더입니다. 원본 전송은 그대로 두고, **특징값 계산과 `POST /feat` 전송**을 더했습니다.
서버(`iot/server.py` v9)는 이 특징값으로 실시간 단계 판정을 하고, 같이 오는 원본으로 펌웨어 계산이 맞는지 검증합니다.

## 변경 이력

- fs-1.0 (2026-12-01): raw_data_collect rc-1.2에서 시작
  - 특징값 계산 (`featmath.h/.cpp` 순수 계산, `feat.h/.cpp` 대기열·특징 태스크)
    - 1초: rms(3축 크기의 표준편차), 최대 충격(최근 10분 중력 방향 기준 수평·수직 편차의 최대) — 메인 루프에서 바로
    - 10초: 수평 26.8Hz 세기(잡음 바닥 대비), 수직 40~70Hz 에너지(센서 잡음선 제외) — 특징 태스크(코어 0)
    - 1분: 단계 모델(rf_ens) 특징 21개 — 특징 태스크가 플래시 링버퍼에서 원본 60묶음을 다시 읽어 계산
    - 정의는 서버의 `iot/fw_features.py`와 같음. PC에서 저장 원본으로 비교했을 때 상대오차 2e-6 이하
  - `POST /feat` (JSON)을 원본보다 먼저 보냄
  - 전송 주기 5분 → 30초 (`SEND_INTERVAL_MS`), 전송 뒤에도 WiFi를 켜 둠 (`KEEP_WIFI 1`)
  - CPU 항상 240MHz (`CPU_MHZ_IDLE`) — 1분 특징 계산 때문
  - 생존 신호에 `feat_ok`, `feat_q`, `feat_drop`, `feat_busy`, `feat_fail_min`, `feat_ms_max` 추가
  - 시리얼 `show`에 특징 상태 한 줄 추가
  - 판정 규칙(START/SPIN/END 이벤트)·원본 형식·파티션은 그대로

## 특징값 전송 형식 — POST /feat (application/json)

```
{"device":"washer-1","fw":"fs-1.0","boot_id":"1A2B3C4D","now_ms":123456,
 "drop":[1초,10초,1분 버림, 10초,1분 계산 밀림, 1분 실패],"ms_max":[10초,1분 계산 최대 ms],
 "sec":[[seq, t0_ms, rms, peak], ...],
 "ten":[[첫 seq, t0_ms, 샘플링Hz, spin, rinse], ...],
 "min":[[첫 seq, t0_ms, 샘플링Hz, 특징 21개 ...], ...]}
```

- 단위는 원본 그대로(LSB, 약 3.9mg). t0_ms = 묶음 시작 시각(부팅 후 ms). 서버가 `받은 시각 - now_ms + t0_ms`로 시각 계산
- 10초 창은 seq가 10의 배수인 묶음에서 끝나는 10묶음, 1분 창은 60의 배수에서 끝나는 60묶음. 묶음 사이 간격이 900~1200ms가 아니면(센서 끊김) 그 창은 건너뜀
- 1분 특징 순서: `fft_h_rms, fft_v_rms, fft_h_13.33hz, fft_h_26.67hz, fft_h_40hz, fft_v_13.33hz, fft_v_26.67hz, fft_v_40hz, team_x_std, team_y_std, team_z_std, team_magnitude_std, team_magnitude_iqr, team_combined_power_0.5_3_hz, _3_8_hz, _8_18_hz, _18_35_hz, _35_60_hz, _60_100_hz, _12.65_13.0625_hz, _13.0625_13.75_hz`
- 대기열: 1초 600개(10분)·10초 180개·1분 30개. 서버가 못 받는 동안 가득 차면 새 값을 버리고 `drop`에 셈 (원본은 링버퍼에 30분치)
- POST 하나에 1초 300·10초 30·1분 5개까지. 한 세션에 최대 12번

## 메모리

HTTPS(TLS) 연결이 순간적으로 수십 KB를 쓰기 때문에 특징 계산이 heap을 오래 붙잡지 않게 함
- 계산 작업 공간(약 33KB)은 10초·1분 계산을 할 때만 잡고 끝나면 풀어 줌
- `featLock`: 전송 세션(연결~종료)과 10초·1분 계산이 겹치지 않음. 세션 중에 생긴 계산은 세션이 끝난 뒤 함 (1분 계산은 최대 약 6초 걸려 세션이 그만큼 늦게 시작될 수 있음)
- 상시: 창 관리 약 6KB(heap) + 특징 태스크 스택 6KB + 대기열 약 17KB(정적)
- 10초·1분 창 원본은 플래시 링버퍼에서 다시 읽고, 주파수 계산은 축을 하나씩, IQR은 정렬 없이 원본을 여러 번 훑어 구함 (결과는 같음)
- 시리얼 `show`: "남은 메모리 (최저)", "메모리 가장 큰 덩어리", "특징 계산 공간 못 잡음" 확인
- 경과: 처음 버전은 상시 약 90KB, 두 번째는 약 58KB를 잡고 있어 TLS가 메모리 부족(-32512, -16)으로 실패했음

## 주요 기능

- 특징값(1초·10초·1분)을 JSON으로 서버 `/feat`에 보냄 (fs-1.0)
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
| `feature_sensor.ino` | setup / loop |
| `featmath.h/.cpp` | 특징 계산 (아두이노 없이도 컴파일됨 — PC 시험용) |
| `feat.h/.cpp` | 특징 대기열, 특징 태스크(코어 0), /feat 본문 |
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
- 한 번에 최대 30묶음(약 37KB)씩 나눠 보냄 (`BATCH_REC`). 30초마다 쌓인 것 전송 (fs-1.0, WiFi는 켜 둠)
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
