<img align="right" width="88" alt="다리 아이콘" src="packages/dahri-mac-helper/Resources/AppIconSource.png">

# 다리(Dahri), macOS 저장공간 관리를 스스로 해주는 AI Agent

다리는 사용자가 연결한 프로젝트에서 정리할 캐시를 찾습니다. 지난번에 옮긴 캐시가 금방 다시 쌓였다면 그 이력을 보여 줍니다. 사용자가 승인한 폴더만 복원 대기함에 옮기고, 작업 기록에서 원래 위치로 되돌릴 수 있습니다.

[보고서 PDF](docs/submission/Dahri-DAS6035.pdf) | [보고서 본문과 코드](docs/DAS6035_FINAL_EVAL_AND_SUBMISSION_REPORT.md) | [평가 자료](docs/submission/README.md) | [설치와 사용법](docs/USER_GUIDE.md)

**[GitHub 저장소](https://github.com/itsme-junyoung/Dahri-DAS6035)** / 연세대학교 DAS6035 기말 프로젝트

## 어떤 캐시를 남길까요?

1. 사용자가 연결한 프로젝트에서 [빌드 캐시를 찾습니다](packages/dahri-core/src/dahri_core/steward/personal_caches.py#L150).
2. [이전 정리 기록](packages/dahri-core/src/dahri_core/steward/cache_followup.py#L650)을 읽습니다. 정리 후 일주일 안에 원래 크기의 90% 이상으로 돌아온 일이 최근 30일 동안 두 번 이상이면 홈과 수동 정리에서 기본 선택을 해제합니다. 한 번이면 선택을 유지하되, 사용자가 30일간 제외한 항목은 미리 선택하지 않습니다.
3. 사용자가 [직접 고른 캐시만](packages/dahri-core/src/dahri_core/care/projects.py#L497) 복원 대기함으로 옮깁니다. [작업 원장](packages/dahri-core/src/dahri_core/ledger/wal_ledger.py#L1280)에서 그 작업만 되돌릴 수 있습니다.

## 실제 앱에서 확인한 결과

[M3 Pro 18 GiB](docs/submission/M3-FINAL.md)에서 다리는 두 폴더 중 승인한 첫 번째 폴더만 옮겼습니다. 복원 후 시험 파일 7개의 경로와 내용이 모두 일치했습니다. 승인 직전에 파일을 1바이트 바꾼 경우에는 이동을 막고 다시 점검할 위치를 안내했습니다.

[M5 Max](docs/submission/TRAJECTORY.md#m5-max-대화와-작업-결과-대조)에서 복원을 마쳤는데도 대화에 완료 기록이 없다고 나오는 문제를 발견했습니다. 앱이 제안과 작업 원장을 직접 확인하도록 고친 뒤 같은 질문을 다시 보냈습니다.

| 캐시 질문 8개 | 수정 전 | 수정 후 |
|---|---:|---:|
| Apple Foundation Models 설정 | 3/8 | 8/8 |
| Qwen3.5 4B 설정 | 2/8 | 8/8 |

수정 후에는 앱이 여덟 질문을 모두 처리했습니다. 일곱 건은 기록과 일치했고, 한 건은 이전 기록이 없어 판단을 유보했습니다. M3 Pro에서도 같은 결과를 얻었습니다.

일반 대화에는 지원 기기에서 Apple Foundation Models를 기본으로 사용합니다. Qwen3.5 4B는 원하는 경우 따로 설치할 수 있습니다. 메모리 압력이 높으면 일반 대화를 잠시 보류합니다. 캐시 점검과 이동, 복원은 모델 없이도 작동합니다.

## 첫 실행

Apple Silicon Mac에서 Swift 6 도구와 `uv`를 준비합니다. 압축을 풀고 저장소 루트에서 실행하세요. 의존성 설치에는 인터넷이 필요할 수 있습니다. Apple Intelligence, 모델 다운로드, 개인 폴더 연결은 필요 없습니다.

```bash
uv sync --frozen --python 3.12 --python-preference only-managed
swift build --package-path packages/dahri-mac-helper -c release --product DahriHelperCLI
DAHRI_HELPER_BIN="$PWD/packages/dahri-mac-helper/.build/release/DahriHelperCLI" .venv/bin/python -m evals.cache_walkthrough
```

임시 홈과 DB를 만들고 시험용 캐시 약 520 MiB를 씁니다. 스크립트가 첫 예약 제안을 기다린 뒤 한 건만 승인하고 복원합니다. 네 줄의 마지막에 `ROLLED_BACK`과 `matching_files` 7이 나오는지 확인하세요. 개발 도구가 시험 폴더를 사용 중이면 다리가 해당 폴더를 보호할 수 있습니다.

[평가용 자료와 검사 범위](docs/submission/README.md)에서 결과를 대조할 수 있습니다.
