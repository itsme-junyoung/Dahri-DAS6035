# Chromium HTTP 캐시 정리 재현

2026년 12월 21일 macOS 격리 시험. 개인 앱, 프로필과 정리 내역은 사용하지 않았다. 측정값은 시험 프로필에 한정한다.

## 형식과 승인 조건

- [Chromium의 파일 구조](https://github.com/chromium/chromium/blob/main/net/disk_cache/simple/simple_entry_format.h)와 [버전 상수](https://github.com/chromium/chromium/blob/main/net/disk_cache/simple/simple_backend_version.h)에 따라 HTTP 저장소 안에서만 v5 `_0`과 v9 `_s` 쌍을 허용한다. 파일명 해시, 동일한 키와 [PersistentHash](https://github.com/chromium/chromium/blob/main/base/hash/hash.cc) 재계산값, 빈 본문 스트림, HTTP 206 메타데이터와 CRC, 키 SHA-256을 확인한다.
- [응답 정보 Pickle](https://github.com/chromium/chromium/blob/main/net/http/http_response_info.cc)은 두 앱에서 직접 재현한 HTTP/1.1 v3 구조만 지원한다. 플래그 `0x80040003`과 추가 플래그 `6`, 시각 세 개, 헤더 길이·정렬, 실제 첫 줄의 206 상태, Content-Range와 전체 Content-Length, 주소·포트와 [직접 연결](https://github.com/chromium/chromium/blob/main/net/base/proxy_chain.cc) 필드를 끝까지 확인한다. 인증서나 다른 프록시 필드가 있는 형식, 알 수 없는 플래그, `_s`가 빠진 빈 본문 206 항목은 보존한다.
- [부분 데이터 읽기와 쓰기](https://github.com/chromium/chromium/blob/main/net/disk_cache/simple/simple_synchronous_entry.cc)의 범위 헤더를 따라 끝까지 검사한다. 헤더 뒤의 데이터는 최대 256 KiB씩 읽는다. 저장 순서가 달라도 허용한다. 범위가 겹치거나 전체 크기를 넘거나 CRC를 확인할 수 없으면 해당 저장소 전체를 보존한다. 별도 `_1` 스트림과 결합된 `_s`도 이 시험 범위 밖이다.
- [GetDiskUsage](https://github.com/chromium/chromium/blob/main/net/disk_cache/simple/simple_entry_impl.cc)와 [색인 크기 단위](https://github.com/chromium/chromium/blob/main/net/disk_cache/simple/simple_index.cc)를 따른다. 색인의 전체 키 집합과 CRC를 확인한다. 부분 데이터는 연결된 항목의 사용량에 포함해 256 B 단위로 대조한다. 이 값은 사용자에게 보여 주는 실제 파일 크기와 다르다.
- 저장소별 첫 검사에서 25,000개나 3초를 넘기면 나머지 앱부터 점검한다. 같은 요청에서 미뤄 둔 저장소의 점유와 잠금을 다시 확인하고 2,048개씩 검사한다. 두 번째 검사는 열거 9초, 묶음당 6초, 저장소 크기에 따라 전체 25~90초와 350,000개로 제한한다. 마지막 한계를 넘으면 해당 저장소는 점검 미완료로 남긴다. 검사 한도 때문에 반복 알림이나 백그라운드 재시도를 하지 않는다. 미리보기와 실행 직전의 전체 재검증에 같은 기준을 적용한다.

## 격리 시험 순서

1. 임시 홈에 별도 앱 프로필과 따리 데이터 디렉터리를 만든다. 시스템에 실행 중인 개인 앱을 종료하지 않는다. 아래의 시험 서버는 루프백에서만 응답한다.
2. 2,097,152 B짜리 시험 응답에 고정 ETag와 `Accept-Ranges: bytes`, 캐시 기간을 설정한다. 같은 경로에 `bytes=65536-98303`, `bytes=512-4095`를 순서대로 요청한다. 두 번 모두 206과 정확한 Content-Range, 전송 길이를 보낸다. Chrome은 시험 페이지에서, VS Code는 전용 확장의 Webview에서 fetch를 실행한다.
3. Chrome은 독립 `--user-data-dir`와 임시 홈 내 Chrome 캐시 경로를 지정한 `--disk-cache-dir`로 시작한다. 로그인용 시험 쿠키와 localStorage 값을 저장한다. VS Code는 새 `--user-data-dir`, 빈 `--extensions-dir`와 시험 확장만 사용하고 확장 상태를 저장한다.
4. 시험 앱만 정상 종료하고 종료 코드 0을 확인한다. 격리용 테스트 어댑터에서 개인 앱과 시험 앱의 프로세스 이름을 분리하되 실제 lsof 검사는 유지한다. 코드·그래픽 경로는 시험 설정에서 보호한다. 별도 임시 홈의 인증된 따리 API에서 `clean-now/preview?app=Chrome` 또는 `app=VS%20Code`를 조회한다. HTTP 항목 한 그룹만 확인한 뒤 발급받은 일회용 토큰으로 `clean-now/run`을 실행한다.
5. HTTP 저장소 전체가 사라지고 시험용 상태 파일 해시가 동일한지 확인한다. 같은 프로필로 다시 열어 저장된 상태와 서버의 206 재요청 두 번, `_s`와 색인 재생성을 확인한다.

| 시험 앱 | `_s` 크기 | 저장소 전체 미리보기와 실제 삭제 | 건너뜀 | 같은 디스크 여유 공간 변화 |
|---|---:|---:|---:|---:|
| Chrome 159.0.8154.108 | 36,542 B | 4개 · 37,176 B | 0 | −495,616 B |
| VS Code 1.151.0 | 36,600 B | 4개 · 37,304 B | 0 | −1,462,272 B |

두 앱 모두 재요청과 재생성을 확인했다. Chrome은 History, Cookies, Login Data와 사이트 저장 파일 해시가 같았고 재시작 후 방문 기록, 시험 로그인 쿠키와 저장값을 확인했다. 비밀번호 자동 완성은 시험하지 않았다. VS Code는 설정과 상태 DB 해시가 같았고 재시작 후 시험 확장 상태를 확인했다. 다른 앱의 전체 프로필이나 모든 Chromium 버전을 검증한 결과로 확대하지 않는다.

## 대형 저장소와 실패 조건

```sh
DAHRI_TEST_LARGE_CACHE=1 uv run pytest tests/unit/test_app_caches.py
```

시험용 프로세스·열린 파일 목록과 임시 홈을 사용한다. 실제 파일 62,645개가 든 합성 Chrome HTTP 저장소와 3개가 든 VS Code 저장소를 함께 만들고 API로 점검·실행한다. 기본 실행은 작은 저장소로 묶음 경계만 확인한다. 추가로 한도 초과, 잠금, 앱 재실행, 파일 교체, 색인·키·범위 손상, 제3의 파일 유입과 중단 내역을 확인한다.

두 파일에 같은 잘못된 해시를 넣은 경우와 Pickle 버전·플래그·추가 플래그·헤더 길이·상태 위치·프록시 길이를 바꾸고 CRC를 다시 계산한 경우, 반대로 `_s`만 빠진 경우를 각각 시험한다. 두 앱에서 재생성된 실제 표본의 키 해시와 색인 청구량 37,120 B도 대조했다.
