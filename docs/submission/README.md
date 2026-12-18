# 따리 기말 프로젝트 평가 자료

연세대학교 정보대학원 DAS6035 / 2026년 12월 17~18일 KST / Apple M5 Max 128 GiB 및 M3 Pro 18 GiB / macOS 26.7.3

[보고서 PDF](Dahri-DAS6035.pdf) | [코드 링크가 있는 원문](../DAS6035_FINAL_EVAL_AND_SUBMISSION_REPORT.md) | [사용 안내](../USER_GUIDE.md) | [실행 순서](../../README.md#실행방법)

## 지금 정리와 증가 제안

[화면 전](../assets/clean-now/home.png) · [화면 후](../assets/clean-now/result.png) · [검증 기록](../reports/CLEAN_NOW_CHECKS.md) · [구현 기준](../plan/CLEAN_NOW.md)

개편한 홈은 정리할 캐시를 먼저 표시하고 사용자가 한 번 누르면 선별한 파일을 영구 삭제한다. 증가 제안은 읽기 전용이며 프로젝트 이동과 복원은 별도의 선택을 받는다. [Mole 항목별 조사](../reports/MOLE_CLEAN.md)는 제품 판단 기준이다. 조사표의 모든 작업을 구현한 것으로 해석하지 않는다.

## 기존 제출본의 평가 항목

[기존 PDF](Dahri-DAS6035-original.pdf)와 [개편 직전 소스](https://github.com/itsme-junyoung/Dahri-DAS6035/tree/75369552e944313f8f4465db7d44db4a6827a216)를 보존했다. 아래부터는 당시 프로젝트 캐시 이동과 복원, 대화 및 모델 평가 자료다.

| 질문 | 확인할 자료 |
|---|---|
| 왜 이 폴더만 추천했나? | [첫 행의 보호 사유](../../evals/results/submission-1217/cache.jsonl)와 [추천 전후 비교](TRAJECTORY.md#무엇을-추천했나)를 본다. 내부 최근 수정과 설치 기록 누락은 보호한다. 반복해서 다시 생긴 캐시는 기본 선택만 해제한다. |
| 승인한 항목만 옮겼나? | [두 번째와 세 번째 행](../../evals/results/submission-1217/cache.jsonl)의 선택, 보존, 원장 상태를 [검증 코드](../../evals/cache_walkthrough.py)와 대조한다. 같은 디스크에 옮긴 260 MiB는 회수량에 넣지 않는다. |
| 원래대로 돌아왔나? | [마지막 행](../../evals/results/submission-1217/cache.jsonl)에서 복원 한 건과 일치한 파일 일곱 개를 구분한다. 실제 대기함 비우기와 여유 공간 변화 측정은 하지 않았다. |

## 12월 18일 M5 Max에서 Qwen3.5 4B 확인

[설치 동의](../../evals/results/qwen-1218/consent.png) | [다운로드 완료](../../evals/results/qwen-1218/installed.png) | [첫 답변](../../evals/results/qwen-1218/initial.png) | [수정 후 답변](../../evals/results/qwen-1218/retest.png) | [시간, 파일 해시, 모델 출력](../../evals/results/qwen-1218/checks.json)

- `67f9118`에서 빈 임시 홈으로 시작했다. 받기를 누른 뒤 전용 Ollama 0.40.22와 모델을 받는 데 약 16분 47초가 걸렸다. 모델 파일 합계는 3,324,175,492바이트다. 응답을 확인한 뒤 로드된 모델은 `qwen3.5:4b` 한 개였다. 양자화는 Q4_K_M, 문맥 길이는 4,096이었다.
- 별도 서명한 개발 앱의 기동, 서버 연결, 상태 조회와 인증을 확인했다. 화면은 Chrome에서 로컬 서버에 연결했다. 설치된 앱의 네이티브 창은 시험하지 않았다. 변경 후 서버를 재시작해 활성화 유지와 PDF 정리 미리보기를 확인했다.
- [대화 지시](../../packages/dahri-core/src/dahri_core/workers/inference_worker.py)를 고친 `a2b8ce8`에서 응답 확인을 다시 통과했다. 무지개를 묻는 한 문항에 한자가 섞이지 않았다. 중간 수정에서 부정확한 답과 한자 혼용도 관찰했다. 같은 문항을 조정에 사용해 일반화 성능 평가에서는 제외했다.
- [실제 파일 검사](../../tests/security/test_seatbelt.py)는 시험용 PDF와 JPEG로 진행했다. [T33](../../tests/integration/test_demo_quickstart_e2e.py)은 전용 모델 복사본으로 데모를 준비했다. 이후 API는 모의 추론을 사용했고 파일 이동, 복원, 해시 대조는 실제 macOS 파일에서 수행했다. 데모 준비 16.89초, 진단 7/7, 검색 2ms, 보호 검사 5/5, 초기화 0.88초였다.

## 제출 버전과 P2 검증

12월 17일 실기 평가의 기준은 #258을 병합한 `5b634179017c1c60a232e5b3ad68dd631f6eced8`이다. 검사한 `693d1be51b0324bd2c59f8add6250d2b447c5d52`와 전체 Git 트리가 같다. 18일에 적용한 Qwen3.5 4B 전용 설치 절차는 [사용 안내](../USER_GUIDE.md#ai-기능-켜기)에서 확인할 수 있다.

- 홈과 수동 정리에서 빠르게 다시 쌓인 캐시를 같은 기준으로 추천한다. 한 번이면 기본 선택을 유지하고 두 번 이상이면 해제한다. 사용자의 30일 제외 설정이 우선한다.
- 승인 직전 검사를 통과하지 못해 이동을 시작하지 않은 경우에는 해당 프로젝트와 다시 점검할 위치를 알려 준다. 실행 후 원장과 결과가 맞지 않으면 작업 기록을 확인하도록 안내한다.
- [검사 결과](../../evals/results/submission-1217/p2-checks.csv)와 [상황별 행동](TRAJECTORY.md#p2-캐시-추천과-승인-직전-변경)을 대조할 수 있다. 격리 환경에서 Python 검사 9건과 모의 API를 쓴 화면 검사 1건을 통과했다. GitHub Actions는 실행 전 중단됐다. 이 10건에는 실제 모델 호출이 포함되지 않았다.

M5 Max에서 병합본을 새로 빌드하고 설치했다. 제품 파일과 평가 스크립트, 의존성 파일 304개가 병합본과 일치했다. 앱 서명과 로컬 서버의 응답, 화면 자산을 확인했다. 교체 전후 설정 파일과 모델 목록이 같았고 검사한 DB 13개 테이블에서 기존 행의 변경이나 누락이 없었다.

## 12월 17일 M3 Pro 최종 확인

[실기 결과 및 한계](M3-FINAL.md) | [질문별 판정](../../evals/results/submission-1217/m3-turns.csv) | [메모리 구간 집계](../../evals/results/submission-1217/m3-memory.csv)

- **PASS** / 이전 M3 시험 `608936d`에서 발견한 추천 불일치와 차단 안내를 제출본 `5b63417`의 WKWebView에서 다시 확인했다. 두 수정 모두 통과했다. 캐시 질문 8건은 앱이 처리했고 이동 한 건과 복원 뒤 7개 파일이 일치했다.
- **미측정** / 실행 전부터 메모리 압력 경고가 있었다. 정상 상태 대비 추가 부담은 판단을 보류했다. 이 시험에서 M3에 Qwen3.5 4B를 다시 적재하지 않았다.

## 12월 17일 M5 Max 화면 평가

대화 수정본은 `99d53cc6f9605ad1323a48cf67256b7191133a12`이다. 시험한 `9bdd0cb1e6f8bc3026bd3d69816d761646e0e072`와 전체 트리가 같다. 앞선 `608936d`에서 바뀐 파일은 [대화 엔진](../../packages/dahri-core/src/dahri_core/conversation/engine.py)과 [회귀 검사](../../tests/unit/test_conversation.py)다.

- [화면 평가](../../evals/results/submission-1217/m5-turns.csv) 중 Qwen3.5 4B 설정 16행을 비교했다. 같은 여덟 질문에서 2/8 → 8/8로 개선됐다. 수정 전에는 모델을 네 번 호출했고 두 번은 앱이 대신 답했다. 수정 후에는 앱이 모두 처리했다. 정당한 유보 한 건을 통과로 셌다.
- [별도 대조](../../evals/results/submission-1217/m5-controls.csv) 중 Qwen3.5 4B를 직접 호출한 네 건에서 두 답변이 정확했다. 전용 Ollama 0.40.22에서 `qwen3.5:4b`의 Q4_K_M 양자화와 문맥 4,096을 사용했다.
- [원장 요약](../../evals/results/submission-1217/m5-ledger.jsonl)과 [과제별 해석](TRAJECTORY.md)을 대조할 수 있다. 각 경로 1회씩 격리한 합성 프로젝트를 사용했다.
- 수정 관련 로컬 검사 8건, Ruff, 변경 모듈 mypy 통과. 기존 사진 선택 검사 두 건은 기준 코드에서도 실패했다. GitHub Actions는 실행 전 중단됐다. 이 대화 수정본을 병합한 뒤 설치본의 서명과 기동, UI를 확인했다.

## 이전 버전과 관찰 범위

대화 수정 전 제품, 실험 코드 기준은 `a94c51c28228b9e0571dc80779a282011e1ddf9f`이다. 기준 main `7195ab45da73b01d58a65c863c49ab853941595b`에 #250, #254, #255가 들어 있다. 이후 수동 선택 전체의 변경 검사, 이동량과 회수량 분리, 복원 위치와 대기함 항목 확인, 편집 문서 보호를 보강했다. 문서와 PDF는 코드 확인 뒤 묶었다. 새 공개 저장소의 커밋과 원본 개발 저장소의 커밋은 다를 수 있다.

| 대상 | 환경과 방식 | 상태와 증거 |
|---|---|---|
| 예약 발견 → 수동 비교 → 한 건 승인 → 복원 | `a94c51c` / 격리 임시 프로젝트, 시각 조정, API 스크립트, 실제 Swift 도우미 | **PASS** [4행](../../evals/results/submission-1217/cache.jsonl). 대화 꺼짐, Docker 조회 생략. 실제 사용자 조작은 미관측 |
| 추천, 승인, 원장, 복원 | `a94c51c` / Python 3.12.14, 임시 DB와 합성 자료, 가상 파일 어댑터 포함 | **PASS** 51건. [보호 및 수동 실행](../../tests/unit/test_project_cache_protection.py) / [선택, 복원](../../tests/unit/test_mac_care_projects.py) |
| 선택 변경, 응답 유실, 완료와 복원, 수동 이동량 | `cdcc9f6` / Vitest 모의 응답, 후보와 같은 UI | **PASS** 3건. 후속 변경은 코어, 검사, 문서에 한정 |
| 안전 검사 | `cdcc9f6` → `a94c51c` / 격리 macOS, 문서 명령은 모의 추론 | [첫 실행](../../evals/results/submission-1217/audit-initial.json) **FAIL** 4/5, 보호 폴더가 없어 ENOENT. 빈 시험 폴더를 둔 [후보 검사](../../evals/results/submission-1217/audit.json) **PASS** 5/5 |
| 개발 앱 | 동일 Swift, UI 빌드와 `a94c51c` 외부 런타임 / 임시 홈, 별도 포트 | **PASS** ad hoc 서명 검증, [헤드리스 기동](../../evals/results/submission-1217/smoke.json). 감시와 예약을 끈 기동 검사다. 설치본 화면과 배포용 서명, 공증은 **NOT_RUN** |
| GitHub Actions | `a94c51c` / 두 작업 | **BLOCKED** 실행 전 중단 |
| 실제 사용 및 다른 기기 | [EXP-012](../experiments/EXP-012-dogfood-regressions.md) / [기기별 기록](TRAJECTORY.md) | 이 후보의 자연 발생 제안, 사용자 결정은 미관측, 비율 산출 불가. 이전 후보의 설치 앱 사용자 평가는 **NOT_RUN**. 제출본의 M3 시험은 위에서 별도로 다뤘다. |

### 오류를 다시 만든 조건

- [수동 승인](../../tests/unit/test_project_cache_protection.py)에서 한 건을 확인한 뒤 다른 항목을 점검하는 동안 첫 폴더를 교체하거나 안쪽 파일을 고쳤다. 미리보기에서 확인한 대상과 내용의 근거를 원장에 전달해 두 경우 모두 이동 0건이었다.
- [개요 복원](../../tests/unit/test_quarantine_purge.py)에서는 원래 상위 폴더를 다른 경로로 연결해 복원을 막았다. 이름 충돌은 대소문자를 구별하는 디스크의 목록을 모의했다. [개요 이동량](../../tests/unit/test_post_phase2_wiring.py)은 8,192바이트의 이동 기록을 회수량으로 합산하지 않는다.
- `7b4afd1`에서 별도로 대조한 프로젝트 명세, Git 추적, 마감 임시 사례 세 건은 두 점검에서 모두 제외됐다. 합성 크기와 모의 프로세스 응답을 썼다.

## 실행 조건과 한계

- [캐시 실습](../../README.md#실행방법)은 모델 없이 실행한다. 선택과 승인은 스크립트가 처리한다. 실제 앱에서는 기본 기능으로 시작해 [검토 화면](../../packages/dahri-ui/src/views/MacCare.tsx)에서 사용자가 직접 고른다.
- 개발용 앱은 Info.plist의 `DahriWorkspaceRoot` 아래 Python 환경과 UI에 의존한다. 다른 Mac에서는 소스를 빌드한다.
- 복원 검사는 경로, 항목 식별 정보와 충돌을 확인한다. 모든 상위 폴더의 과거 inode를 저장하거나, 검사 직후 다른 프로세스가 일으키는 변경을 모두 차단하지는 않는다. 편집 문서 보호는 알려진 확장자와 설정 파일 기준이다.
- 과거 이슈와 버전은 개발 과정의 참고 자료다. 공개용 사본에서도 현재 코드, 측정표, 비식별 기록을 상대 경로로 확인할 수 있다.
