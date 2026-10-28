# 런드리허브 진동 센서 펌웨어 (lh-1.0)

세탁기에 붙인 ESP32 + ADXL345로 진동 원본을 모아 서버로 보내는 펌웨어입니다. 이 단계에서는 원본 데이터를 수집하는 데 집중합니다.

## 주요 기능

- 원본(1초 묶음 = 200샘플 x,y,z)을 바이너리로 서버 `/raw`에 보냄
- 원본은 플래시 링버퍼(`partitions.csv`의 `rawbuf`, 약 30분치)에 계속 기록
- 세탁기가 동작할 때만 전송 (시작 직전 2분 포함). 대기 중엔 생존 신호만
- 시작/종료는 ESP가 판단 (규칙은 `config.h`, 2026-10-26 기존 6사이클을 시뮬레이션해서 정한 값)

## 동작

- **메인 루프 (코어 1)**: 깨어남 → FIFO 비우기 → 1초 묶음이 차면 플래시 기록 + 판정 → 전송 일정 → 라이트슬립
- **전송 태스크 (코어 0)**: WiFi 연결 이후의 TLS + POST만 맡음
- 라이트슬립은 WiFi가 꺼져 있을 때 항상 (대기 중, 그리고 동작 중 전송과 전송 사이)

## 파일 구성

| 파일 | 내용 |
|---|---|
| `laundry_sensor.ino` | setup / loop |
| `config.h` | 설정값 전부 (동작 설정, **판정 규칙**, 핀, 링버퍼, 전송) + secrets.h 확인 |
| `types.h` | 공용 타입 (RecHdr, Event, State, Out …) |
| `shared.h/.cpp` | 공용 상태 (mux로 보호되는 링버퍼 번호·상태) + 재부팅 원인 |
| `events.h/.cpp` | 이벤트 대기열 (시작/탈수/종료/부팅) |
| `ringbuf.h/.cpp` | 플래시 링버퍼 + CRC32 |
| `sensor.h/.cpp` | ADXL345, FIFO 읽기 → 1초 묶음 |
| `spectral.h/.cpp` | 주파수 분석 (13.5Hz, 60Hz 두드러짐) |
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

- 이벤트 type: 1=START(code 1 rms, 2 60Hz, 9 수동) 2=SPIN 3=END(code 1~3 종료①~③, 9 수동) 4=BOOT
- crc32 = zlib crc32 (crc 칸을 0으로 두고 머리+데이터 전체)
- 한 번에 최대 120묶음(약 147KB)씩 나눠 보냄. 5분마다 WiFi 켜서 쌓인 것 전송
- 종료 판정 직후에는 바로 남은 것 전송

### POST /heartbeat (JSON)

- 30분마다 보냄
- 상태 칸: `device`, `fw`, `boot_id`, `uptime_ms`, `state`, `pending`, `dropped`, `rssi`, `free_heap`, `sensor_ok`, `reset_reason`, `base_mg`, `cycles`, `wr_seq`, `ovf_blocks`, `fs`, `erase_ms_max`, `compute_ms_max`
- 지난 신호 이후 1초 rms 기록 전체(대기·동작 모두, 최대 30분치)를 같이 보냄
  - `rms_from`(첫 묶음 seq), `rms_unit_g`(0.00001), `rms_hex`(묶음마다 16진수 4자리)
  - 원본을 안 보낸 대기 구간도 진동 크기가 남음 (놓친 시작 확인용)
