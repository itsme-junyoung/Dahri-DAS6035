# M3 Pro 18GiB macOS 26 배포 판단 전 실사용성 검증 기록 (4단계)

2026년 12월 14일 / 제품 계획 4단계 / 1~2단계 실기 기록 / 3단계 실기 기록 / M3 Pro 초기 실측

**Apple M3 Pro 18GiB (macOS 26.7.3)에서 다리의 첫 준비, 재진입 응답 시간, 5개 구간 메모리, 압력, 스왑, 모델 전환, 실패 복구, 메뉴 막대↔메인 창 인계, 가역 복원 및 `off` 상태 OCR 색인, 검색 회귀를 실측했습니다.** Apple 기본 경로와 기기 관리, 가역 복원은 18GiB 환경에서 일상 작업을 방해하지 않고 안정적으로 동작했으며, 4B 추가 모델(`qwen3.5:4b`) 활성화 시 발견된 `warn` 압력 자가 잠금 결함 1건(`DEFECT-STAGE4-Q3-LOCAL-WARN-SELF-LOCKOUT`)은 최소 수정 후 단위 테스트와 실기 재검증을 모두 통과했습니다. 반면 앱 번들의 Python/UI 런타임 미내장, 정식 서명, 공증, 자동 업데이트 부재, 16GiB 실기 및 원격 신규 다운로드 미검증으로 인해 **현재 상태는 개발자, 내부 도그푸딩 범위까지만 배포 가능하며 외부 일반 사용자 배포에는 선행 작업이 필요합니다.**

## 1. 검증 환경, 기준 커밋 및 빌드 확인

- **시작 브랜치**: `codex/dahri-macos26-care`
- **기준 커밋**: `0054b47` (`0054b4704fbb5c2d27bce89783f190157ff1c5be`)
- **검증 기기 및 OS**: Apple M3 Pro (`Mac15,6`), 통합 메모리 `18 GiB` (`19,327,352,832 B`, 16KiB 페이지), macOS 26.7.3 (Build `25G342`)
- **도구 체인**: `uv 0.9.18`, Python `3.12.13`, `pnpm 10.33.0`, Apple Swift `6.4.2`
- **격리 원칙**: 모든 실기 검증은 `<TMP_ROOT>` 하위의 격리 `HOME`/`DAHRI_DATA_DIR`, `enable_watcher=false`, `enable_steward=false`, 임시 loopback 포트, 비영구 `WKWebView`(`WKWebsiteDataStore.nonPersistent()`)에서 수행했습니다. 사용자 개인 폴더, 설치본 앱, 기존 로컬 캐시(`<EXISTING_CACHE_DIR>`) 원본은 수정하거나 삭제하지 않았으며, 검증 종료 후 `<TMP_ROOT>` 삭제와 잔여 프로세스 `0`개를 확인했습니다.
- **앱 번들 빌드, 스모크**:
  - `uv sync --frozen --python 3.12 --python-preference only-managed` (55개 패키지) 및 `pnpm --dir packages/dahri-ui install --frozen-lockfile` 통과.
  - `./packages/dahri-mac-helper/scripts/build-app.sh --ad-hoc` 성공: `<REPO_ROOT>/dist/Dahri.app` (`4,268 KiB`, UI 빌드 `1.19s`, Swift 빌드 `16.61s`, `MenuBarLauncher` `3,315,040 B` arm64 / `DahriHelperCLI` `325,616 B` arm64).
  - `codesign --verify --deep --strict --verbose=2 dist/Dahri.app` 통과 (`ad-hoc` 서명, 헬퍼 포함 검증).
  - 격리 스모크 실행 결과 `app_bundle_ok=true`, `daemon_ready=true`, `nonce_minted=true`, `steward_ok=true` 확인 후 임시 디렉터리 정리 및 잔여 프로세스 `0`개 확인.

## 2. 질문 1: 쓰고 싶을 때 바로 대화할 수 있나?

### 2.1 첫 화면 무추론, 무다운로드 확인

새 격리 데이터 디렉터리로 첫 화면(`대화 준비`)을 열었을 때 `GET /api/v1/conversation/provider`는 `provider="apple"`, `apple="available"`, `configured=false`, `pack_installed=false`를 반환했습니다. 클라이언트 fetch 기록과 서버 접근 로그 모두 `/api/v1/conversation` `0`건, `/api/v1/conversation/prepare` `0`건, 모델 pull `0`건이었고 실행 중인 `apple-chat` 프로세스는 `0`개였습니다.

### 2.2 첫 준비 vs 평소 재진입 3경로 및 `(a)` / `(b)` 분리 실측

`POST /api/v1/conversation`은 비스트리밍 단일 JSON을 반환합니다. 따라서:
- **기기 측정 턴**(`맥이 느려졌어`, `메모리부터 보기`, `저장 공간도 봐 줘`)은 언어 모델을 호출하지 않으므로 **(a) 측정값, 버튼 DOM 표시**만 즉시 완료되고 **(b) 모델 설명 완료**는 해당 없음(`N/A`)입니다.
- **모델 설명 턴**(`왜?` 및 자유 한국어 질문)은 HTTP 응답 도착 직후 **(a) 말풍선 DOM 표시**와 **(b) 모델 설명 완료**가 함께 끝납니다(API 완료→DOM 반영 차 `1~5ms`).

| 구분 / 경로 | 측정 전제 조건 | 표본 수 (`n`) | 개별 표본 (ms) | 중앙값 / 범위 (ms) | `(a)` 값, 버튼(또는 말풍선) DOM 표시 | `(b)` 모델 설명 완료 (API / DOM) |
|---|---|---:|---|---|---|---|
| **첫 준비 (`대화 시작`)** | 매 회 새 격리 `DAHRI_DATA_DIR`, 새 데몬, 비영구 `WKWebView`, 한국어 짧은 확인 요청 (`POST /conversation/provider`) | 3 | API: `1,266`, `626`, `644`<br>DOM: `1,269`, `628`, `647` | API `644` (`626~1,266`)<br>DOM `647` (`628~1,269`) | 입력창 활성 중앙값 `647ms` (최초 콜드 `1,269ms`, 후속 `628~647ms`)¹ | 모델 준비 확인 API 중앙값 `644ms` |
| **앱 단독: `맥이 느려졌어`** | 모델 미호출, 선택지 3종 반환 | 3 | API: `5`, `3`, `4`<br>DOM: `8`, `4`, `4` | DOM `4` (`4~8`) | 중앙값 `4ms` (`4~8ms`) | 해당 없음 (모델 미호출) |
| **앱 단독: `메모리부터 보기`** | 모델 미호출, 실시간 메모리 압력, 사용량 + 선택지 4종 | 3 | API: `4`, `3`, `6`<br>DOM: `5`, `4`, `8` | DOM `5` (`4~8`) | 중앙값 `5ms` (`4~8ms`) | 해당 없음 (모델 미호출) |
| **앱 단독: `저장 공간도 봐 줘`** | 모델 미호출, `literal_free_bytes` + 선택지 5종 | 3 | API: `81`, `65`, `73`<br>DOM: `83`, `66`, `74` | DOM `74` (`66~83`) | 중앙값 `74ms` (`66~83ms`) | 해당 없음 (모델 미호출) |
| **측정 후 `왜?` 설명** | 직전 메모리 관찰 기준 `explained_by="model"` | 3 | API: `729`, `677`, `658`<br>DOM: `731`, `679`, `659` | API `677` (`658~729`)<br>DOM `679` (`659~731`) | 중앙값 `679ms` (`659~731ms`, 비스트리밍 동시 표시) | API `677ms` / DOM `679ms` |
| **경로 1-A: 즉시 붙여넣기** | 빈 스레드, 18초 유휴(`apple-chat` 0개) 후 3글자 이상 질문 즉시 붙여넣기, 전송 (`/prepare` 0회) | 3 | API: `833`, `2,145`, `1,192`<br>DOM: `834`, `2,150`, `1,197` | API `1,192` (`833~2,145`)<br>DOM `1,197` (`834~2,150`) | 중앙값 `1,197ms` (`834~2,150ms`) | API `1,192ms` / DOM `1,197ms` |
| **경로 1-B: in-flight `/prepare` 중 즉시 전송** | 18초 유휴 후 첫 글자로 본문 없는 `/prepare` 1회(`0 B`, 완료 `19~24ms`) 시작, `11~15ms` 시점(in-flight)에 전문 붙여넣기, 전송 | 3 | API: `907`, `2,247`, `1,252`<br>DOM: `911`, `2,251`, `1,255` | API `1,252` (`907~2,247`)<br>DOM `1,255` (`911~2,251`) | 중앙값 `1,255ms` (`911~2,251ms`, 전송 비블로킹 확인) | API `1,252ms` / DOM `1,255ms` |
| **경로 2: 타이핑 중 준비 후 전송** | 18초 유휴 후 첫 글자 `/prepare` 1회(`0 B`, `18~20ms`) 발동, `1,062~1,666ms` 타이핑 후 전송 | 3 | API: `567`, `1,853`, `920`<br>DOM: `572`, `1,858`, `924` | API `920` (`567~1,853`)<br>DOM `924` (`572~1,858`) | 중앙값 `924ms` (`572~1,858ms`) | API `920ms` / DOM `924ms` |
| **경로 3-A: `>15초` 유휴 폐기 후 전송** | 첫 글자 `/prepare`로 `apple-chat` 기동 후 `19.5초` 유휴 → 15초 타이머 종료(`apple-chat` 0개, 좀비 0개) 후 문장 완성, 전송(추가 `/prepare` 0회) | 3 | API: `816`, `2,131`, `1,163`<br>DOM: `819`, `2,134`, `1,169` | API `1,163` (`816~2,131`)<br>DOM `1,169` (`819~2,134`) | 중앙값 `1,169ms` (`819~2,134ms`) | API `1,163ms` / DOM `1,169ms` |
| **경로 3-B: `>=60초` 유휴 후 재진입** | 기존 스레드 직전 턴 완료 후 `65.0초` 유휴(`apple-chat` 0개) 후 질문 붙여넣기, 전송 (`/prepare` 0회) | 3 | API: `2,062`, `964`, `892`<br>DOM: `2,067`, `968`, `894` | API `964` (`892~2,062`)<br>DOM `968` (`894~2,067`) | 중앙값 `968ms` (`894~2,067ms`) | API `964ms` / DOM `968ms` |

¹ 자동화 러너가 비활성 백그라운드 `NSWindow`(accessory policy)로 실행되어 macOS 키 윈도우 포커스(`document.activeElement`)는 별도 측정 대상에서 제외하고, `.chat-setup` 해제 및 `textarea` 활성(`!readOnly && !disabled`) 시각을 DOM 준비 완료로 기록했습니다.

- **응답 시간 해석 시 주의**: 경로 1-A, 1-B, 2, 3-A의 두 번째 표본(캐시 정리 전 확인 질문)은 답변이 여러 문단으로 길게 생성되어 모든 경로에서 `1,853~2,251ms`가 걸렸습니다. 동일 질문 기준 타이핑 사전 준비(경로 2)는 사전 준비 없는 즉시 붙여넣기(경로 1-A)보다 `266~292ms` 빨랐습니다. 단일 최솟값(`567ms`)으로 전체 체감 속도를 대표하지 않으며, 실제 체감은 질문, 응답 길이에 따라 약 `0.6~2.3초` 범위로 나타났습니다.

### 2.3 긴 입력(2,000자), 최근 문답(2쌍, 1,200자), 4,096토큰 한도 검증

| 검증 항목 | 입력 조건 | 실제 결과 |
|---|---|---|
| **2,000자 초과 입력 차단 및 초안 보존** | 웹 UI 입력창에 `2,005자` 입력 후 전송 시도 | 전송 버튼 비활성화(`disabled=true`, `aria-invalid="true"`), API 호출 `0`건, 안내 `"질문이 2,000자를 넘었어요. 조건이 잘리지 않도록 나눠서 보내 주세요."`, `2,005자` 초안 원문 100% 보존 |
| **최근 문답 2쌍, 1,200자 제한** | 대화 이력 `3쌍`(총 `2,155자`)과 질문 전달 | HTTP 200 정상 응답 (`1,483ms`, 초과 이력 잘라내고 정상 답변) |
| **4,096토큰 한도 / 이력 초과 시 `past` 제거** | 직접 도우미 호출(이력 `5,200자`) 및 API 종단간(이력 `1,100자` + 질문 `981자`) | 직접 호출 `state="available"` 정상 답변, API HTTP 200 정상 답변(`past` 제거 복구 확인) |
| **4,096토큰 한도 / 단일 질문 초과 (`E_CHAT_LENGTH`)** | 고밀도 한국어 토큰 `1,980자` 단일 질문 전송 | 직접 도우미 `state="too_long"` 반환 → 웹 UI HTTP 200 `kind="unavailable"` (`107ms`), 안내 `"긴 질문입니다. 두 문장으로 나눠 주세요."`, 버튼 `"다시 보내기"`, `1,980자` 초안 원문 100% 보존 |

## 3. 질문 2: 다른 작업을 방해하지 않나? (M3 Pro 18GiB 5개 구간 메모리 실측)

일반 macOS 데스크톱 세션(기준선 부하 평균 `{1.46, 1.72, 2.17}`, 측정 시작 전 Dahri 데몬, Ollama 미실행)에서 5개 구간의 시스템 사용 메모리(`active + wired + compressed`), `memory_pressure` 등급, 여유율, 스왑 사용량, 프로세스별 RSS를 측정했습니다.

| 구간 | 시점 / 상태 | 시스템 사용 메모리 (`GiB`) | 메모리 압력 (여유율) | 스왑 사용량 (`MiB`) | `dahri` 데몬 RSS (`MiB`) | `DahriHelperCLI` mutator / `apple-chat` (`MiB`) | `WKWebView` / `ollama serve` / `ollama runner` (`MiB`) |
|---|---|---:|---|---:|---:|---|---|
| **구간 1** | 호스트 기준선 (앱 실행 전) | `12.139` | `normal` (`57%`) | `1,140.38` (기준) | `0` | `0` / `0` (0개) | `0` / `0` / `0` |
| **구간 2** | 앱 기동 유휴 (첫 화면, 무추론) | `12.190` | `normal` (`57%`) | `1,140.38` (`+0.00`) | `100.25` | `11.22` / `0` (0개) | `70.36` / `0` / `0` |
| **구간 3** | Apple 연속 대화 중 (4턴: 느려짐→메모리→`왜?` 709ms→저장 공간) | `12.819` | `normal` (`50%`) | `1,140.38` (`+0.00`) | `71.97~72.00` | `13.06~13.19` / 실행 중 피크 `19.17` (완료 후 `0`) | `76.25~76.30` / `0` / `0` |
| **구간 4-a** | Apple 대화 종료 후 20초 유휴 | `11.705` | `normal` (`59%`) | `1,140.38` (`+0.00`) | `71.97` | `13.19` / `0` (0개) | `76.20` / `0` / `0` |
| **구간 4-b** | Apple 대화 종료 후 60초 유휴 | `11.745` | `normal` (`59%`) | `1,140.38` (`+0.00`) | `71.97` | `13.19` / `0` (0개) | `76.20` / `0` / `0` |
| **구간 5-0** | 기존 Ollama 연결 전 유휴 (`serve`만 실행) | `11.967` | `normal` (`59%`) | `1,140.38` (`+0.00`) | `98.94` | `0` / `0` | `0` / `28.38` / `0` |
| **구간 5-a** | 기존 Ollama (`qwen3.5:4b`) 한국어 대화 직후 (`1,465.4ms`) | **`14.858`** | **`warn` (`28%`)** | **`1,297.44` (`+157.06`)** | `87.95` | `10.38` / `0` | `0` / `31.36` / **`3,543.27`** (`size_vram` 약 `3.00 GiB`) |
| **구간 5-b** | Ollama 대화 후 `65.03초` 유휴 (자동 언로드, `/api/ps` 0개) | `11.930` | `normal` (`53%`) | `1,297.44` (유지) | `87.92` | `10.38` / `0` | `0` / `31.36` / `0` |
| **구간 5-c** | Ollama 서버 종료 후 | `11.960` | `normal` (`53%`) | `1,297.44` (유지) | `87.92` | `10.38` / `0` | `0` / `0` / `0` |

- **Apple 기본 경로 평가**: M3 Pro 18GiB에서 Apple 경로는 유휴, 연속 대화, 종료 후 전 구간 `memory_pressure="normal"`(여유 `50~59%`)을 유지했고 스왑이 전혀 늘지 않았습니다. `apple-chat` 도우미는 응답 중 `19.17 MiB`를 사용한 뒤 턴 완료와 15초 유휴 타이머에서 즉시 종료(`0`개, 좀비 `0`개)되었습니다.
- **4B 로컬 모델 경로의 메모리 부담**: `qwen3.5:4b` 적재 시 `ollama runner` / `llama-server` RSS가 약 `3.46~3.66 GiB`를 점유해 M3 Pro 18GiB에서도 호스트 메모리 여유율이 `28~33%`까지 떨어지며 `warn` 압력과 스왑 `+157.06 MiB`를 유발했습니다. 60초 유지 만료 후 언로드되면 `normal`로 회복됩니다.
- **16GiB 지원 한계 명시**: 위 측정은 모두 **18GiB 기기**의 결과입니다. 18GiB에서도 4B 모델 적재 시 `warn` 경계에 닿았으므로 **이 결과로 16GiB 기기 지원을 주장할 수 없으며**, 16GiB 지원 여부는 실제 16GiB Mac에서 별도로 측정해야 합니다.

## 4. 질문 3: 새 Mac과 기존 사용자가 모두 시작할 수 있나?

### 4.1 Apple 경로 상태 분기 및 장애 복구

- **실제 `available`→`off` 전환**: `대화 시작`(`794.9ms`) 후 한국어 응답(`644.8ms`)을 확인하고 `자유 대화 끄기`로 `provider="off"` 전환 뒤 재진입했을 때 오류 배너, 경고가 `0`건이었습니다. `기본 기능으로 시작`(`off`) 상태에서도 버튼만으로 저장 공간 점검→상세→임시 보관→복원 전 과정을 오류 배너 `0`건으로 완주했습니다.
- **모의 Apple 상태 4종 (`preparing`, `disabled`, `unsupported`, `language`)**: 4개 상태 모두 `<progress>` 요소 `0`개, 가짜 진행률 `%` 없음, `대화 시작` 버튼 미노출을 확인했고, 상태별 한국어 안내 문구와 대안 버튼(`다시 확인`, `추가 대화 모델 알아보기`, `기본 기능으로 시작`, `이미 쓰는 Ollama 연결하기`)이 설계와 일치했습니다.
- **`ProjectCare` 상세가 열린 상태의 장애 복구**:
  - **모드 A (모델 `unavailable`)**: 작성 중이던 한국어 초안과 열린 `ProjectCare` 상세가 그대로 유지되었고, `"Apple Intelligence로 답변을 받지 못했습니다. 설정에서 준비 상태를 확인해 주세요."` 안내와 수동 `"다시 보내기"` 버튼만 표시되었습니다. 3초 대기 중 자동 재전송 `0`건(`POST /conversation` 1회), `/decide` 호출 `0`건, DB `action_batches` `0`건이었습니다.
  - **모드 B (연결 차단)**: 초안, 상세 보존, `"다리에 연결할 수 없습니다. 잠시 후 다시 보내 주세요."` 안내, `"다시 보내기"` 버튼 표시, 자동 재전송 `0`건, `/decide` `0`건이었습니다.

### 4.2 기존 Ollama 재연결 및 오류 복구

기존 로컬 캐시(`<EXISTING_CACHE_DIR>`, `ollama 0.40.22`, `qwen3.5:4b`, `qwen3-vl:4b`)를 읽기 전용으로 연결해 검증했습니다.

- **무다운로드, 2단계 연결, 설정 격리**:
  - `inspect` 호출(API 및 UI) 후 `/api/ps` 적재 모델 `0`개, 전후 로컬 캐시 blob `14`개(`6,660,795,737 B`) 및 manifest SHA-256 완전 일치로 추가 다운로드 `0`건을 확인했습니다.
  - 1단계 응답 확인(`apply=false`, `3,632.6ms`) 동안 활성 공급자는 `apple`로 유지되었고, 2단계 적용(`apply=true`, `323.8ms`) 후 `provider="ollama"`, `model="qwen3.5:4b"`로 전환되었습니다. digest 불일치 요청은 HTTP 400(`"모델이 바뀌었습니다. 목록을 다시 확인해 주세요."`)으로 거절되었습니다.
  - 연결 전후 W1/VLM/임베딩 설정(`active_profile="compact-qwen-4b-q4"`, `active_model="qwen3-vl:4b"`, `ollama_base_url="http://127.0.0.1:11434"`, `omlx_base_url="http://127.0.0.1:8000/v1"`, `embed_models`)은 전혀 바뀌지 않았습니다.
- **오류 복구 5종 (전 항목 `config.toml` SHA-256 및 활성 공급자 100% 보존)**:

| 오류 시나리오 | 실제 응답 / 동작 | 기존 설정, `config.toml` 보존 |
|---|---|---|
| (a) 닫힌 포트 연결 | `inspect` HTTP 503 (`E_LOCAL_INFERENCE_UNAVAILABLE`), `connect` `verified=false`, `applied=false` | 100% 보존 |
| (b) Dahri 제어 평면 자체 포트 입력 | `inspect`/`connect` 모두 HTTP 400 (`"Dahri 제어 평면 포트(...)는 모델 엔진 주소로 사용할 수 없습니다."`) | 100% 보존 |
| (c) 없는 모델 태그 요청 | `apply=false` `verified=false`, `apply=true` HTTP 400 (`"이 주소와 모델을 다시 확인해 주세요."`) | 100% 보존 |
| (d1) 서버 중단 중 채팅 | HTTP 200 `kind="unavailable"`, `"로컬 모델에 연결할 수 없습니다. 파일 검색과 소식 검토는 계속 사용할 수 있습니다."` | 100% 보존 |
| (d2) 오답 모델 응답 검증 | `connect` `verified=false`, `applied=false` (`"로컬 모델의 응답을 확인하지 못했습니다..."`) | 100% 보존 |

### 4.3 추가 모델(`conversation_pack`, `qwen3.5:4b`) 거절, 중단, 재시작, 캐시 재사용

- **`나중에` 거절**: 확인 화면에 다운로드 용량(`약 3.5GB`), 필요 디스크 여유 공간(`4.5GB 이상`), 취소 방법(`내려받기 취소`)이 모두 표시됨을 확인했습니다. `나중에` 선택 후 네트워크 요청 `0`건, `local-chat/` 디렉터리 미생성, 기존 공급자(`apple`) 유지를 확인했습니다.
- **엔진 다운로드 중 취소 (루프백 아카이브)**: 빈 본문(`{}`) 및 공백 `started_at` 취소 요청은 HTTP 400으로 거절되고, 다른 `started_at`은 `cancelled=false`로 무시되었습니다. 일치하는 `started_at` 취소 시 `cancelled=true`, `phase="cancelled"`, 임시 추출 디렉터리(`tempfile.TemporaryDirectory`), `local-chat/` 항목 `0`건, `ollama` 프로세스 `0`개로 정리되었습니다.
- **모델 스트림 중 `WKWebView` 취소 (루프백 스트림)**: 진행 화면(`대화 모델을 받고 있어요. 현재 파일 8%`)에서 `내려받기 취소` 클릭 시 전용 `ollama serve` 프로세스가 종료(`0`개)되고 `phase="cancelled"`, `pack_installed=false`, 기존 공급자가 유지되었습니다.
- **재시작 및 로컬 캐시 재사용 (원격 수 GB 신규 다운로드 `NOT_RUN`)**: 기존 로컬 캐시를 APFS 복제해 재사용 설치를 완료하자 `OptionalChat.installed == True`가 되었고 대기 유휴 상태에서 전용 `ollama` 프로세스가 자동 종료(`0`개)됨을 확인했습니다. 다만 이 경로에서 M3 Pro 18GiB 실기 결함 1건을 발견해 수정, 재검증했습니다(6.1절).

## 5. 질문 4: 설치한 앱에서도 안전한가?

### 5.1 메뉴 막대 ↔ 메인 `WKWebView` 인계 및 합성 빌드 캐시 임시 보관, 복원

`<TMP_ROOT>/workspace/synth-project`에 실할당 `530.01 MiB`(`node_modules` `270.0 MiB` + `.build` `260.0 MiB`, `st_blocks * 512 >= 512 MiB`) 합성 프로젝트를 구성하고, 실제 `MenuBarLauncher` 코드와 비영구 `WKWebView`(`HttpOnly` `dahri_session` 쿠키 부트스트랩), 격리 라이브 데몬 및 `DahriHelperCLI`로 전 과정을 검증했습니다.

- **(a) 양방향 한국어 초안 동기화**: 메뉴 막대→메인 창 초기 인계, 메뉴 막대→메인 창 실시간 수정, 메인 창→메뉴 막대 역방향(`ConversationBridge` `save`) 동기화 세 경로 모두 한글 문자열 100% 일치를 확인했습니다.
- **(b) `[지금 점검]` → 빠른 승인 미노출 → 자연어 `"응"` 안전 차단 → `[자세히 보기]` 인계**:
  - 저장 공간 확인 후 `[지금 점검]`(`POST /api/v1/storage/xray/refresh?reading_id=...`)으로 `synth-project` 제안(`proposal_id`)이 생성되었습니다.
  - 메뉴 막대 빠른 대화(`QuickConversationView.swift:188-204`)는 `자세히 보기`, `왜?`, `다시 측정`, `메모리 보기`만 노출하며 `/decide` 엔드포인트와 빠른 승인 버튼이 없습니다(헤드리스 `prohibited` 정책 제약으로 SwiftUI AX 자식 노드 대신 라이브 `QuickConversation` 상태, 소스 분기, 런타임 `"응"` 전송을 교차 검증).
  - 자연어 `"응"` 전송 시 응답 `"파일은 아직 옮기지 않았습니다. 대상과 위치를 확인한 뒤 ‘이번만 임시 보관’을 눌러 실행해 주세요."`와 함께 `/decide` 호출 `0`건, 원본, 캐시 파일 `st_ino`/`st_dev`/SHA-256 무변경, `action_batches`/`undo_ledger` `0`건, 동일 `careItemId`+`careDetailOpen=true` 인계를 확인했습니다.
  - `[자세히 보기]`(`openCareProposal`)로 정확히 동일 `proposalId`의 `ProjectCare` 상세(원래 위치 `<TMP_ROOT>/workspace/synth-project`, 임시 보관 위치 `<TMP_ROOT>/data/quarantine`, 대상별 경로, 크기, 버튼 `이번만 임시 보관`, `그대로 두기`, `상세 닫기`, 상투적 문구 `0`건)가 열렸습니다.
- **(c) `[이번만 임시 보관]` 승인, SQLite, 디스크 대조 및 (d) 후속 질의, 복원, 재질문**:

| 단계 | 화면 표시 / 대화 응답 | SQLite 원장, 이력 상태 | 디스크 (`st_dev=16777234`, `st_ino`, SHA-256) |
|---|---|---|---|
| **승인 직후 (`apple`)** | `빌드 캐시 2개를 임시 보관했습니다.` + `[되돌리기]` | `B-20261214-2a929e7a`: `action_batches=VERIFIED`, `undo_ledger=VERIFIED`(2건), `steward_cleanup_runs=succeeded`(`reclaimed_bytes=0`), `mac_care_items=done` | `package.json`, `src/main.js` 무변경; `node_modules`, `.build` 및 내부 센티널, 페이로드 동일 볼륨 격리 이동, `st_ino`, SHA-256 100% 일치 |
| **보관 중 `"아까 어떻게 됐어?"`** | `"synth-project의 빌드 캐시 2개 (530.0 MiB)를 임시 보관했습니다. 같은 디스크에 보관했으므로 여유 공간은 늘지 않았습니다."` | `done` / `VERIFIED` 실시간 조회 일치 | 격리 유지 |
| **`[되돌리기]` 실행 후** | `원래 위치로 되돌렸습니다.` | `action_batches=ROLLED_BACK`, `undo_ledger=ROLLED_BACK`(2건), `mac_care_items=restored`, `/api/v1/care/history` `restored` 일치 | 격리 경로 제거, 원본 9개 항목(소스+캐시 디렉터리, 파일) `st_ino`/`st_dev`/SHA-256 100% 복원 일치 |
| **복원 후 `"아까 어떻게 됐어?"`** | `"synth-project의 빌드 캐시 2개는 원래 위치로 되돌렸습니다."` | `restored` / `ROLLED_BACK` 실시간 조회 일치 | 복원 상태 유지 |
| **(e) `off` 모드 버튼 전용** | 오류 배너 `0`건으로 점검→상세→임시 보관→복원 완주 | `B-20261214-5df01d38`: `VERIFIED` → `ROLLED_BACK`, `reclaimed_bytes=0`, `restored` | 전 항목 `st_ino`/`st_dev`/SHA-256 100% 일치 |

### 5.2 `off` 상태 한글 PNG OCR 색인, 검색 회귀

`provider="off"`, 승인 규칙 `0`건, 실행 중인 로컬 LLM `0`개 상태에서 합성 한글 PNG(`<TMP_ROOT>/inbox/regression-note-2026.png`, 문구 `"회귀분석 실습 요약 2026"`)에 `POST /api/v1/scan`을 실행했습니다.

- **스캔 응답**: HTTP 202 (503 아님), `status="INDEXED_ONLY"`, `indexed_count=1`, `pending_count=0`.
- **파일, 원장 무변경**: 원본 PNG의 `st_ino`, `st_dev`, 크기(`44,780 B`), SHA-256이 완전 일치했고, 신규 `action_batches`, `undo_ledger`는 `0`건이었습니다.
- **OCR 및 검색 조회**: Apple Vision OCR(`perception_tier=1`)이 `"회귀분석 실습 요약 2026"`을 정확히 추출했고, `GET /api/v1/search?q=회귀분석`에서 `1`건(`mode="lexical_only"`, `162ms`, `trigram`, `hangul_2gram`) 및 대화 검색에서 `1`건(`"이 Mac에서 자료 1개를 찾았어요."`)이 정상 반환되었습니다.

### 5.3 정식 서명, 공증, Python 번들링, 자동 업데이트 구조적 준비도 감사

`Info.plist`, `MenuBarLauncher.swift`, `app.py`, `build-app.sh`, `sign-persistent.sh` 및 `codesign -dv` 출력에 대한 정적 감사 결과, 현재 `dist/Dahri.app`은 **로컬 개발자 워크스페이스 전용 번들**이며 외부 사용자 배포 준비가 되어 있지 않습니다(`ready_for_external_end_user_distribution = false`).

| 배포 영역 | 현재 구현 상태 (정적 감사 결과) | 외부 사용자 배포 준비 여부 |
|---|---|---|
| **런타임 자체 완결성** | `Contents/MacOS/MenuBarLauncher`, `Contents/Helpers/DahriHelperCLI`만 내장(`arm64` thin). Python 런타임, `dahri-core` `.venv`, 웹 UI 빌드(`packages/dahri-ui/dist`) 미내장 | **미준비** / 외부 Mac에서 실행 불가 |
| **경로 의존성 (`Info.plist` / 런처)** | `Info.plist`의 `DahriWorkspaceRoot`에 빌드 머신의 로컬 저장소 경로(`<REPO_ROOT>`)가 박힘. `MenuBarLauncher.swift:985-1003`과 `app.py:343-345`가 외부 저장소/`.venv` 경로에 의존 | **미준비** / 로컬 경로 의존성 제거 필요 |
| **코드 서명, Hardened Runtime** | `build-app.sh`/`sign-persistent.sh`가 inside-out 서명과 `--ad-hoc`/`--self-signed`/`--identity`를 지원하나 `--options runtime`(Hardened Runtime), `--timestamp`, entitlements plist 없음. 앱과 `DahriHelperCLI`가 동일한 번들 식별자로 서명됨 | **미준비** / Developer ID, Hardened Runtime, 헬퍼 식별자 분리 필요 |
| **공증, 스테이플링, 패키징** | `notarytool` 공증, `stapler` 스테이플링, `.dmg`/`.pkg` 설치 패키지 스크립트 없음 | **미준비** / Gatekeeper 통과 불가 |
| **자동 업데이트** | 앱 자체 업데이트 메커니즘(Sparkle 등) 없음 | **미준비** / 배포 후 패치 전달 경로 없음 |

## 6. 발견, 수정한 결함 및 선별 자동 테스트 결과

### 6.1 발견, 수정한 실기 결함 (`DEFECT-STAGE4-Q3-LOCAL-WARN-SELF-LOCKOUT`, High)

- **발견 맥락**: M3 Pro 18GiB에서 추가 모델(`provider="local"`, `qwen3.5:4b`)을 활성화하면 `llama-server`가 `3,462~3,657 MiB`를 점유해 호스트 메모리 여유율이 `28~33%`로 내려가며 macOS `memory_pressure`가 `normal`→`warn`(code 2) 경계를 넘습니다.
- **수정 전 결함 증상**: `_can_prepare(state)`가 `host.memory_pressure == "normal"`을 요구하면서 두 가지 자가 잠금이 발생했습니다.
  1. 방금 정상 기동한 `provider="local"`에 즉시 채팅(`POST /api/v1/conversation`) 시 `_chat_model`이 `E_HOST_BUSY` 없는 `LocalInferenceUnavailableError`를 던져 `7.5ms` 만에 `kind="unavailable"` + 오해 소지 문구(`"대화 모델을 열 수 없습니다. 설정에서 연결을 확인해 주세요."`)로 차단.
  2. `provider="local"`이 `3.55 GiB`를 점유해 `warn`을 유발한 상태에서 `provider="apple"` 전환(`POST /api/v1/conversation/provider`) 시 `local` 프로세스를 닫기 전에 `_can_prepare`가 먼저 실패해 HTTP 503으로 전환 차단(`off` 전환만 가능).
- **적용한 최소 수정 (3개 파일, 스키마, 리팩터링 변경 없음)**:
  - `packages/dahri-core/src/dahri_core/models/optional_chat.py`: `OptionalChat.running` 프로퍼티 추가.
  - `packages/dahri-core/src/dahri_core/api/routes_conversation.py`:
    - `select_chat`: 진행 중인 pull이 없는 `local → apple` 전환 시 `OptionalChat.close()`로 ~3.55GiB를 먼저 해제하고 최대 `0.6초`(0.15초 × 4회, 통과 즉시 종료) 압력 회복을 확인한 뒤 `_can_prepare` 검사.
    - `_chat_model`: `OptionalChat`이 미기동(`running is not True`)일 때만 `_can_prepare`로 새 준비를 미루며 `details={"subcode": "E_HOST_BUSY"}` 명시.
    - `converse`: `E_HOST_BUSY` 수신 시 연결 고장 문구 대신 `"Mac의 부하가 줄어들 때까지 답변을 미룹니다. 파일 검색과 소식 검토는 계속 사용할 수 있습니다."` 반환.
  - `tests/unit/test_conversation.py`: 회귀 테스트 `test_local_pack_warn_pressure_reuses_running_pack_defers_cold_start_and_allows_apple_escape` 추가.
- **수정 후 M3 Pro 18GiB 실기 재검증 결과 (전체 통과)**:
  - `provider="local"` 활성화 직후(호스트 라이브 거버너) 한국어 대화 `1,113.1ms` 정상 응답, `warn` 압력 조건에서도 이미 실행 중인 `local` 한국어 대화 `706.6ms` 정상 응답.
  - `warn` 상태에서 `local → apple` 전환 HTTP 200(`1,678.5ms`), 전용 `ollama` 프로세스 `0`개 종료, 호스트 압력 `normal (45% 여유)` 회복.
  - 미기동(`running=False`) + `warn` 조건에서 부하 지연 문구 반환 및 `ollama` 프로세스 미기동(`0`개) 확인.

### 6.2 선별 자동 테스트 결과

| 검증 범위 | 실행 명령 | 결과 | 비고 |
|---|---|---|---|
| Python 린트 | `uv run ruff check packages/dahri-core/src/dahri_core/models/optional_chat.py packages/dahri-core/src/dahri_core/api/routes_conversation.py tests/unit/test_conversation.py` | **통과** (`0 errors`) | 수정 3개 파일 |
| Python 타입 검사 | `uv run mypy packages/dahri-core/src/dahri_core/models/optional_chat.py packages/dahri-core/src/dahri_core/api/routes_conversation.py` | **통과** (`0 errors`) | 수정 소스 2개 파일 |
| Python 단위 테스트 | `uv run pytest -q tests/unit/test_conversation.py tests/unit/test_mac_care_projects.py tests/unit/test_mac_care_service.py tests/unit/test_prepared_cleanup.py` | **66 passed, 0 failed** | `test_conversation` 21, `test_mac_care_projects` 5, `test_mac_care_service` 8, `test_prepared_cleanup` 32 |
| 웹 UI 단위 테스트 | `pnpm --dir packages/dahri-ui exec vitest run src/__tests__/personal_home.test.tsx src/__tests__/mac_care.test.tsx` | **69 passed, 0 failed** (`6.25s`) | `personal_home` 42, `mac_care` 27 |
| Swift 단위 테스트 | `swift test --package-path packages/dahri-mac-helper --filter ConversationTests` | **5 passed, 0 failed** (`0.372s`) | 메뉴 막대 인계, 빠른 승인 미노출, 비영구 WebKit 인계 포함 |

## 7. 실제 확인 / 모의, 로컬 캐시 확인 / 미확인 구분

| 구분 | 포함 항목 |
|---|---|
| **실제 확인 (M3 Pro 18GiB, macOS 26.7.3)** | `build-app.sh --ad-hoc` 빌드, 서명 검증, 격리 스모크, 첫 화면 무추론, 무다운로드, Apple Intelligence 콜드 `대화 시작`(n=3), 기기 측정/`왜?`, 재진입 3경로(1-A/1-B/2/3-A/3-B, 각 n=3), 15초 타이머 종료, 2,005자/2쌍, 1,200자/4,096토큰 한도, M3 Pro 18GiB 5개 구간 시스템 메모리, 압력, 스왑, 프로세스별 RSS, Apple `available`→`off` 전환, 기존 Ollama `0.40.22` 무다운로드 연결, 오류 복구 5종, 65초 자동 언로드, `DEFECT-STAGE4-Q3-LOCAL-WARN-SELF-LOCKOUT` 수정 후 실기 재검증, `MenuBarLauncher`+비영구 `WKWebView` 양방향 초안 동기화, 빠른 승인 미노출, 자연어 `"응"` 무변경, `530.01 MiB` 합성 캐시 임시 보관 및 동일 inode/SHA-256 복원, `off` 버튼 전용 흐름, `off` 상태 한글 PNG Vision OCR 색인(`INDEXED_ONLY`) 및 검색 회귀, 선별 자동 테스트 140건 |
| **모의, 로컬 캐시 확인** | Apple 상태 4종(`preparing`, `disabled`, `unsupported`, `language`) 모의 응답 UI 검증, `ProjectCare` 열린 상태의 모델 `unavailable`, 연결 차단 장애 복구, 추가 모델(`qwen3.5:4b`)의 루프백 아카이브/스트림 취소 및 기존 로컬 캐시(`<EXISTING_CACHE_DIR>`) APFS 복제 재사용, `warn` 압력 미기동 지연 분기 일부 모의 조건, 단위 테스트(`InMemoryFakePlatformAdapter`, Vitest 모의) |
| **미확인 (이번 검증 범위 밖)** | **16GiB RAM 기기 실기 측정**(Apple 및 4B 로컬 모델 압력, 스왑), **추가 모델 실제 원격 인터넷 수 GB 신규 다운로드, 중단, 재개**, Developer ID 정식 서명, Hardened Runtime, Apple 공증(`notarytool`)/스테이플링, Gatekeeper 실행, Python/venv/UI 번들 내장 후 깨끗한 외부 Mac 첫 실행, 실제 macOS TCC 팝업 승인 및 앱 자동 업데이트 경로, 장시간(수 시간~수 일) 상주 실행 및 실제 사용자 개인 프로젝트 적용 |

## 8. CTO 배포 판단 근거

### 지금 배포 가능한 범위: 내부, 개발자 파일럿 (조건부 Go)

- **적용 대상**: 로컬 저장소와 `.venv`가 구성된 Apple Silicon Mac (macOS 26, **18GiB 이상 RAM**)에서의 내부 도그푸딩 및 평가자 시연.
- **근거**: Apple Intelligence 기본 대화, 기기 관찰, 가역 빌드 캐시 임시 보관/복원, `off` 상태 OCR 색인 및 검색이 M3 Pro 18GiB 실기에서 결함 없이 동작했고, 4B 추가 모델 활성화 시 발견된 `warn` 압력 자가 잠금 결함도 수정, 재검증을 마쳤습니다.

### 외부 일반 사용자 배포 전 필수 선행 조건 (현시점 외부 배포 No-Go)

1. **앱 번들 자체 완결화**: Python 런타임, `dahri-core`, `packages/dahri-ui/dist`를 `Dahri.app` 내부에 패키징하고, `Info.plist`의 `DahriWorkspaceRoot` 로컬 저장소 경로 의존성을 제거해야 합니다.
2. **Apple 배포 신뢰 파이프라인 구축 및 깨끗한 Mac 실기 검증**: Developer ID Application 서명, `--options runtime`(Hardened Runtime), `--timestamp`, entitlements plist, `DahriHelperCLI` 전용 번들 식별자 분리, `notarytool` 공증, `stapler` 스테이플링, `.dmg`/`.pkg` 패키징 및 자동 업데이트 메커니즘을 구현한 뒤 저장소가 없는 깨끗한 Mac에서 Gatekeeper, TCC 첫 실행을 확인해야 합니다.
3. **16GiB RAM 실기 검증**: M3 Pro 18GiB에서도 `qwen3.5:4b` 적재 시 `warn` 압력과 스왑 증가가 관찰되었습니다. 16GiB 지원을 표방하기 전에 실제 16GiB 기기에서 Apple 기본 경로와 추가 모델 경로의 메모리 압력, 스왑, 전환 안정성을 실측해야 합니다.
4. **원격 모델 신규 다운로드 실기 검증**: 실제 외부 네트워크에서 약 3.5GB 추가 모델 신규 다운로드, 중단, 재개, 해시, 디스크 공간 부족 오류 처리를 1회 이상 확인해야 합니다.
