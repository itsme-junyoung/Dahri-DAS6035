<img align="right" width="88" alt="따리 아이콘" src="packages/dahri-mac-helper/Resources/AppIconSource.png">

# 따리(Dahri)

Mac에서 다시 받을 수 있는 캐시는 **지금 정리** 한 번으로 비웁니다. 프로젝트나 앱의 용량이 갑자기 늘면 따리가 먼저 변화를 찾아 알려 줍니다.

[사용 안내](docs/USER_GUIDE.md) · [보고서 PDF](docs/submission/Dahri-DAS6035.pdf) · [보고서와 코드](docs/DAS6035_FINAL_EVAL_AND_SUBMISSION_REPORT.md) · [검증 기록](docs/submission/README.md) · [Mole 조사](docs/reports/MOLE_CLEAN.md)

![임시 홈에서 Homebrew 캐시와 Codex 작업 폴더 증가를 따로 표시한 화면](docs/assets/clean-now/home.png)

화면은 임시 홈에서 만든 예시입니다. 실제 시험용 캐시와 두 시점의 합성 측정값을 사용했습니다. [버튼을 누른 뒤의 결과](docs/assets/clean-now/result.png)에서도 작업 폴더는 남아 있습니다.

## 따리가 언제 물어보나요?

| 홈에서 보이는 항목 | 따리가 확인하는 내용 | 사용자가 할 일 |
| --- | --- | --- |
| **지금 정리** | Homebrew·Cargo 압축본, pip HTTP 캐시 쌍, Quick Look 썸네일 중 수정한 지 7일 이상 된 파일의 위치·형식·사용 여부 | 종류와 용량을 보고 한 번 누릅니다. **영구 삭제되며 복원할 수 없습니다.** |
| **저장 공간 분석** | 최근 7일 안에 같은 범위에서 512 MiB 이상이면서 25% 이상 늘어난 앱과 폴더 | 측정 기간과 이유를 보고 살펴보거나 이번 제안을 보류합니다. Codex·Claude 작업 폴더는 용량만 관찰합니다. |
| **옮길 항목 고르기** | 연결한 프로젝트의 빌드 근거·Git 상태·최근 변경과 지난번 정리 효과 | 고른 항목만 복원 대기함에 옮깁니다. 정리 내역에서 되돌릴 수 있습니다. |

예를 들어 Codex 작업 폴더가 2 GiB 늘어도 그만큼 비울 수 있다는 뜻은 아닙니다. 따리는 이 수치를 정리 가능량에서 제외합니다. 지난달 두 번 이상 정리한 뒤 일주일 안에 원래 크기의 90% 이상으로 돌아온 프로젝트 캐시는 기본 선택에서 뺍니다.

## 실행방법

Apple Silicon Mac과 macOS 15 이상, Swift 6, Node.js 22, pnpm 10과 uv가 필요합니다. 저장소 최상위 폴더에서 실행합니다.

```bash
uv sync --frozen --python 3.12 --python-preference only-managed
pnpm --dir packages/dahri-ui install --frozen-lockfile
make app SIGN_FLAGS=--ad-hoc
codesign --verify --deep --strict dist/Dahri.app
open dist/Dahri.app
```

**기본 기능으로 시작**을 고르면 모델 없이 정리와 용량 분석을 사용할 수 있습니다. 자유 대화와 AI 파일 분석은 **설정 → AI 모델**에서 Qwen3.5 4B를 별도로 받아 켭니다. 개발용 앱은 이 저장소와 가상 환경을 사용합니다.

## 개인 파일을 건드리지 않고 확인하기

```bash
.venv/bin/python -m pytest tests/unit/test_clean_now.py tests/unit/test_steward_growth.py
pnpm --dir packages/dahri-ui exec vitest run src/__tests__/home_storage.test.tsx
```

위 검사는 임시 홈과 시험용 입력을 사용합니다. 실제 파일 삭제와 화면 검사는 각각 [정리 API](tests/unit/test_clean_now.py)와 [홈 화면](packages/dahri-ui/src/__tests__/home_storage.test.tsx)에서 확인합니다. [점검과 증가량 비교](tests/unit/test_steward_growth.py)는 측정 범위가 달라지면 제안을 보류하는지도 검사합니다.

프로젝트 승인과 복원 실습은 다음 명령으로 실행합니다. 임시 홈에 약 520 MiB를 쓰며 마지막 줄에서 `ROLLED_BACK`과 `matching_files` 7을 확인합니다.

```bash
swift build --package-path packages/dahri-mac-helper -c release --product DahriHelperCLI
DAHRI_HELPER_BIN="$PWD/packages/dahri-mac-helper/.build/release/DahriHelperCLI" .venv/bin/python -m evals.cache_walkthrough
```

[설계와 판단 기준](docs/plan/CLEAN_NOW.md) · [정리 범위 비교표](docs/reports/MOLE_CLEAN.md) · [용어](GLOSSARY.md) · [라이선스](THIRD_PARTY_NOTICES.md)
