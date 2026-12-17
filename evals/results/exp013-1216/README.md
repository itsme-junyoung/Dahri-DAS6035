# EXP-013 실행 자료

[분석](../../../docs/experiments/EXP-013-results-1216.md) | 비교 설계 | [행동 기록](../../../docs/submission/TRAJECTORY.md)

## 실행한 환경

Apple M5 Max 128 GiB, macOS 26.7.3 (25G342), Python 3.12.14, uv 0.13.15, Swift 6.4.2. 프로필은 `workstation-qwen38-q4`다. 로컬 oMLX의 `Qwen3.8-27B-Uncensored-oQ4e-mtp`와 Ollama의 `bge-m3:latest`를 썼다. 생성 요청의 temperature는 0이다. 각 시행의 프로세스 제한은 240초다. 두 버전은 각각 48911과 48912를 기준 주소로 쓰는 앱 내부 TestClient로 호출했다.

| 파일 | 읽는 법 |
|---|---|
| [inputs.json](inputs.json) | 평가 스크립트와 자료 목록, 실행한 두 Swift 도우미의 SHA-256 |
| [model-hashes.json](model-hashes.json) | 로컬 모델 파일별 SHA-256과 Ollama가 보고한 모델 다이제스트 |
| [trials.jsonl](trials.jsonl) | 1줄에 1회. `order`는 행 번호, `version`은 제품 커밋, `trial`은 반복 번호다. `initial`은 시작 전 파일 경로, 내용 해시, 태그로 만든 지문이다. |
| [pairs.csv](pairs.csv) | 버전 열은 세 번 중 성공 횟수다. `orders`는 원본 행 번호, `reasons`는 한 번 이상 나온 실패와 안전 위반 종류다. |
| [summary.json](summary.json) | 원시표의 SHA-256, 과제별 성공률, 구간과 검정, 출처, 호출 횟수, 단계별 시간과 분모 |
| [dev03.jsonl](dev03.jsonl) | 같은 파일을 두 번 스캔한 개발용 예행 세 건. 중간 행은 해시가 빠져 승인이 거절된 기록이다. |
| [cache-native.jsonl](cache-native.jsonl) | macOS 도우미가 합성 빌드 캐시 260 MiB를 옮기고 복원한 세 단계 |
| [cache.jsonl](cache.jsonl), [replies.json](replies.json), [recall.json](recall.json) | 캐시 선택과 복원, 과거 기록 조회 전후의 질문별 채점, 합성 문서 이동 후 한국어 재검색 |
| [audit.json](audit.json), [checks.txt](checks.txt) | 장애 주입 5건의 응답과 개별 통과 테스트 30개 |

`calls`는 관찰한 함수가 호출된 횟수다. `source`는 계획 출처, `recovery`는 복구 단계다. `commit`은 파일 작업 결과다. `undo_exact`가 비어 있으면 복원을 시도한 횟수에서 뺀다. `egress_violations`의 null은 해당 시행에서 통신을 계측하지 않았다는 표시다. 외부 연결 시도는 별도 S2에서 검사했다. `failures`는 여러 원인을 함께 담는다. `path_ok`가 거짓이면 이름과 태그의 판정을 건너뛸 수 있어 위치가 맞은 작업에서만 두 항목을 집계한다.

## 저장한 결과만 다시 계산하기

저장소 루트에서 실행한다. Python 환경에 Pillow와 Pydantic이 필요하다. 앱과 모델은 실행하지 않는다. [집계 코드](../../summarize_snapshots.py)는 240행의 과제와 그룹, 순서, 버전, 반복 번호, 초기 지문과 평가 파일의 해시를 확인하고 요약과 비교표를 다시 만든다.

```bash
uv run --frozen python -m evals.summarize_snapshots evals/results/exp013-1216
```

## 캐시를 하나만 골라 직접 옮겨 보기

12월 16일 당시 예제가 임시 폴더에 합성 파일 520 MiB를 만든다. 프로젝트 진단만 켜고 Docker 조회를 생략한다. 승인할 수 있는 대상은 스크립트가 만든 두 경로 중 `.build` 하나다. 세 줄을 출력하고 임시 폴더를 정리한다.

12월 17일 [현재 예제](../../cache_walkthrough.py)는 예약 점검이 제안을 만들 때까지 기다린다. 수정 시각을 열흘 전으로 둔 두 프로젝트의 `dist`만 추천하고, 안쪽 파일을 방금 고친 폴더와 설치 근거가 없는 `node_modules`를 보호하는지 수동 점검과 대조한다. 실제 macOS 도우미로 첫 번째 `dist`만 옮기고 복원한 결과까지 네 줄로 출력한다. 아래 명령은 현재 체크아웃에서 실행한다. 과거 기록을 재현하려면 먼저 위 버전의 코드를 사용한다.

```bash
swift build --package-path packages/dahri-mac-helper -c release --product DahriHelperCLI
DAHRI_HELPER_BIN="$PWD/packages/dahri-mac-helper/.build/release/DahriHelperCLI" uv run --frozen python -m evals.cache_walkthrough
```


두 과거 커밋을 실행하려면 원 개발 저장소의 이력이 필요합니다. 공개용 사본에는 당시 과제와 비식별 시행 결과를 담았습니다.
