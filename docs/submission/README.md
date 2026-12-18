# 따리 기말 프로젝트 평가 자료

연세대학교 정보대학원 DAS6035 / 2026년 12월 17일 KST / Apple M5 Max 128 GiB 및 M3 Pro 18 GiB / macOS 26.7.3

[보고서 PDF](Dahri-DAS6035.pdf) | [코드 링크가 있는 원문](../DAS6035_FINAL_EVAL_AND_SUBMISSION_REPORT.md) | [사용 안내](../USER_GUIDE.md) | [실행 순서](../../README.md#첫-실행)

## 평가자가 먼저 볼 세 가지

| 질문 | 확인할 자료 |
|---|---|
| 왜 이 폴더만 추천했나? | [첫 행의 보호 사유](../../evals/results/submission-1217/cache.jsonl)와 [추천 전후 비교](TRAJECTORY.md#무엇을-추천했나)를 본다. 내부 최근 수정과 설치 기록 누락은 보호한다. 반복해서 다시 생긴 캐시는 기본 선택만 해제한다. |
| 승인한 항목만 옮겼나? | [두 번째와 세 번째 행](../../evals/results/submission-1217/cache.jsonl)의 선택, 보존, 원장 상태를 [검증 코드](../../evals/cache_walkthrough.py)와 대조한다. 같은 디스크에 옮긴 260 MiB는 회수량에 넣지 않는다. |
| 원래대로 돌아왔나? | [마지막 행](../../evals/results/submission-1217/cache.jsonl)에서 복원 한 건과 일치한 파일 일곱 개를 구분한다. 실제 대기함 비우기와 여유 공간 변화 측정은 하지 않았다. |

## 제출 버전과 P2 검증

제출 코드의 기준은 #258을 병합한 `5b634179017c1c60a232e5b3ad68dd631f6eced8`이다. 검사한 `693d1be51b0324bd2c59f8add6250d2b447c5d52`와 전체 Git 트리가 같다.

- 홈과 수동 정리에서 빠르게 다시 쌓인 캐시를 같은 기준으로 추천한다. 한 번이면 기본 선택을 유지하고 두 번 이상이면 해제한다. 사용자의 30일 제외 설정이 우선한다.
- 승인 직전 검사를 통과하지 못해 이동을 시작하지 않은 경우에는 해당 프로젝트와 다시 점검할 위치를 알려 준다. 실행 후 원장과 결과가 맞지 않으면 작업 기록을 확인하도록 안내한다.
- [검사 결과](../../evals/results/submission-1217/p2-checks.csv)와 [상황별 행동](TRAJECTORY.md#p2-캐시-추천과-승인-직전-변경)을 대조할 수 있다. 격리 환경에서 Python 검사 9건과 모의 API를 쓴 화면 검사 1건을 통과했다. GitHub Actions는 실행 전 중단됐다. 이 10건에는 실제 모델 호출이 포함되지 않았다.

M5 Max에서 병합본을 새로 빌드하고 설치했다. 제품 파일과 평가 스크립트, 의존성 파일 304개가 병합본과 일치했다. 앱 서명과 로컬 서버의 응답, 화면 자산을 확인했다. 교체 전후 설정 파일과 모델 목록이 같았고 검사한 DB 13개 테이블에서 기존 행의 변경이나 누락이 없었다.

## 12월 17일 M3 Pro 최종 확인

[실기 결과 및 한계](M3-FINAL.md) | [질문별 판정](../../evals/results/submission-1217/m3-turns.csv) | [메모리 구간 집계](../../evals/results/submission-1217/m3-memory.csv)

- **PASS** / 이전 M3 시험 `608936d`에서 발견한 추천 불일치와 차단 안내를 제출본 `5b63417`의 WKWebView에서 다시 확인했다. 두 수정 모두 통과했다. 캐시 질문 8건은 앱이 처리했고 이동 한 건과 복원 뒤 7개 파일이 일치했다.
- **BLOCKED** / 시스템이 앱 실행 전부터 경고 상태였다. 앱 내 Apple 생성과 정상 기준선 대비 메모리 부담은 결론을 보류했다. 경고 중에는 일반 질문이 제한될 수 있다.
- **별도 확인** / Apple을 자동 선택했다. 정상 압력에서 어댑터를 직접 호출한 한 건은 한국어를 생성했다. M3에서 Qwen3.5 4B를 다시 적재하지 않았다.

## 12월 17일 M5 Max 화면 평가

대화 수정본은 `99d53cc6f9605ad1323a48cf67256b7191133a12`이다. 시험한 `9bdd0cb1e6f8bc3026bd3d69816d761646e0e072`와 전체 트리가 같다. 앞선 `608936d`에서 바뀐 파일은 [대화 엔진](../../packages/dahri-core/src/dahri_core/conversation/engine.py)과 [회귀 검사](../../tests/unit/test_conversation.py)다.

- [화면 평가 32행](../../evals/results/submission-1217/m5-turns.csv)에서 같은 8개 입력을 수정 전후, 두 설정으로 나눴다. Apple 3/8 → 8/8, Qwen3.5 4B 2/8 → 8/8이다. 정당한 유보는 통과에 포함했다. 이전 모델 호출은 각 4회, 앱 대체는 각각 1회와 2회다. 수정 후 8개 답변은 모두 앱이 처리했다.
- [별도 대조 8행](../../evals/results/submission-1217/m5-controls.csv)은 수정 후 실제 모델 호출이다. Apple Foundation Models의 세대는 미확인이다. 전용 Ollama 0.40.22의 qwen3.5:4b는 Q4_K_M, 문맥 4,096을 사용했다. 이 경로에서 Apple 비활성만 모의했다. 기존 27B 프로필은 두 시험에서 응답하지 않았다.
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
| 이전 비교 | 12월 16일 M5 Max / 파일 분류, 보호 합성 과제 | [40개 과제](../../evals/results/exp013-1216/pairs.csv) / [240회](../../evals/results/exp013-1216/trials.jsonl) / [EXP-013](../experiments/EXP-013-results-1216.md). 독립 평가 **INCOMPLETE** |

### 오류를 다시 만든 조건

- [수동 승인](../../tests/unit/test_project_cache_protection.py)에서 한 건을 확인한 뒤 다른 항목을 점검하는 동안 첫 폴더를 교체하거나 안쪽 파일을 고쳤다. 미리보기에서 확인한 대상과 내용의 근거를 원장에 전달해 두 경우 모두 이동 0건이었다.
- [개요 복원](../../tests/unit/test_quarantine_purge.py)에서는 원래 상위 폴더를 다른 경로로 연결해 복원을 막았다. 이름 충돌은 대소문자를 구별하는 디스크의 목록을 모의했다. [개요 이동량](../../tests/unit/test_post_phase2_wiring.py)은 8,192바이트의 이동 기록을 회수량으로 합산하지 않는다.
- `7b4afd1`에서 별도로 대조한 프로젝트 명세, Git 추적, 마감 임시 사례 세 건은 두 점검에서 모두 제외됐다. 합성 크기와 모의 프로세스 응답을 썼다.

## 실행 조건과 한계

- [첫 실행](../../README.md#첫-실행)은 Apple Intelligence와 모델이 없어도 된다. 선택, 승인은 스크립트가 처리한다. 실제 앱에서는 기본 기능으로 시작해 [검토 화면](../../packages/dahri-ui/src/views/MacCare.tsx)에서 사용자가 직접 고른다.
- 개발용 앱은 Info.plist의 `DahriWorkspaceRoot` 아래 Python 환경과 UI에 의존한다. 다른 Mac에서는 소스를 빌드한다.
- 복원 검사는 경로, 항목 식별 정보와 충돌을 확인한다. 모든 상위 폴더의 과거 inode를 저장하거나, 검사 직후 다른 프로세스가 일으키는 변경을 모두 차단하지는 않는다. 편집 문서 보호는 알려진 확장자와 설정 파일 기준이다.
- 과거 이슈와 버전은 개발 과정의 참고 자료다. 공개용 사본에서도 현재 코드, 측정표, 비식별 기록을 상대 경로로 확인할 수 있다.
