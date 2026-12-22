<img align="right" width="88" alt="따리 아이콘" src="packages/dahri-mac-helper/Resources/AppIconSource.png">

# 따리(Dahri)

홈이나 메뉴 막대에서 **캐시 정리하기**를 누르면 표시한 캐시를 지우고 결과를 보여 줍니다. 프로젝트나 앱의 용량이 갑자기 늘면 따리가 먼저 변화를 찾아 알려 줍니다.

[사용 안내](docs/USER_GUIDE.md) · [보고서 PDF](docs/submission/Dahri-DAS6035.pdf) · [보고서와 코드](docs/DAS6035_FINAL_EVAL_AND_SUBMISSION_REPORT.md) · [검증 기록](docs/submission/README.md) · [Mole 조사](docs/reports/MOLE_CLEAN.md)

![따리 홈의 캐시 점유량과 정리 항목, 별도 설치 파일 제안](docs/assets/storage-flow/cache-review.png)

위 화면은 시험 데이터 예시입니다. Chrome 사용 중에는 점유량만 보입니다. 앱을 종료하면 따리가 다시 점검합니다. 알림을 누르면 메뉴 막대에서 해당 앱의 캐시만 확인합니다. [Chrome과 VS Code 재생성 시험](docs/experiments/CHROMIUM_CACHE.md)

## 따리가 언제 물어보나요?

| 홈에서 보이는 항목 | 따리가 확인하는 내용 | 사용자가 할 일 |
| --- | --- | --- |
| **캐시 정리하기** | 종료한 앱의 HTTP·코드·그래픽 캐시, 검증한 컴파일 캐시, 7일 이상 지난 다운로드 사본과 일부 사용자 캐시 | 항목과 용량을 보고 한 번 누릅니다. **영구 삭제** |
| **개발 도구 캐시** | 지원하는 npm·uv·pnpm·Go의 기본 저장소와 사용 여부 | 정리 범위를 확인하고 도구별로 실행합니다. 사용량과 실제 여유 공간 변화는 다를 수 있습니다. |
| **Ollama 설치 파일** | 설치가 끝난 공식 배포본과 일치하는 ZIP 한 개 | **검토하기**에서 버전과 용량을 확인하고 별도로 삭제합니다. |
| **따리의 제안** | 최근 증가, 오래된 프로젝트, 작업 폴더, 연결이 끊긴 개발 환경, 대형 모델·설치본, 다시 쌓인 캐시 | **검토하기**로 근거를 확인합니다. **나중에**는 이번 제안만 숨깁니다. |
| **저장 공간 분석** | 진단한 파일과 폴더의 크기, 최근 변화, 앱별 사용량과 정리 내역 | 확인할 화면으로 이동합니다. 승인해 옮긴 프로젝트 캐시는 복원 대기함에 남아 있을 때 되돌릴 수 있습니다. |

예를 들어 Codex 작업 폴더가 2 GiB 늘어도 그만큼 비울 수 있다는 뜻은 아닙니다. 따리는 증가량을 정리 가능량에서 제외합니다. 작업 폴더를 검토할 때만 연결한 저장소의 Git 상태를 집계합니다. 병합 기록만으로 작업이 끝났다고 판단하지 않습니다. 최근 30일 동안 두 번 이상 정리한 뒤 일주일 안에 원래 크기의 90% 이상으로 돌아온 프로젝트 캐시는 기본 선택에서 뺍니다.

## 실행방법

Apple Silicon Mac과 macOS 15 이상, Swift 6, Node.js 22, pnpm 10과 uv가 필요합니다. 저장소 최상위 폴더에서 실행합니다.

```bash
uv sync --frozen --python 3.12 --python-preference only-managed
pnpm --dir packages/dahri-ui install --frozen-lockfile
make app SIGN_FLAGS=--ad-hoc
codesign --verify --deep --strict dist/Dahri.app
open dist/Dahri.app
```

홈에서 바로 캐시를 점검하고 저장 공간을 분석할 수 있습니다. 자유 대화와 AI 파일 분석을 쓰려면 **설정 → AI 모델**에서 Qwen3.5 4B를 받으세요. 따리가 실행 도구도 함께 설치합니다. 개발용 앱은 이 저장소와 가상 환경을 사용합니다.

## 개인 파일을 건드리지 않고 확인하기

```bash
.venv/bin/python -m pytest tests/unit/test_{clean_now,app_caches,download_caches,tool_caches,storage_proposals,cache_followup,developer_activity,steward_growth}.py
pnpm --dir packages/dahri-ui exec vitest run src/__tests__/home_storage.test.tsx
```

위 검사는 임시 홈과 시험용 입력을 사용합니다. 실제 파일 삭제와 화면 검사는 각각 [정리 API](tests/unit/test_clean_now.py)와 [홈 화면](packages/dahri-ui/src/__tests__/home_storage.test.tsx)에서 확인합니다. [점검과 증가량 비교](tests/unit/test_steward_growth.py)는 측정 범위가 달라지면 제안을 보류하는지도 검사합니다.

프로젝트 승인과 복원 실습은 다음 명령으로 실행합니다. 임시 홈에 약 520 MiB를 쓰며 마지막 줄에서 `ROLLED_BACK`과 `matching_files` 7을 확인합니다.

```bash
swift build --package-path packages/dahri-mac-helper -c release --product DahriHelperCLI
DAHRI_HELPER_BIN="$PWD/packages/dahri-mac-helper/.build/release/DahriHelperCLI" .venv/bin/python -m evals.cache_walkthrough
```

[종합 계획](docs/plan/STORAGE_FLOW.md) · [정리 범위 비교표](docs/reports/MOLE_CLEAN_REVIEW.md) · [다운로드별 지원 조건](docs/reports/DOWNLOAD_CACHE_COVERAGE.md) · [통합 검증](docs/reports/storage-review/RESULTS.md) · [용어](GLOSSARY.md) · [라이선스](THIRD_PARTY_NOTICES.md)
