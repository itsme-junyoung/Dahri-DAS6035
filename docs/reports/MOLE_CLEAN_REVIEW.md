# 따리의 ‘지금 정리’ 범위 재검토

2026년 12월 18일 · [따리 e5f5bc7](https://github.com/itsme-junyoung/Dahri-DAS6035/commit/e5f5bc7) · [Mole 1.77.0 macOS CLI](https://github.com/tw93/Mole/releases/tag/V1.77.0) · [호출별 재검토 색인](MOLE_CLEAN_REVIEW_INDEX.md) · [기존 조사](MOLE_CLEAN.md)

**네 종류로 제한할 근거는 부족하다.** 현재 홈은 고정한 캐시 위치 여섯 곳을 네 가지 이름으로 보여 준다. 지난 검토에서 앱별로 통째로 분류한 결과, 다시 만들 수 있는 컴파일 결과와 복원할 수 없는 사용자 상태가 같은 승인 절차에 들어갔다. 또 도구 전체를 비우는 명령을 배제할 때 독립된 다운로드 사본까지 함께 빠졌다.

**권고**는 두 갈래다. 우선 종료한 앱의 코드·그래픽·HTTP 캐시를 저장소별로 분리한다. 함께 검토한 독립 파일 규칙 20개 중에는 이미 설치된 패키지의 다운로드 사본과 원본에서 재생성할 수 있는 파일을 우선한다. 앱마다 같은 캐시를 여러 번 세지 않는다. 아래의 추가 규칙은 제품 제안이며 현재 실행 범위는 네 종류 그대로다.

## 판단 기준

| 사용자가 결정할 일 | 따리 동작 | 예시 |
|---|---|---|
| 없다. 다시 생성되는 사본임을 확인했다. | 홈에서 종류와 크기를 미리 보여 주고 한 번 누르면 영구 삭제한다. | 오래된 코드 캐시, 설치된 도구의 중복 압축본 |
| 없다. 지금 사용 중이거나 검증에 실패했다. | 이번에는 건너뛴다. 앱을 강제 종료하거나 사용자에게 안전 판단을 넘기지 않는다. | 열려 있는 프로필, 바뀐 파일, 불완전한 측정 |
| 비용·용도·보존 여부를 판단해야 한다. | 따리가 근거를 준비해 제안한다. 기존 이동·복원 기능이 지원하는 범위에서만 선택 후 옮긴다. | 빌드 결과, 다시 받기 어려운 설치본, 진단 기록 |
| 크기만으로 불필요하다고 판단할 수 없다. | 허용된 범위 안에서 점유·증가를 알린다. 정리 가능량에는 넣지 않는다. | 작업 폴더, 가상 머신, 모델 |
| 복구 수단이나 사용자 원본일 수 있다. | 즉시 정리와 일반 추천에서 제외한다. | 휴지통, 브라우저 초안, 인증, 백업 |

기존 7일 기준을 초기값으로 유지하되 수정 시각만으로 안 쓰는 파일이라고 판단하지 않는다. 아래의 확장안은 모두 표준 위치, 실제 소유 앱과 형식, 사용자 소유권, 보호 설정, 활성 작업, 링크·마운트, 미리 본 객체와의 일치 여부를 확인하는 조건이다. 복잡한 입력을 실행하거나 보관 파일을 디스크에 풀지 않는다. 비공개 저장소나 오프라인 전용 환경 등 재취득 가능성이 불분명한 경우에는 로컬 원본 또는 설치 사본이 확인될 때만 포함한다. 경로를 확인할 수 없으면 넓은 상위 디렉터리로 대체하지 않는다.

## 현재 네 가지도 같은 기준으로 다시 보기

[홈 실행 코드](../../packages/dahri-core/src/dahri_core/maintenance/clean_now.py)와 [기존 35개 검토 규칙](../../packages/dahri-core/src/dahri_core/maintenance/clean_catalog.py)은 별개다. 후자의 등급 0에도 진단 기록과 컨테이너 전체가 들어 있어 일괄 승격할 수 없다.

| 현재 규칙 | 재검토 결론 | 근거와 한계 |
|---|---|---|
| Homebrew bottle | 유지. 설치 버전과 일치하는 다른 완성 사본까지 확장 검토 | D7514–7528. 현재는 이름과 gzip·tar 구조를 검사한다. API·lock·부분 파일·Cask·설치본과 [brew cleanup](https://docs.brew.sh/Manpage)의 전체 범위는 제외한다. |
| Cargo .crate | 유지. 같은 이름의 풀린 원본과 패키지 식별값을 대조하면 더 확실하다. | D1782–1859. [Cargo의 압축본과 원본 구분](https://doc.rust-lang.org/cargo/guide/cargo-home.html). 두 기본 레지스트리만 지원하며 src·index·git은 남긴다. |
| pip http-v2 | 유지하되 사설 응답과 오프라인 사본은 추가 구분하고 쌍의 중단 처리를 보완한다. | D1115–1124. 지금은 메타데이터 접두부와 본문 존재를 본다. 두 파일을 순차 삭제한다. [직접 빌드한 wheel](https://pip.pypa.io/en/stable/topics/caching/)은 따로 본다. |
| Quick Look | 조건부 유지. 실제 macOS 버전별로 대상 파일이 생성되고 다시 만들어지는지 확인하기 전에는 효과를 약속하지 않는다. | U1452–1453. 고정한 두 위치에서 해시형 파일명과 PNG·JPEG 헤더를 본다. DB, 색인과 다른 그림은 제외한다. |

**실제 코드 확인** · 임시 홈의 10일 된 합성 파일 15개로 인증된 미리보기만 호출했다. 기존 네 규칙에서 Homebrew 1개, Cargo 1개, pip 2개, Quick Look 1개를 집계했다. rustup, npm, pyenv, rbenv, Chrome HTTP·GPU, Claude 코드, Codex HTTP의 예시 경로 8개와 워크트리·휴지통 2개는 집계하지 않았다. 15개 모두 그대로 남았다. [테스트용 앱과 파일 생성 방식](../../tests/unit/test_clean_now.py)을 재사용해 프로세스는 유휴 상태로 가정했다. 추가 경로에는 같은 시험 압축본을 사용했다. 이는 현재 허용 경계만 확인한다. 실제 앱의 캐시 포맷, 재생성, 적중률, 절감량을 입증하지 않는다.

### 따리 기존 카탈로그와 대조한 35개 규칙

[clean_catalog.py](../../packages/dahri-core/src/dahri_core/maintenance/clean_catalog.py)의 식별자를 모두 한 번씩 분류했다. 아래에서 원래 규칙은 바꾸지 않았다. 넓은 검토 범위 안의 일부만 새로 뽑아야 한다.

| 카탈로그 규칙 | 즉시 정리와 연결하는 방법 |
|---|---|
| `diagnostic_reports`, `homebrew_logs`, `user_app_logs` | 진단 기록은 재생성되지 않는다. 기본 제외하고 사용자가 정한 보존 정책을 별도로 적용한다. |
| `saved_app_state`, `xcode_archives` | 복원 상태와 배포 이력을 보호한다. |
| `quicklook_thumbnails`, `homebrew_downloads`, `cargo_registry_cache`, `pip_cache` | 기존 네 종류에 대응한다. 현재 홈은 훨씬 좁은 파일 형식을 검사하며 Quick Look은 두 위치를 본다. |
| `container_caches`, `app_support_caches`, `user_app_caches`, `orphan_app_caches` | 앱과 전용 경로를 확인하는 출발점으로만 쓴다. 포괄 규칙의 폴더나 미설치 추정 폴더는 통째로 처리하지 않는다. |
| `chrome_sw_cache`, `arc_sw_cache`, `brave_sw_cache`, `vivaldi_sw_cache`, `edge_sw_cache` | 다섯 개 모두 Service Worker 저장소다. 일반 HTTP, 코드, 그래픽을 다루려면 각각의 실제 경로를 따로 등록해야 한다. |
| `firefox_caches` | Profiles 바로 아래가 범위다. 실제 cache2로 좁혀야 한다. |
| `rustup_cache` | 기존 경로는 ~/Library/Caches/rustup이다. Mole 기본 경로는 ~/.rustup/downloads다. F03은 별도 규칙이다. |
| `homebrew_cask_cache`, `bun_install_cache`, `yarn_cache`, `typescript_cache` | 설치·공유·복원 비용부터 확인한다. 기본 루트 전체를 비우지 않는다. |
| `go_build_cache`, `npm_cacache`, `uv_cache`, `pnpm_store` | 소유 도구가 처리하는 범위를 대조한다. F08의 메타데이터는 pnpm 공유 저장소에서 분리한다. |
| `go_mod_cache`, `cocoapods_cache`, `maven_cache` | 모듈·의존성이다. Mole의 모듈 전체 삭제와 따리의 다운로드 하위 경로가 다르다. CocoaPods는 해당 개발 단계에서 주석이고 Maven 저장소는 점유 안내다. |
| `gradle_caches`, `xcode_derived_data`, `coresimulator_caches`, `docker_buildx_cache` | 빌드·테스트·공유 상태와 비용을 조사한다. Gradle 전체에 build-cache의 판단을 적용하지 않는다. |

## 우선순위 1 · 브라우저와 데스크톱 앱

[Electron 세션 API](https://www.electronjs.org/docs/latest/api/session)는 HTTP 캐시와 생성한 코드 캐시를 따로 비운다. [Chrome 데이터 분류](https://developer.chrome.com/docs/extensions/reference/api/browsingData)도 일반 캐시, CacheStorage, IndexedDB 등을 구분한다. 이 구분은 제품 정책의 근거다. 외부 앱의 저장 파일을 임의로 지워도 된다는 보장은 없다.

| 규칙 | 확인한 하위 대상 | 권고와 검증 조건 |
|---|---|---|
| 코드 | Code Cache/js, Code Cache/wasm | **최우선**. 종료한 앱의 재컴파일 데이터만 포함한다. Service Worker/ScriptCache는 다른 저장소다. |
| 그래픽 | GPUCache, ShaderCache, GrShaderCache, DawnCache, GraphiteDawnCache, DawnGraphiteCache, DawnWebGPUCache, GPUPersistentCache | **최우선**. 확인한 앱과 버전에 실제로 있는 렌더링 캐시만 포함한다. 시스템 Metal 캐시와 게임 셰이더는 별도다. |
| HTTP | Chromium 계열 Cache 또는 Cache/Cache_Data에 있는 일반 네트워크 캐시 | 재요청 가능한 임시 응답만 포함한다. 오프라인 사본·플러그인 배포본 혼입 여부를 먼저 확인한다. 프로필 루트와 Application Cache는 제외한다. |
| Firefox | 확인된 프로필의 cache2 | [Firefox의 인덱스 구조](https://firefox-source-docs.mozilla.org/networking/cache2/doc.html)를 고려해 별도 검증한다. 프로필과 사이트 저장소는 건드리지 않는다. |

**공통 조건** · 앱을 닫은 뒤 Helper·웹뷰·업데이터·공유 프로필 소유자와 열린 파일까지 확인한다. 실행 중이면 홈에서 건너뛴다. 인덱스와 데이터가 연결된 캐시는 같은 저장소로 다룬다. 개별 파일의 나이만 보고 index, data_0, entries 일부를 뜯어내지 않는다. 저장소 전체를 표준 방식으로 비울 수 있고 미리 본 범위가 그대로인 경우만 실행한다. 자주 여는 앱은 저장소 전체에 7일 기준을 적용하면 매번 제외될 수 있다. 앱이 날짜 범위를 지원하면 해당 기능으로 오래된 캐시를 비운다. 파일에 직접 접근하는 경우에는 구성원이 모두 오래된 전용 저장소만 후보로 삼고 새 항목이 섞이면 건너뛴다. 앱을 다시 열어 로그인·작업 복원·오프라인 자료가 유지되고 캐시가 재생성되는지 확인한 버전부터 활성화한다.

### 앱별 분리표

행 번호는 [호출별 색인](MOLE_CLEAN_REVIEW_INDEX.md)과 같다. U는 user.sh, D는 dev.sh, A는 app_caches.sh다. 아래의 ‘후보’는 등록한 경로에서 위 조건을 통과한 부분에 한정한다.

| 소유자와 근거 | 후보 | 보존 또는 추가 조사 |
|---|---|---|
| Chrome U1002–1031, 2367–2420 | 프로필별 코드·GPU·Dawn, 루트 셰이더, 일반 HTTP | Application Cache, Service Worker 전체, 모델, CRX, 충돌 기록, 이전 앱 버전 |
| Arc U2434–2465 | 기존 경로와 User Data 아래 코드·그래픽, 실제 HTTP | 두 위치의 중복 제거. 확장과 웹 저장소 제외 |
| Dia U2473–2502 | Caches 쪽 HTTP·코드, Application Support 쪽 그래픽 | CRX와 웹 저장소 제외 |
| Brave·Vivaldi U2508–2531, 2572–2588 | 코드·그래픽·일반 HTTP | 확장, 충돌 보고서, Service Worker 제외 |
| Helium·Yandex·QQ Browser·BrowserOS U2536–2551, 2600–2626 | 각 앱이 명시한 그래픽 캐시. QQ·BrowserOS는 코드도 포함 | 광범위한 사용자 캐시와 CRX 제외 |
| Firefox U1033–1038, 2553–2568 | 두 위치의 cache2만 식별 | 세션, 프로필, 확장, 방문 기록 제외 |
| Edge·Opera·Comet·Orion·Zen U2430, 2569, 2591–2593 | 전용 HTTP 또는 코드 경로가 확인된 버전부터 | Mole의 루트 글로브만으로는 보류 |
| Safari·Chromium·Ardia U2320–2367, 2424 | 기존 보호 규칙과 충돌하는 경로는 제외 | [따리의 보호 목록](../../packages/dahri-core/src/dahri_core/maintenance/protection.py)에 com.apple.safari와 chromium이 있다. Ardia의 해당 하위 경로도 확인한다. |
| Codex Desktop D5510–5635 | ~/Library/Caches/Codex/Default 및 그 안의 1단계 Partitions에서 Cache·Code Cache만 | ~/.codex 전체와 worktrees, 세션, 기록, 데몬, 런타임, 업데이트 보존 |
| Claude Desktop D7327–7335 | ~/Library/Application Support/Claude 안의 HTTP·코드·GPU·Dawn | ~/.claude, 프로젝트, 대화, 설정, 버전, VM 보존 |
| VS Code·Cursor·CodeBuddy CN·Qoder A626–680, D7338–7349 | 선언된 HTTP·코드·그래픽 부분만. VS Code는 별도 U3025–3040 구조도 검증 | CachedData, VSIX, WebStorage, 폐기 표시 확장, 로그 제외 |
| T3 Code·Antigravity·Filo D6892–6950, 7303–7326 | 지정 파티션·데스크톱 앱 캐시만 | CLI 홈과 ~/.gemini 브라우저 프로필 등 [에이전트 전용 경로](../../packages/dahri-core/src/dahri_core/steward/agent_paths.py) 제외 |
| Chrome DevTools MCP·Playwright MCP D6951–7113 | 유휴 프로필의 지정 HTTP·코드·그래픽 캐시 | 브라우저 실행본, CRX, 로그인, 세션, 워커, 프로필 삭제 및 강제 종료 제외 |
| Postman D5441–5502 | 파티션별 코드부터, 일반 HTTP는 내용 분리 검증 후 | 저장한 요청과 응답, 비밀값, IndexedDB 제외 |
| Discord·Legcord·Slack·Vesktop·기존 Teams A1172–1207 | 명시한 Cache, 일부 코드·GPU | 초안, 대화, 첨부, Application Cache, Teams tmp 제외 |
| Notion·Obsidian A861–915, 2322–2425 | 파티션 코드부터. HTTP는 다운로드 사본 분리 후 | 오프라인 노트, 플러그인, Service Worker, vault 보존 |
| Figma·mihomo-party·Folo A1297, 2088, 2301 | 프로필 코드·그래픽, Folo의 Cache_Data 등 | 문서, 초안, 프록시 설정과 로그인 보존 |
| Baidu Netdisk U2683–2694, WeCom·WeChat·Feishu/Lark A696–1211 | 이미 접근 가능한 코드·그래픽만 우선 | 문서·채팅 영역, 미니 앱, Service Worker, 동기화 자료 보존. 이 작업 때문에 권한을 넓히지 않는다. |

앱이 Electron을 쓴다는 사실만으로 허용하지 않는다. 특히 ChatGPT·LM Studio 등 A1222–1225에서 앱 캐시 루트만 지정한 경우, U3025–3040의 공통 규칙도 대상 앱에서 실제 경로를 확인해야 적용할 수 있다.

## 우선순위 2 · 독립 파일로 분리할 추가 규칙 20개

각 행은 따리가 구별할 **파일 규칙 제안 하나**다. Mole의 명령 수나 지원 앱 수와 다르다. 앞의 브라우저 공통 규칙과도 별도로 센다. ‘우선’은 대상 구분이 비교적 명확해 먼저 검증할 8개, ‘후속’은 형식·원본·인덱스 등 추가 근거를 갖춘 뒤 적용할 12개다. 둘 다 실행 전 사용자가 별도로 판단할 일이 없는 경우만 다룬다. 소스의 경로와 오른쪽에 제안한 추가 조건을 구분한다.

| 번호 | 순서 | Mole이 다루는 위치 | 따리에서 바로 정리할 수 있는 부분과 제외 조건 |
|---|---|---|---|
| F01 | 우선 | U1355–1437 · wallpaper.agent의 extension별 BMP | 해시·해상도 이름과 BMP 형식이 맞는 7일 경과 렌더링. 전체 목록을 확인하고 해상도별 최신 및 동률·현재 사용 해시를 모두 보존한다. 현재 배경을 판별하지 못하면 건너뛴다. 원본·영상·설정 화면 표지는 제외한다. |
| F02 | 우선 | A2282 · ~/.zcompdump | [compinit 생성물](https://zsh.sourceforge.io/Doc/Release/Completion-System.html)만 허용한다. 표준 파일명과 덤프 헤더를 확인한다. 임의 접미사·백업·사용자 함수·completions·기록은 보존한다. 절감량은 작을 수 있다. |
| F03 | 우선 | D1827–1857 · ~/.rustup/downloads | 이름이 SHA-256인 완성 압축본 중 내용 해시와 설치된 구성요소가 일치하는 사본. 설치·갱신 중이거나 partial, toolchains, 설정이면 제외한다. |
| F04 | 후속 | D846–871 · ~/.npm/_prebuilds | 패키지·버전·플랫폼이 일치하는 설치 완료 네이티브 모듈의 완성 다운로드만. _npx, _cacache, 로그, 사용자 지정 루트 제외. 이름의 짧은 해시를 내용 증명으로 쓰지 않는다. |
| F05 | 우선 | D1125 · ~/.pyenv/cache | 로컬에 설치된 CPython 버전과 배포 체크섬이 맞는 공식 소스 압축본. 설치 환경·패치·사용자 미러의 고유 파일은 남긴다. |
| F06 | 우선 | D1861 · ~/.rbenv/cache | 설치된 Ruby와 버전·배포 체크섬이 맞는 완성 압축본. 사용자 제작 소스와 빌드 작업 폴더는 제외한다. |
| F07 | 후속 | D1863 · ~/.gem/ruby/버전/cache/*.gem | 같은 이름·버전·플랫폼의 설치본과 공식 배포 근거를 확인한 패키지. 로컬 빌드, 사설 gem과 배포용 vendor/cache는 보존한다. |
| F08 | 후속 | D878 · ~/Library/Caches/pnpm/metadata* | 지원 버전의 공용 레지스트리 응답 메타데이터만. 인증·사설 원본·공유 store·dlx·오프라인 전용은 제외한다. |
| F09 | 우선 | D5361–5362 · ~/Library/Caches/composer/files 및 이전 ~/.composer/cache/files | [Composer의 배포용 ZIP](https://getcomposer.org/doc/06-config.md#cache-files-dir) 중 패키지·공개 출처·무결성을 확인한 파일. repo, vcs, 롤백 파일, 사설 배포본은 제외한다. |
| F10 | 우선 | D5255–5306 · ~/.local/share/NuGet/http-cache | [전역 설치 폴더와 별개인 HTTP 캐시](https://learn.microsoft.com/en-us/nuget/consume-packages/managing-the-global-packages-and-cache-folders)에서 동일 패키지의 설치가 확인되는 다운로드 사본. dotnet·MSBuild·Mono 유휴 조건. plugin-cache·plugins-cache·전역 packages는 제외한다. |
| F11 | 후속 | D429–599 · Conda·micromamba의 확인된 패키지 루트 | [tarball](https://docs.conda.io/projects/conda/en/latest/commands/clean.html) 중 해제된 동일 패키지가 남은 완성 파일만. 공유 루트, 환경, 링크된 설치 데이터와 로그는 제외한다. 명령 전체는 호출하지 않는다. |
| F12 | 우선 | D5310–5357 · ~/Library/Arduino15/staging/{packages,libraries} | 보드·라이브러리 설치가 끝나고 설치 목록·체크섬과 일치하는 압축본. IDE와 CLI가 꺼져 있어야 한다. 스케치·설치 라이브러리·사용자가 넣은 ZIP은 보존한다. |
| F13 | 후속 | D3761, 3763 · ~/.expo/schema-cache 및 versions-cache | 공식 응답 형식이 맞는 독립 스키마·버전 정보. state.json, 토큰, 설치 앱, 모듈, 템플릿과 프로젝트 .expo는 별개다. |
| F14 | 후속 | D7439 · ~/.opam/download-cache | 지원하는 해시 경로와 내용이 일치하고 공개 원격 원본 또는 로컬 중복이 확인되는 아카이브. switch와 사용자 소스는 제외한다. |
| F15 | 후속 | D1141 · ~/.cache/ruff | 실제 [Ruff 캐시 경로](https://docs.astral.sh/ruff/configuration/)와 버전이 확인되는 분석 결과. 프로젝트의 .ruff_cache와 일반 숨김 폴더는 포함하지 않는다. |
| F16 | 후속 | D1142 · ~/.cache/mypy | [mypy 증분 분석](https://mypy.readthedocs.io/en/stable/command_line.html#cmdoption-mypy-cache-dir)에서 원본이 남은 모듈의 확인된 데이터·메타데이터 쌍만. SQLite 저장소와 프로젝트 루트는 제외한다. |
| F17 | 후속 | D1138–1139 · ~/Library/Caches/pdm/{hashes,metadata} | 재계산 가능한 패키지 해시와 공용 메타데이터만. http 응답 묶음, wheels, packages, plugins, 가상환경은 제외한다. |
| F18 | 후속 | D1135 · ~/Library/Caches/pypoetry/cache | 저장소를 식별할 수 있는 공용 인덱스 응답만. 직접 만든 wheel, artifacts, 가상환경과 사설 배포처는 제외한다. |
| F19 | 후속 | D2127 · ~/.kube/cache/discovery | 재조회 가능한 API 리소스 목록의 알려진 형식만. 비공개·오프라인 클러스터는 보류한다. http, 토큰, kubeconfig와 플러그인 자료는 제외한다. |
| F20 | 후속 | D1862 · ~/.gem/specs | 공개 RubyGems 원격 규격의 재다운로드 가능한 사본만. 설치본의 specifications, Bundler 로컬 캐시, 사용자 저장소는 제외한다. 역직렬화로 검사하지 않는다. |

형식·해시·설치 정보는 로컬에서 확인 가능한 근거를 우선한다. 출처 확인을 위해 임의로 패키지 이름이나 파일명, 사설 서버 정보를 외부에 보내지 않는다. 공개 출처도 장기 가용성을 보장하지 않는다. 위 검사를 통과해도 재생성 비용이 크거나 사용자의 오프라인 작업이 걸려 있으면 자동 포함하지 않는다.

## 일괄 보류했던 나머지 항목의 재판정

### 도구를 통해서만 한 번에 정리할 수 있는 후보

| 대상 | 결론 |
|---|---|
| npm _cacache·tnpm, Zed 내 npm D840–884, A637 | [npm의 무결성 검사와 재요청](https://docs.npmjs.com/cli/v11/commands/npm-cache/)을 고려하면 일반 캐시 정리 후보가 맞다. 인덱스와 본문을 직접 분리하지 않는다. 도구가 미리 본 범위 외에 _npx나 새 파일까지 바꿀 수 있으면 보류한다. |
| uv D237–264, pnpm store D609–750 | 사용하지 않는 항목의 정리는 유력하다. [uv는 저장소 직접 수정을 금한다](https://docs.astral.sh/uv/concepts/cache/). 전용 prune의 대상과 동시성·오프라인 영향이 확인될 때만 검토한다. pnpm store 전체 삭제는 제외한다. |
| Go D1155–1439 | [빌드 캐시와 모듈 다운로드](https://go.dev/cmd/go/)를 나눈다. 빌드 결과는 재생성 비용과 실행 범위 확인 후 후보로 삼는다. 모듈 원본·fuzz 입력은 보호한다. |
| GitHub CLI D267–428 | 활성 경로가 고정되고 전용 캐시만 비우는 버전에서 검토한다. 인증·설정은 보존한다. |
| Dart 분석 드라이버 D5223–5245, Clang 모듈 D1069–1113, PyInstaller D1046–1067 | 재생성되는 유력한 대상이다. Dart의 바이트 저장소, Darwin 사용자 전용 경로, 변환한 바이너리 캐시를 각각 검증한다. 사용 중인 분석기·컴파일러와 연결된 색인을 피한다. |
| 미리보기·이미지 U1491, A2087, 2099–2100, 2297 | 음악 표지, Spacedrive 썸네일, Podcasts 표지, WeType 이미지의 전용 사본만 후속 검증한다. 원본 부재, 개인 이미지, 불명확한 .img, 사전 업데이트는 보존한다. |

### Agent가 조사할 것, 보호할 것, 보고만 할 것

| Mole 구역·근거 | 판단 |
|---|---|
| 1 시스템 S281–968, T12–100 | 관리자 캐시·로그·GPU·아이콘·브라우저 서명 복제본과 OS 설치 프로그램은 제외한다. 스냅숏은 보고한다. |
| 2 기본 U46–758, O10–118 | 모든 앱의 캐시를 한꺼번에 비우지 않는다. 알려진 하위 규칙만 허용한다. 로그는 보존 기간 선택, 휴지통·최근 목록·메일 첨부·Finder 메타데이터는 보호한다. |
| 3 앱 U1243–1975 | F01과 Quick Look을 분리한다. 저장 상태·자동 저장본·Apple ID·연락처·메시지·위치·추천·클립보드·임시 다운로드는 보호한다. App Store, Help, Stocks, CoreDevice, WebKit 등 루트만으로는 판단하지 않는다. |
| 4 브라우저 U764–1232, 2320–2633, C80–273 | 위 전용 캐시만 확장한다. CacheStorage, ScriptCache, 로그인, 확장 상태, 오프라인 자료는 보호한다. CRX·이전 프레임워크·업데이트는 분리하며 대형 모델은 용량을 알린다. |
| 5 클라우드·Office U2634–2745 | Baidu의 코드 캐시만 분리할 수 있다. Dropbox, Drive, Box, OneDrive, Office, iWork, 메일의 동기화·복구·로컬 전용 자료는 보호한다. |
| 6 JS·Python·언어 D190–1939, 2136–2188, 5361–5379, 7404–7441 | 위 F 규칙 이외 Corepack·Bun·Yarn·mise·Bundler·CPAN·Hex·pre-commit과 TS 타입·node-gyp·Electron은 설치 및 재다운로드 비용을 조사한다. pytest의 지난 실패 목록, Jupyter 연결과 모델·학습 자료는 보존한다. Vite·Webpack·Parcel·ESLint·Prettier는 도구별 구조 확인 전 보류한다. |
| 6 프로젝트 C274–1633, P55–109 | 직접 연결한 프로젝트만 검토한다. [파이썬 바이트코드](https://docs.python.org/3/tutorial/modules.html#compiled-python-files)는 원본·미추적 상태·실행 여부를 확인해도 현재 프로젝트 승인 절차를 유지한다. .next/cache, .dart_tool, build도 같다. |
| 6 모바일·빌드 D2189–4000, A5–695 | DerivedData, Xcode·Android 빌드, Gradle build-cache, SwiftPM, 시뮬레이터 캐시는 비용과 사용 여부를 조사한다. Xcode Archives·Products·기기 상태·심볼·미저장 추적·SDK·IDE·daemon은 보호한다. 주석 처리된 CocoaPods·Flutter 호출은 세지 않는다. |
| 6 컨테이너·서버·개발 서비스 D1940–2135, 5380–5508 | [Docker builder prune](https://docs.docker.com/reference/cli/docker/builder/prune/)과 이미지·BuildX, Nix GC는 공유 범위가 넓다. CI 작업물, DB, API 요청·비밀값, 캡처 자료, curl·wget의 불명확한 경로도 즉시 삭제하지 않는다. |
| 6 AI 도구·Homebrew D4001–5210, 5510–7403, W11–695 | 앱별 웹 캐시만 분리한다. CLI 버전·복원 기록·런타임·마켓플레이스·worktrees는 보호한다. 고아 서버는 보고하고 종료하지 않는다. Homebrew 서비스 로그는 진단, 오래된 설치본은 별도 검토다. |
| 7 메신저·편집·3D A696–2041 | 명시한 웹 캐시를 제외한 채팅·문서·원격 연결은 보존한다. Adobe·Final Cut·DaVinci·JianyingPro·Blender의 렌더·파형·프록시는 원본과 다시 만드는 비용을 먼저 확인한다. Fusion 버전은 건드리지 않는다. |
| 7 미디어·게임·다운로드 A2042–2258 | 표지와 썸네일은 별도 검증한다. 스트리밍 임시 조각·오프라인 영상·토렌트·NeatDM 조각·Steam depot은 보호한다. 게임 셰이더는 플레이 전 재컴파일 비용을 보여 준다. |
| 7 셸·유틸리티·노트·업데이트 A2259–2494 | F02만 우선한다. less·Vim 기록, 사전, 메일·할 일, 캡처 원본, 노트와 원격 설정은 보호한다. Lark·Ego·Tabbit·Futu 업데이트는 설치 완료·롤백 여부가 필요하다. |
| 8 가상화 U2746–2895 | 앱 캐시·Lima 다운로드는 재취득 비용부터 본다. VM, 디스크, 스냅숏과 Tart 일괄 정리는 제외한다. |
| 9 앱 지원 U2896–3274 | 등록한 앱의 코드·그래픽·네트워크만 분리한다. 임의의 Cache, CachedData와 그룹 컨테이너 전체는 제외한다. Crashpad·로그는 진단 기록이다. |
| 10 잔여물 O119–2800, H76–160 | 미설치 추정만으로 영구 삭제하지 않는다. 잔여 캐시는 검토, Claude VM·저장 상태·서비스·컨테이너 메타데이터는 보호, LaunchAgents는 보고한다. |
| 11–13 U4570–4579, U3275–3410, S969–1497 | Rosetta·업데이트는 제외한다. IPSW는 재사용 여부를 검토한다. Time Machine 중단 백업·기기 백업은 보호한다. |
| 14–15 U3418–4553, H161–500 | 대용량 모델·개발 환경·워크트리·프로젝트 산출물은 이 단계에서 보고한다. 별도 mo purge를 실행하지 않는다. 워크트리 총량을 회수 가능량에 더하지 않는다. |
| 외장 볼륨 U1976–2319, O10–118 | 임시 항목과 .DS_Store, AppleDouble 삭제는 별도 권한·메타데이터 문제가 있어 제외한다. |

## 검증 범위와 실행 전 확인할 점

- 기준 소스는 [Mole 실행 순서](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1971-L2089)와 설치본이다. [기존 색인](MOLE_CLEAN_INDEX.md)의 11개 파일 해시가 일치했다. 일반 15구역, 외장 분기, [개발 도구 35단계](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7476-L7528), [앱 21그룹](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2497-L2521)을 기준으로 검토했다. [재검토 색인](MOLE_CLEAN_REVIEW_INDEX.md)은 기존 566곳과 별도 도우미 호출 116곳을 연결한다. 동일 대상의 반복·보조 함수·안내도 포함한다.
- 현재 미리보기는 6초·25,000항목·2,000묶음 제한을 공유한다. 경로만 늘리면 뒤에 배치한 앱을 계속 놓칠 수 있다. 앱별로 점검 시간을 나누고 미완료를 별도로 표시한다. 패키지 관리자 스크립트가 다른 프로세스 이름으로 실행될 수 있어 [현재 프로세스 검사](../../packages/dahri-core/src/dahri_core/maintenance/handle_guard.py) 외에 소유 앱과 보조 프로세스 확인이 필요하다.
- 확장 전에는 앱별 임시 프로필에서 실제 생성 → 종료 → 미리보기 → 파일 변경·앱 재실행 시 제외 → 버튼 한 번 → 재실행·재생성과 사용자 상태 보존을 확인한다. 다운로드 사본은 설치본의 무결성과 오프라인 사용 가능 여부까지 확인한다. 실패·미확인 항목은 사용자 승인으로 우회하지 않는다.
- 이번 작업에서는 mo clean과 그 미리보기, 실제 삭제, 사용자 프로필 검사, 앱 설치·배포를 실행하지 않았다. 이 문서는 정책 재검토 결과이며 실행 권한을 변경하지 않는다.
