# Mole의 macOS 정리 범위와 따리의 판단 기준

2026-12-18 · macOS CLI · [Mole V1.77.0, 93c4541](https://github.com/tw93/Mole/releases/tag/V1.77.0) · [세부 호출 위치 색인](MOLE_CLEAN_INDEX.md)

**즉시 정리 후보는 네 종류의 파일로 좁힌다.** Homebrew 사전 빌드 패키지(bottle), Cargo 압축 패키지, pip HTTP 응답, Quick Look 미리보기다. 같은 폴더 안에서도 형식과 용도를 확인할 수 없는 파일은 남긴다. 프로젝트 캐시는 따리가 먼저 조사하고 사용자가 항목별로 결정한다. 휴지통 비우기, 백업 삭제, 앱 종료, 관리자 작업은 이 흐름에서 제외한다.

## 범위와 근거

- 기준은 이 Mac에 설치된 Homebrew 패키지 `/opt/homebrew/Cellar/mole/1.77.0/libexec`의 셸 소스다. 인접한 `.brew/mole.rb` 1–6, 25–35행에서 원본 태그와 설치 대상을 확인했다. 공식 릴리스와 아래의 태그 고정 링크를 함께 사용한다. 이후 버전, Windows, GUI 앱에 이를 그대로 적용하지 않는다.
- [진입점](https://github.com/tw93/Mole/blob/V1.77.0/mole#L404)에서 [기본 순서와 분기](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1971-L2089)를 따라갔다. 기본 **15개 구역의 20개 호출**과 이를 대체하는 **외장 볼륨 1개 호출**을 대조했다. 개발 도구 35개 단계(D7476–7528), 앱 21개 그룹(A2497–2521)은 반복문과 콜백을 풀어 아래에 나눴다. 초기화와 자체 캐시 청소도 포함했다. 번호는 실행 순서이며 맥에 따라 건너뛴 구역이 생긴다.
- 표의 근거는 설치본 행이다. [B = bin/clean.sh](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh) 외에는 [lib/clean](https://github.com/tw93/Mole/tree/V1.77.0/lib/clean)의 [U user](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh), [S system](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh), [D dev](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh), [A app_caches](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh), [O apps](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh), [C caches](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh), [H hints](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh), [P purge_shared](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh), [W brew](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh), [T snapshots](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/snapshots.sh) 파일이다.
- 이 10개 모듈과 B에서 줄 첫머리의 함수 정의를 세면 각각 U 93, S 20, D 201, A 84, O 31, C 31, H 15, P 15, W 19, T 3, B 35개다. 총 547개에는 공용 함수와 다른 명령용 보조 함수도 들어간다. [색인](MOLE_CLEAN_INDEX.md)에서 이 함수들과 주요 호출 위치 566곳을 대조할 수 있다. 중첩 함수와 별도 core 파일은 이 수에서 뺐다. 한 번의 실행에서 지우는 항목 수로 해석할 수 없다. 별도 명령인 `purge`, `installer`, `uninstall`, `optimize`, `analyze`의 실행은 범위 밖이다.
- 소스 조사에서는 Mole 실행, 미리보기, 사용자 데이터 탐색과 삭제를 모두 생략했다. 아래의 **Mole 동작**은 조건을 통과하면 코드가 시도하는 일이다. **따리 판단**은 제품 설계 기준이다. 설치된 앱의 지원 여부나 실측 효과까지 입증하지 않는다.

## 따리의 두 가지 정리 방식

| 판단 | 허용 범위 |
| --- | --- |
| **즉시** | 사용자가 즉시 정리를 요청했을 때 아래 조건이 모두 맞는 파일만 처리한다. 누락, 경합, 재확인 실패 시 제외한다. |
| **Agent** | 비용·사용 여부·소유 앱·재생성 가능성을 먼저 정리하고 항목을 제시한다. 개별 선택과 직전 재검사가 필요하다. 별도 구현과 검증을 마친 항목만 이동하고 복원을 제공한다. |
| **보고** | 허용된 범위에서 차지하는 크기, 이유나 소유 도구만 표시한다. 정리 합계에 넣지 않는다. |
| **보호** | 사용자 권리, 직접 작성한 내용, 복구 수단, 로그인·세션 또는 실행 상태를 잃을 수 있다. 정리 후보에서 제외한다. |
| **미지원** | 관리자 권한, 다른 도구의 광범위한 변경, 프로세스 종료, 외장 볼륨 등 별도 정책이 필요한 작업이다. 호출하지 않는다. |

**기존 구현과의 관계** · 조사 시작 시점 `798e4a3`의 [정리 후보 목록](../../packages/dahri-core/src/dahri_core/maintenance/clean_catalog.py)에는 폴더 단위 규칙도 있다. [프로젝트 정리 기준](../plan/PREPARED_CACHE_SELECTION.md)은 설치 근거, Git, 최근 변경, 작업 중 여부를 확인하고 선택한 항목만 복원 대기함에 옮긴다. [제품 계획](../plan/MAC_CLEAN_FOCUS.md)의 원칙대로 같은 볼륨 내 이동량과 실제 여유 공간 증감은 따로 센다. 아래 네 가지는 [즉시 정리 구현](../../packages/dahri-core/src/dahri_core/maintenance/clean_now.py)의 **파일 단위 정책**이다. 홈에서 미리 본 항목과 다시 검사한 항목의 식별값이 일치하면 파일을 직접 삭제한다. 즉시 삭제에는 복원 대기함이 없다. 카탈로그 항목이나 Mole의 호출 한 줄만으로 실행 권한을 넓히지 않는다.

| 즉시 후보 · 모두 수정 후 7일 이상 | Mole에서 출발한 범위 | 따리에서 남길 것과 한계 |
| --- | --- | --- |
| Homebrew · `~/Library/Caches/Homebrew/downloads/` 바로 아래 64자리 16진수와 `--`로 시작하고 `.bottle.tar.gz` 또는 `.bottle.숫자.tar.gz`로 끝나는 완성 파일 | D7514–7528은 downloads의 일반 글로브를 처리하고 W312–459의 별도 명령도 호출한다. | Cask, API, lock, 부분 다운로드, 이름이 다른 파일과 설치본은 제외한다. [brew cleanup](https://docs.brew.sh/Manpage)은 설치된 구버전도 지울 수 있어 호출하지 않는다. |
| Cargo · `~/.cargo/registry/cache/`의 `index.crates.io-1949cf8c6b5b557f` 또는 `github.com-1ecc6299db9ec823` 바로 아래의 표준 패키지 `*.crate` | D1589–1742, 1795–1859는 Cargo 및 rustup의 실제 루트와 프로세스를 확인해 각 다운로드 트리를 처리한다. | [Cargo의 압축본과 소스 구분](https://doc.rust-lang.org/cargo/guide/cargo-home.html)에 따라 src, index, git, 인증·설정, 다른 레지스트리, 사용자 지정 루트, rustup을 제외한다. 경로 형식은 바뀔 수 있다. |
| pip · `~/Library/Caches/pip/http-v2/`의 첫 5글자에 맞는 5단계 폴더에 56자리 소문자 16진 키의 메타데이터(접두부 `cc=4,`)와 `.body`가 함께 있고 둘 다 오래된 경우 | D1115–1124는 pip3가 확인한 위치에 `pip3 cache purge`를 요청한다. | [pip 캐시 문서](https://pip.pypa.io/en/stable/topics/caching/)상 HTTP와 로컬 빌드 wheel은 다르다. 짝이 깨졌거나 구조가 바뀌었거나 별도 위치인 경우, wheels와 이전 http는 남긴다. |
| Quick Look · `~/Library/Caches/` 아래의 `com.apple.QuickLook.thumbnailcache`와 `Quick Look` 직계 파일 중 32·40·64자리 소문자 16진 이름과 png·jpg·jpeg 확장자, 이미지 헤더가 확인된 미리보기 | U1452–1453은 해당 경로와 별도 `~/Library/Caches/Quick Look/*`를 폭넓게 지정한다. | 그 외 이미지, DB 및 부속 파일, 폴더 자체는 남긴다. [Apple의 썸네일 API](https://developer.apple.com/documentation/quicklookthumbnailing)에서 파일 배치 규약을 확인할 수 없다. 실기기에서 일치하는 파일이 없을 수 있다. |

경로와 이름은 첫 필터다. Homebrew와 Cargo는 tar 첫 헤더와 끝 블록, gzip 압축의 무결성을 확인한다. 압축 해제 결과를 디스크에 쓰지 않는다. 파일당 해제 크기 1 GiB, 점검 6초, 탐색 25,000개, 후보 2,000묶음의 상한을 적용한다. 점검이 미완료된 파일은 남긴다. pip는 쌍을 먼저 확인하지만 파일별로 삭제하므로 도중에 실패하면 한쪽만 남을 수 있다. 소유자, 일반 파일 여부, 링크·마운트, 사용 중 여부, 자료의 형식과 동일성을 확인할 수 없으면 건너뛰는 것이 기준이다. 해시처럼 보이는 이름이 내용이나 원격 배포처의 유효성을 보증하지 않는다. 재설치 때 네트워크나 재생성 시간이 들고, 오프라인 또는 배포 중단 시 다시 받지 못할 수 있다.

## 공통 동작과 예외

| 근거 | Mole 동작 | 따리 판단 |
| --- | --- | --- |
| B6–54, 564–670, 1650–1800, 2379–2438 | root 실행을 거절한다. 실제 작업 전에 쓰기 가능성을 점검한다. 기존 sudo 인증을 활용하고 대화형 실행에서 선택을 받는다. 비대화형과 미리보기는 기존 인증이 없으면 시스템 구역을 생략한다. 사용자 영역의 변경은 계속될 수 있다. | **미지원** · sudo 세션이 있어도 관리자 작업에 쓰지 않는다. |
| B127–135, 2393–2415, [base.sh 180–279](https://github.com/tw93/Mole/blob/V1.77.0/lib/core/base.sh#L180-L279), [450–669](https://github.com/tw93/Mole/blob/V1.77.0/lib/core/base.sh#L450-L669) | `--whitelist`는 보호 목록 관리로 빠진다. `--select`, `--categories`, `--exclude`는 거절한다. 기본 보호에는 Finder 메타데이터, iCloud 문서, Playwright·Cypress, JetBrains, Gradle 등이 있다. 별도로 FontRegistry, Spotlight, CloudKit, kitty, Poetry 환경, renv, pnpm dlx, PDM 패키지·플러그인, llama.cpp, Buzz 등을 강제로 보호한다. | **보호** · 사용자가 보호한 경로의 부모를 한꺼번에 지우지 않는다. Mole의 사용자 설정을 따리의 승인으로 해석하지 않는다. |
| B774–1649, [app_protection.sh 462 이하](https://github.com/tw93/Mole/blob/V1.77.0/lib/core/app_protection.sh#L462), [file_ops.sh 1359–2546](https://github.com/tw93/Mole/blob/V1.77.0/lib/core/file_ops.sh#L1359-L2546) | 일반 경로는 정규화, 보호·예외, 실행 상태, SQLite 사용, 경로 교체 등을 검사한다. 콜백마다 추가 검사가 다르다. `safe_remove`와 `safe_sudo_remove`는 조건에 따라 영구 삭제한다. 휴지통으로 옮기는 별도 함수가 있다고 해서 이 경로를 복원할 수 있는 것은 아니다. 위험 등급은 디버그 출력용이다. | **보호** · 광범위한 삭제 함수를 그대로 연결하지 않는다. 별도 도구의 명령, 직접 삭제, 신호 전송은 일반 파일 검사와 따로 본다. |
| B84–125, 221–563, 1801–1970, 2091–2339, C13–77, O119–161, 524–566 | `-n`과 `--dry-run`은 대상 삭제를 건너뛰지만 임시 원장과 `~/.config/mole/clean-list.txt`, 권한 확인 표시, 앱 목록 캐시 등을 쓸 수 있다. 실제 실행에서는 `~/.cache/mole` 바로 아래 일반 `*.cache`가 있으면 그것과 `overview_sizes.json`을 백그라운드에서 삭제한다. | **미지원** · Mole의 자체 상태를 쓰거나 지우지 않는다. 미리보기에는 민감한 경로가 포함될 수 있다. |
| B329–563, 2105–2339, D82–189 | 같은 객체와 실측한 상위 경로의 중복을 조정한다. 측정 누락, 시간 초과, 활성 앱에 따른 건너뛰기, 신호로 인한 중단이 가능하다. 일부 도구 실패는 이후 단계로 넘어간다. 정리 후 사용률 90% 이상이고 남은 공간이 30 GB 미만이면 분석을 권한다. | **보고** · 후보 예상량, 처리한 파일의 크기, 실제 디스크 증감, 미확인을 구분한다. 중단 전에 바뀐 항목이 있을 수 있다. |

## 1–5. 시스템과 사용자 앱

| 구역과 근거 | Mole이 시도하는 일 | 따리 판단과 이유 |
| --- | --- | --- |
| 1 System · S281–466, 816–968 | 시스템 정리 허용 시 `/Library/Caches`의 cache·tmp·log, 시스템 DiagnosticReports, `/private/var/log`의 log·gz·asl, Adobe·CreativeCloud·adobegc 로그, diagnostics·DiagnosticPipeline·powerlog에서 7일 기준을 적용한다. MemoryLimitViolations는 30일이다. 전체 120초 제한이 있다. | **미지원** · 권한이 필요하고 장애 원인 추적 자료가 사라진다. 활성 대용량 powerlog 안내는 **보고**(S92–110). |
| 1 · S62–91, 154–272, 456–594 | `/Applications/Install macOS*.app` 중 14일 이상, Apple 서명, 설치·업데이트 비활성, 동일 객체 조건을 확인한다. 현재 주 버전을 알면 설치 프로그램의 플랫폼 주 버전도 대조한다. Software Update 관리 폴더와 일반 시스템 tmp는 유지한다. | **보호** · OS 복구·설치 파일이다. 14번의 용량 안내와 구분한다. |
| 1 · S595–815, [browser_clones.sh 4–145](https://github.com/tw93/Mole/blob/V1.77.0/lib/core/browser_clones.sh#L4-L145) | Chrome·Chromium·Helium·Brave 및 Origin·Edge·ego lite 계열의 유휴 서명 복제본은 사용자 권한으로 처리한다. 시스템 아이콘 저장소, 접근 가능한 Darwin C 하위의 gpuarchiver·metal·metalfe 중 하루 이상 변경되지 않은 항목, idleassetsd의 60분 넘은 CFNetwork 임시 다운로드도 대상으로 삼는다. | **미지원** · 시스템 서비스와 실행 중인 앱에 영향을 준다. 선택한 배경 영상은 **보호**한다. |
| 1 · S1498–1547, T12–100 | 로컬 APFS 스냅숏은 개수와 소유 앱만 읽는다. Time Machine 설정·활동 상태에 따라 해당 행을 생략한다. 다른 백업 앱도 구분한다. 네트워크 볼륨 또는 마운트 표 불명이면 조회를 생략한다. | **보고** · 복원 지점은 **보호**한다. 개수를 회수량으로 바꾸지 않는다. |
| 2 User essentials · U176–502 | `~/Library/Caches/*`를 넓게 훑는다. Google, mbx, Homebrew, Ardia, TypeScript는 별도 처리하거나 남긴다. Deno 루트가 불명확하면 이 일괄 처리를 멈춘다. 재배치한 Rust 도구, 잠금·소켓 등도 살핀다. 사용자 Logs와 안쪽 DiagnosticReports의 항목도 처리한다. | **Agent** · 소유자를 확인한 재생성 캐시와 오래된 로그만 검토한다. 시스템 로그의 7일 기준을 사용자 전체에 적용했다고 보지 않는다. |
| 2 · U46–175, 490–522 | 사용자 휴지통의 직계 항목을 숨김 항목까지 직접 삭제한다. 전체 디스크 접근이 없어 목록을 못 읽으면 건너뛴다. 최근 앱·문서·서버·호스트 목록(sfl, sfl2)과 recentitems.plist도 지운다. | **보호** · 복원 기회와 개인 사용 기록을 잃는다. |
| 2 · U600–758 | 두 Mail Downloads 위치에서 기본 5 MiB 이상인 폴더의 30일 지난 첨부 사본을 검사한다. Mail 종료, 소유자, 단일 링크, 파일과 폴더의 시각 등으로 편집되지 않은 사본을 추정한다. | **보호** · 메일 서버에 원본이 남아 있는지 입증하지 못한다. |
| 2 · U1233–1241, O10–118 | 기본 보호를 해제하면 홈 깊이 5까지 .DS_Store를 찾는다. MobileSync, Developer, .Trash, node_modules, .git, Library/Caches 등을 건너뛴다. | **보호** · Finder 보기 설정이 바뀐다. AppleDouble은 외장 분기에 있다. |
| 3 App caches · U1243–1265, 1440–1474 | 저장된 앱 상태, 사진 분석, akd, WebKit 네트워크, DiagnosticReports, Quick Look, 아이콘, IdentityCaches, Siri 제안, 30일 지난 CrashReporter 파일, 메시지 스티커와 첨부 미리보기를 다룬다. 자동 저장본, 캘린더 인덱스와 메시지 원본은 제외한다. | **즉시**는 앞의 썸네일만 해당한다. **Agent**는 재생성 캐시와 진단 자료에 한한다. 저장 상태·인증·제안·메시지 관련 자료는 **보호**한다. |
| 3 · U523–599, 1455 | Downloads 최상위의 download·crdownload·part를 열고 있는지 재검사한다. 이 호출에는 최소 보관 일수가 없다. | **보호** · 멈춘 다운로드도 이어받을 수 있다. |
| 3 · U1355–1439, 1475–1510 | 현재 화면과 관련된 해시와 최신 렌더링을 고려해 7일 지난 배경 BMP를 거른다. mediaanalysisd, App Store, Configurator, aerials 임시 항목, geod, Stocks, Help, 지도, Memoji, 음악 표지, CoreDevice, Neptune, Apple Media Services, Duet, parsecd, Apple Python 캐시·임시 파일도 지정한다. | **Agent** · 사용자 소유의 재생성 파일만 검토한다. 원본 배경·미디어와 컴파일 모델(E5RT)은 **보호**한다. |
| 3 · U1272–1354, 1511–1975 | 샌드박스 Data/Library/Caches를 앱별로 검사한다. 공유 컨테이너는 Apple 그룹을 제외하고 Logs·Library/Logs와 보호되지 않은 그룹의 tmp·Caches 계열을 살핀다. Safari 확장 등도 확인한다. Handoff shared-pasteboard는 별도 60분 기준이다. | **Agent** · 격리된 앱 캐시·로그만 검토한다. 공유 상태와 클립보드는 **보호**한다. 시간 제한과 읽기 실패를 빈 폴더로 보지 않는다. |
| 4 Browsers · U939–1047, 2320–2633 | Safari, Chrome, Chromium, Edge, Ardia, Arc, Dia, Brave, Helium, Yandex, Firefox, Opera, Vivaldi, Comet, Orion, Zen, QQ Browser, BrowserOS별로 HTTP·코드·GPU·Dawn·셰이더, CRX, 충돌 기록 등을 다룬다. Chrome은 온디바이스 모델·분류기·최적화 모델, GoogleUpdater는 CRX와 old 파일도 포함한다. 앱별 경로와 실행 검사가 다르다. | **Agent** · 종료가 확인된 프로필의 재생성 파일만 검토한다. 다운로드한 모델, 인증, 확장 상태와 오프라인 데이터는 **보호**한다. |
| 4 · B59–82, C80–273, U2380–2597 | Chrome·Arc·Dia·Brave·Vivaldi 등의 Service Worker CacheStorage를 origin별로 살핀다. index.txt의 호스트와 경로에서 웹 편집기, Google 문서·메일, GitHub·GitLab, 온라인 IDE, Notion·Figma·Linear·Excalidraw 등 보호 도메인을 확인한다. 인덱스 읽기 오류와 인덱스 부재는 다르게 처리한다. ScriptCache는 제외한다. | **보호** · 도메인 목록만으로 로컬 초안과 오프라인 사용을 판별할 수 없다. 다른 앱에서 같은 헬퍼를 불러도 동일하다. |
| 4 · U764–938, 1048–1232 | Chrome·Edge·Brave 앱 번들의 이전 프레임워크를 정리한다. Current와 더 최근에 준비한 업데이트를 보존하며 시스템 정리와 sudo 세션이 있으면 권한을 쓸 수 있다. EdgeUpdater는 설치 버전보다 낮은 항목을 제거하고 버전을 모르면 최신을 남긴다. | **미지원** · 설치된 앱 번들과 업데이트 상태가 달라진다. |
| 5 Cloud & Office · B2342–2377, U1039–1047, 2634–2745 | Dropbox, Google Drive, Baidu Netdisk 및 코드 캐시, Alibaba Cloud, Box, OneDrive 캐시를 살핀다. 같은 제한 시간 안에서 Word·Excel의 컨테이너 캐시·임시 파일·로그, PowerPoint, Outlook, iWork, WPS, Thunderbird, Mail 캐시를 다룬다. | **Agent** · 앱이 종료된 로컬 캐시에 한한다. 동기화 중인 원본, 오프라인 사본, 복구·메일·로그인 상태는 **보호**한다. |

## 6. 개발 도구

이 구역의 원래 순서는 D7476–7528이다. 아래에서 **Agent**는 파일을 검토하는 역할이다. 패키지 관리자가 여러 경로를 한꺼번에 바꾸는 명령을 그대로 실행하는 기능은 **미지원**이다. 도구별 실제 경로를 확인하지 못했을 때의 대체 동작도 다르다.

| 근거 | Mole 동작과 조건 | 따리 판단과 이유 |
| --- | --- | --- |
| D190–225, 609–892 | npm 설정 위치의 강제 캐시 정리와 기본·별도 위치의 _cacache, _logs, _prebuilds를 처리한다. 설치된 pnpm별 중복을 뺀 store prune, pnpm metadata, Corepack cache clean, Bun pm cache rm, tnpm 캐시·로그, Yarn v1도 다룬다. Bun·Corepack은 도구가 없을 때 파일 경로 분기가 있다. | **Agent** · 도구별 단위로 검토한다. 공유 store, dlx, 실행 파일, 설치 환경은 **보호**한다. [npm의 내용 주소 기반 저장소](https://docs.npmjs.com/cli/v11/commands/npm-cache/)는 낱개 삭제 목록으로 쓰지 않는다. |
| D237–266, 429–599, 1039–1068, 1115–1154 | pip purge 외에 pyenv, Poetry 캐시·artifacts, PDM hashes·http·wheels·metadata, uv prune 또는 도구 부재 시 유휴 기본 캐시, Ruff, MyPy, pytest, PyInstaller bincache를 처리한다. Conda는 인덱스·압축본·로그, micromamba는 인덱스·압축본만 요청한다. | **즉시**는 pip HTTP 쌍으로 한정한다. 나머지 재생성 파일은 **Agent**다. 가상환경, 설치 패키지·플러그인, Jupyter 연결, 모델·학습 데이터와 실행 기록은 **보호**한다. |
| D1155–1491 | Go의 GOMODCACHE와 GOCACHE를 확인한 뒤 각각 go clean의 modcache·cache를 사용한다. mise는 캐시 위치를 조회하고 도구 명령이나 파일 정리로 분기한다. | **Agent** · 재빌드와 다시 받는 비용을 살핀다. 설치한 버전은 **보고**한다. |
| D1492–1742, 1795–1859, 1876–1939 | Cargo 레지스트리 압축본과 rustup downloads를 분리한다. 도구 루트, 심볼릭 링크 이탈, 실행 상태를 확인한다. 복수 Rust 툴체인은 안내한다. | **즉시**는 지정한 두 레지스트리의 압축본만 해당한다. rustup 다운로드는 **Agent**, 설치본은 **보고**, 소스와 인증은 **보호**다. |
| D1860–1875, 7430–7441 | rbenv 다운로드, gem 사양·패키지, Bundler, CPAN build, Hex, Opam 다운로드 캐시를 다룬다. | **Agent** · 패키지와 빌드 비용을 확인한다. CPAN sources, Mix 도구, Stack 컴파일러와 Cabal 소스는 **보호**한다. |
| D1940–2115 | 작동 중인 로컬 Docker 엔진을 확인한 뒤 168시간 조건의 builder prune과 dangling 이미지 prune을 실행할 수 있다. BuildX 캐시는 별도 파일 처리다. OrbStack 데이터는 크기 안내다. | **미지원** · 엔진 전체 정리는 여러 프로젝트에 영향을 준다. BuildX는 **Agent**, OrbStack은 **보고**, 볼륨·컨테이너는 **보호**한다. |
| D267–428, 2116–2135 | GitHub CLI의 gh config clear-cache, Kubernetes discovery·HTTP, 컨테이너 임시 항목, Google Cloud·Azure 로그, Nix의 nix-store --gc를 다룬다. | **Agent** · 도구별 캐시와 로그를 검토한다. Nix 전역 GC는 **미지원**, AWS 세션·kubelogin 토큰은 **보호**다. |
| D2136–2188, 7404–7429 | 편집기와 TypeScript 상태를 보고 타입 정의 캐시를 처리한다. Electron, node-gyp, Turbo, Vite, Webpack, Parcel, ESLint, Prettier, Oh My Zsh, pre-commit, curl·wget 캐시도 포함한다. | **Agent** · 다시 설치하거나 빌드할 비용을 본다. completions, Git lock, 설정·기록 백업은 **보호**한다. |
| C274–678, 708–1332, 1333–1633, P55–109 | 별도 프로젝트 검색 범위에서 .next/cache의 보이는 자식, pyc·pyo가 있는 __pycache__, .dart_tool과 이웃 build를 실제로 제거할 수 있다. Git 추적·중첩 저장소·경로 교체를 재검사한다. 사전 검색과 대체 스캔도 있다. | **Agent** · 프로젝트별로 직접 선택한다. Git 판정 실패, 최근 내부 변경, 소스·작업 사본은 **보호**한다. 15번의 안내와 구분한다. |
| D2189–2386, 2651–2840 | Android NDK 여러 버전은 안내한다. 시스템 정리가 허용되면 관리자 권한으로 최신 하나를 제외한 DeveloperDocumentation 인덱스와 시스템 CoreSimulator/Caches 항목을 처리한다. | NDK는 **보고**, 관리자 작업은 **미지원**이다. |
| D2387–2650, 3148–3731 | 부팅 여부와 테스트 활동을 확인하는 분기, XCTestDevices 직계 항목 정리, simctl 목록 조회와 unavailable 장치 삭제가 있다. 개발자 디렉터리와 초기 설정을 확인한다. 참조되지 않는 시뮬레이터 런타임 삭제 명령은 안내만 한다. | 장치 삭제는 **미지원**, 기기 안의 사용자 상태는 **보호**, 런타임은 **보고**한다. |
| D2841–3147, 3732–3766 | iOS·macOS·watchOS·tvOS·visionOS·xrOS DeviceSupport는 수정 시각순으로 기본 2개를 보존한다. 안쪽 Symbols 캐시·로그, 런타임 캐시, IB Support, Android Studio·빌드·SDK 캐시, SwiftPM, Expo Go·APK·시뮬레이터 앱·모듈·스키마·템플릿·버전 캐시도 포함한다. | **Agent** · 재빌드 가능 항목만 검토한다. 디버그 심볼, SDK 설치본과 Expo 인증은 **보호**한다. 주석 처리된 CocoaPods와 전역 Flutter 캐시 호출은 제외한다. |
| A5–539, D1743–1794 | Xcode 앱 캐시·Products·프로젝트별 DerivedData, 사용자 CoreSimulator 캐시·tmp·로그, 종료한 시뮬레이터의 AssetsV2, diagnostics, uuidtext, Caches, PRBPosterExtensionDataStore를 살핀다. Instruments의 미저장 추적 파일도 하루 기준으로 다룬다. | **Agent** · 프로젝트와 사용 상태를 확인할 수 있는 빌드 캐시만 검토한다. 미저장 추적 자료, 배포 산출물과 시뮬레이터 상태는 **보호**한다. |
| D3767–4000 | Gradle build-cache, notifications, daemon·workers를 조사한다. 데몬 상태와 보호 목록에 따라 건너뛴다. JetBrains Toolbox 채널의 current를 구분하고 이전 버전 기본 1개를 남긴다. IDE 로그도 정리한다. | **Agent** · 로그·빌드 캐시만 검토한다. IDE 제거는 **미지원**, Gradle 의존성 저장소와 롤백용 버전은 **보호**한다. |
| A555–695 | VS Code·Cursor·CodeBuddy CN의 Electron 캐시·로그·VSIX 등, 공동 CodeBuddy 확장 캐시·로그, Sublime, Zed 앱·npm 캐시·로그를 처리한다. VS Code·Insiders·Cursor는 .obsolete 최상위 true로 표시한 확장 폴더도 제거한다. | **Agent** · 앱 종료 후 캐시와 로그만 검토한다. 설치 확장과 웹 저장소는 **보호**한다. |
| D4001–4728, 5162–5210 | Claude Code, 독립·Cursor 내장 Cursor Agent, GitHub Copilot CLI, Claude Desktop의 묶음 버전을 정리한다. 활성 경로·버전을 확인하고 기본 이전 1개를 보존한다. | **미지원** · 설치 버전과 롤백 가능성이 바뀐다. |
| D4729–4865 | Playwright·Puppeteer·agent-browser 프로필을 쓰는 장시간 실행 프로세스 중 부모가 PID 1인 항목을 선별한다. 시작 시각과 PID를 재검사해 TERM, 남은 대상에는 KILL 신호를 보낼 수 있다. 2시간 이상 된 미사용 임시 프로필도 정리한다. | **미지원** · 브라우저 종료는 진행 중인 작업을 잃게 할 수 있다. 임시 프로필도 **보호**한다. |
| D4866–5161 | 한 시간 이상 된 현재 사용자 소유의 부모 PID 1 개발 서버·에뮬레이터에서 사라진 작업 폴더, 에이전트 워크트리, 임시 빌드 등 추가 근거가 있으면 안내한다. | **보고** · 프로세스에 신호를 보내지 않는다. 정상 서버와 작업 중인 워크트리는 **보호**한다. |
| D1069–1114, 5211–5379 | Composer, NuGet HTTP, Dart 분석, Bazel, Zig, Clang 모듈, Arduino staging 파일을 처리한다. 일부는 상위 경로·프로세스도 확인한다. | **Agent** · 빌드·다운로드 비용을 본다. 전역 NuGet packages, Dart Pub과 Deno 저장소는 **보호**한다. |
| D5380–5401, 7295–7301 | Terraform, Grafana, Jenkins workspace의 target, GitLab Runner, GitHub Actions, CircleCI, Sonar 캐시를 다룬다. Sequel Ace·Pro, Redis Desktop Manager·Insight, Navicat, DBeaver, MongoDB Compass 및 Unity, GitHub Desktop, SentryCrash·KSCrash·Crashlytics도 해당한다. | **Agent** · 소유 앱 캐시와 진단 자료만 검토한다. 공유 작업 공간, 실제 DB, Prometheus WAL과 Sonar 키 저장소는 **보호**한다. |
| D5402–5508 | Postman과 개별 파티션, Insomnia, TablePlus, Paw, Charles, Proxyman 캐시를 다룬다. | **Agent** · 프로필을 확인한다. 저장 요청·응답, 캡처, 비밀값은 **보호**한다. |
| D5510–5635, 6892–6950, 7295–7403 | Codex Desktop의 Default, 1단계 파티션과 codex-browser-app의 Cache·Code Cache, T3 Code, Antigravity, Filo, Claude 및 sentry, Qoder, Prisma, OpenCode 캐시, 7일 지난 Cursor Agent·worker 로그, Wondershare 설치 잔여물을 처리한다. | **Agent** · 유휴 앱의 캐시·로그와 구형 설치 파일만 검토한다. Local Storage, IndexedDB, 쿠키, 세션, 설정, OpenCode 복원 기록은 **보호**한다. |
| D5636–6422, 6435–6811 | Codex의 Sparkle 설치 준비 폴더는 설치 빌드와 시각 등을 대조한다. 데몬 releases는 current·업데이트 표식·락·열린 파일을 확인한다. 오래된 Crashpad pending, 미완성 runtime, 30일 넘은 bundled-marketplaces 및 marketplaces/.staging도 별도로 검사한다. CLI 루트는 유지한다. | **Agent** · 진단 잔여물로 한정한다. 업데이트 준비본·데몬·런타임 정리는 **미지원**, 사용자 작업과 기록은 **보호**한다. |
| D6812–6891, 6951–7294 | Gemini·Antigravity, Chrome DevTools MCP와 Playwright MCP의 브라우저 캐시를 앱별로 한정한다. 일부는 CRX·셰이더·Service Worker 처리도 있다. agent-browser의 관리 Chrome은 현재·지정 빌드와 최근 항목을 구분한다. | **Agent** · 브라우저 파일 캐시만 검토한다. 로그인, 오프라인 상태, 고정한 실행 버전은 **보호**, 브라우저 제거는 **미지원**이다. |
| D7514–7528, W11–459 | downloads를 직접 처리한 뒤 마지막 성공이 7일 이내면 별도 brew cleanup을 건너뛴다. 실행할 때는 --prune=30과 자동 업데이트·자동 의존성 제거 억제를 사용하고 활성 실행 링크를 기록·복구한다. autoremove는 미리보기로만 안내한다. | **즉시**는 완성된 bottle 파일 일부다. 설치본·링크 변경은 **미지원**, 미사용 의존성은 **보고**한다. 30일 조건은 앞의 downloads 일괄 호출에 적용되지 않는다. |
| W461–695 | Homebrew prefix의 var/log와 한 단계 아래에서 소유자·단일 링크·7일 초과·파일명 조건을 만족한 로그 및 회전·압축 로그를 살핀다. 열린 파일 조회가 불완전하면 남긴다. | **Agent** · 장애 진단에 필요한지 확인한다. DB·런타임·잠금 파일은 **보호**한다. |

## 7. 앱과 유틸리티

A2497–2521에서 호출하는 21개 그룹을 다음과 같이 묶었다. 아래의 캐시는 앱별로 지정한 위치에 한한다. 특정 앱의 실행 검사를 다른 모든 앱이 공유한다고 가정하지 않는다.

| 근거 | Mole 동작과 예외 | 따리 판단과 이유 |
| --- | --- | --- |
| A696–1211 | Discord, Legcord, Vesktop, Slack, Zoom, WeChat, Telegram, Teams 신·구형, WhatsApp, Skype, Tencent Meeting, WeCom, QQ, Feishu·Lark를 다룬다. WeChat 미니 프로그램, WeCom 프로필, Feishu 및 Notion의 웹 캐시·파티션·Service Worker, 로그·임시 경로도 구분한다. | **Agent** · 유휴 앱의 파일 캐시·로그만 검토한다. 채팅, 미니 프로그램, 웹 저장소와 오프라인 자료는 **보호**한다. |
| A1212–1239 | DingTalk의 iDingTalk, AliLang 구성요소, 로그·holmes 기록과 ChatGPT, Claude Desktop 및 로그, LM Studio 앱 캐시를 다룬다. | **Agent** · 캐시·로그만 검토한다. 보안 구성요소, 구형 LM Studio 홈의 모델·대화·설정은 **보호**한다. |
| A1240–1317 | Sketch, Adobe 캐시와 공유 Media Cache Files, Figma 앱·에이전트·프로필을 처리한다. Adobe 미디어 앱 실행 여부를 확인한다. | **Agent** · 재생성 비용을 제시한다. 작업 원본과 색인 DB는 **보호**한다. |
| A1318–1389 | ScreenFlow, Final Cut Pro, DaVinci Resolve와 CacheClip, Premiere, JianyingPro의 인식·썸네일·파형·알고리즘·ILASDKDB·음성·임시 폴더를 다룬다. | **Agent** · 원본이 남은 파생 파일만 검토한다. 편집 프로젝트, 유일한 렌더링·리먹싱 사본은 **보호**한다. |
| A1390–2034 | Blender, Cinema 4D, Autodesk, SketchUp 캐시 외에 Fusion webdeploy의 현재 별칭과 버전을 확인해 이전 번들을 제거한다. | 캐시는 **Agent**, 설치 번들 삭제는 **미지원**이다. |
| A2042–2090 | MiaoYan, Klee, Ora, Filo, Flomo, Quark 동영상, NetNewsWire, MindNode, Kaku, Spacedrive 썸네일, Folo 캐시와 Futu 업데이트 다운로드를 처리한다. | **Agent** · 앱 종료와 다운로드 완료를 확인한다. 개인 원본과 진행 중인 업데이트는 **보호**한다. |
| A2092–2142 | Apple Music·Podcasts·TV, Plex, NetEase, QQ Music, Kugou, Kuwo, IINA, VLC, MPV, iQIYI, Tencent Video, Bilibili, Douyu, Huya, SenPlayer, Stremio 앱·서버 캐시를 다룬다. 스트리밍 조각, 표지, 로그, 임시 항목과 구형 설치본도 있다. | **Agent** · 다시 생성할 수 있는 표지·캐시를 검토한다. 저장한 오프라인 미디어와 문서는 **보호**한다. |
| A2143–2217 | Aria2, Transmission, qBittorrent, Downie, Folx, Pacifist 캐시와 NeatDM 숫자 폴더의 seg.x0가 30일 이상 된 조각 디렉터리를 처리한다. | 캐시는 **Agent**, 중단·재개 가능한 조각과 내려받은 파일은 **보호**한다. |
| A2218–2258 | Steam 웹·앱·depot·셰이더·로그, Epic, Battle.net, EA Origin, GOG, Riot, Minecraft, Lunar Client, PCSX2, RPCS3의 캐시와 일부 로그·충돌 기록을 다룬다. | **Agent** · 재컴파일과 다운로드 비용을 본다. 세이브·월드·모드·설치 자산은 **보호**한다. |
| A2259–2280 | Youdao, Eudict, Bob, CleanShot, Camo, Xnip, Spark, Airmail, Todoist, Any.do 앱 캐시를 처리한다. | **Agent** · 캐시만 해당한다. 스크린샷 원본·메일·할 일과 동기화 상태는 **보호**한다. |
| A2281–2312 | Zsh 완성 캐시, less 기록, Vim 임시 파일, Cacher·Kite 로그, Warp 캐시·로그·Sentry, Ghostty, Input Source Pro, WakaTime, WeType 이미지·사전 업데이트, mihomo-party·Stash를 다룬다. | **Agent** · 유휴 캐시·로그만 검토한다. 히스토리, 복구 파일, 개인 사전과 프록시 설정은 **보호**한다. |
| A2322–2447 | Notion, Obsidian 앱·Electron·Service Worker, Logseq, Bear, Evernote, Yinxiang, Alfred, The Unarchiver, TeamViewer, AnyDesk, ToDesk, Sunlogin 캐시를 처리한다. | **Agent** · 유휴 앱의 파일 캐시에 한한다. 노트·vault, 플러그인 상태, 오프라인 자료와 원격 연결 정보는 **보호**한다. |
| A2453–2494 | LarkShell·LarkInternational 업데이트의 zip·dmg·pkg와 EgoUpdater·TabbitUpdater의 CRX 캐시 경로에서 3일 지난 일반 파일을 선별한다. | **Agent** · 업데이트 완료와 다시 받을 수 있는지 확인한다. |

## 8–15. 가상화, 잔여물, 복구 자료와 보고

| 구역과 근거 | Mole 동작과 조건 | 따리 판단과 이유 |
| --- | --- | --- |
| 8 Virtualization · U2746–2895 | VMware Fusion, Parallels, VirtualBox, UTM 앱·샌드박스·임시 경로, Lima 다운로드와 Vagrant 임시 항목을 다룬다. Tart는 cache 범위와 30일 조건으로 prune을 요청한다. | **Agent** · 유휴 파일 캐시만 검토한다. 가상 디스크·스냅숏은 **보호**, 도구 전체 명령은 **미지원**이다. |
| 9 Application Support · U2896–3274 | 보호 앱과 실행 상태 등을 확인하고 Code Cache, GPU·Dawn·셰이더 계열, Crashpad/completed를 다룬다. 재생성 단서가 있는 앱만 Cache·CachedData를 추가한다. 항목이 많으면 후보 디렉터리 전체를 처리할 수 있다. contentdelivery 그룹의 로그는 별도 허용한다. | **Agent** · 검증된 캐시·진단 자료만 검토한다. 폴더 전체, 라이선스·계정·DB·세션은 **보호**한다. |
| 10 App leftovers · O5–8, 119–1332 | 설치·실행 앱, 로그인 항목과 Spotlight 등을 조사한다. 완전한 앱 목록 캐시는 5분간 재사용한다. 설치 근거가 없는 번들의 Caches·Logs·Saved Application State는 30일, Claude vm_bundles는 7일 동안 안쪽에도 최근 변경이 없는지 확인한다. | 캐시·로그는 **Agent**다. VM·저장 상태는 미설치 추정만으로 재생성 가능성을 알 수 없어 **보호**한다. |
| 10 · O1333–2587 | 시스템 정리와 sudo 세션이 필요하다. /Library의 LaunchDaemons, LaunchAgents, PrivilegedHelperTools에서 등록 정보·바이너리·소유 앱·보호 공급사·남은 참조·서명 등을 확인해 고아 파일을 제거한다. 실행 중인 작업을 내리지는 않는다. | **미지원** · 시작 서비스와 권한 도우미에 영향을 준다. |
| 10 · O2588–2800, H76–160, 501–568, B2051–2063 | CleanMyMac 계열 중 앱이 없고 컨테이너 메타데이터 plist만 있으면 그 파일을 직접 삭제한 후 빈 폴더를 제거한다. 사용자 LaunchAgents는 대상 누락·실행 불가 등 최대 3건을 안내한다. LaunchServices 재등록은 수행하지 않는다. | 시스템 관리 컨테이너는 **보호**, 로그인 항목은 **보고**한다. |
| 11 Apple Silicon updates · U4570–4579 | arm64에서 시스템 Rosetta 업데이트 번들, 사용자 Rosetta 업데이트와 코드상 com.apple.amp.mediasevicesd를 일반 safe_clean으로 시도한다. | **미지원** · 시스템 아키텍처·업데이트에 의존한다. 이 호출만으로 관리자 권한이나 삭제 성공을 추론하지 않는다. |
| 12 Device backups & firmware · U3275–3410 | iTunes·Finder 위치의 직계 파일과 Apple Configurator의 그룹 경로에서 ipsw 완성 파일만 찾는다. 물리 경로, 사용 여부를 재확인한다. | **Agent** · 복구용 펌웨어 보존 필요를 묻는다. 부분 다운로드, 기기 백업은 **보호**한다. |
| 13 Time Machine · S969–1497 | 설정·대상·유휴 여부를 확인한다. 네트워크·불명 파일시스템은 건너뛴다. Backups.backupdb와 이미 마운트된 backupbundle·sparsebundle 경로에서 48시간 이상 된 inProgress·inprogress 디렉터리를 찾아 다시 확인한 뒤 tmutil delete를 호출할 수 있다. 1번의 시스템 분기 밖에 있다. | **보호** · 실패한 것으로 보이는 백업도 복구 자료다. 소유 도구를 통한 삭제 역시 **미지원**이다. |
| 14 Large files · U3418–3534, 3824–4569 | 큰 경로를 미리 측정하고 아래 목록을 안내한다. 일반 기준은 1 GiB다. macOS 설치 프로그램은 크기가 양수이면 표시할 수 있다. Docker와 스냅숏은 별도 조회다. 일부 경로는 하한만 얻거나 측정 실패로 생략된다. | **보고** · 점유량과 정리 가능량은 다르다. 앞 구역과 겹친 항목을 두 번 합산하지 않는다. |
| 15 Project artifacts · H161–500, P17–53, 149–152, 334–348 | 프로젝트 상위 경로를 얕게 조사해 개수와 표본 크기를 추정하고 mo purge를 안내한다. 일부만 조사했다면 별도 표시한다. | **보고** · 이 단계는 purge를 실행하지 않는다. 이미 지원하는 프로젝트 후보는 별도 **Agent** 승인으로 다룬다. |

### 14번에서 따로 확인해야 할 목록

- **개인 자료와 복구본** · Mail, Mail Downloads, Conductor workspaces와 archived-contexts, macOS 설치 프로그램·사용자 Updates, iOS MobileSync 백업, Xcode Archives와 시뮬레이터 장치 데이터는 **보호**한다. 시스템 구역에서 검사하지 않았다면 네트워크 마운트 여부를 확인한 뒤 로컬 스냅숏을 안내한다. DerivedData 전체가 앞서 처리되지 않은 경우 별도 행을 낸다(U4308–4433).
- **가상화와 모델** · 로컬 Docker의 system df로 점유와 회수 가능량을 읽거나 응답이 없으면 Desktop 데이터 폴더를 본다. LM Studio, OrbStack, Lima, Colima, E5RT, Hugging Face는 **보고**만 한다. 컴파일 모델은 완전한 측정만 채택한다(U4375–4509).
- **개발 환경** · Maven·Ivy 저장소, NuGet packages, Deno, pnpm store, Conda·Anaconda, Gradle 전체, Android 에뮬레이터·SDK 이미지, mise 도구별 설치본, FVM Flutter SDK, JetBrains 구형 버전 데이터·설치 IDE에서 확인되지 않은 캐시·구형 플러그인은 **보고**만 한다. 설치 경로를 바꾸는 환경변수가 일부 반영된다(U3418–3534, 3867–3881, 4434–4551).
- **AI 에이전트 워크트리** · 고정 Codex·T3 Code 저장 위치, 프로젝트 안의 Claude 워크트리, 에이전트가 기록한 저장소의 Claude·Codex 위치를 중복 없이 조사해 컨테이너당 1 GiB 이상이면 표시한다. 범위를 찾기 위해 Mole은 Claude 프로젝트 목록, Codex 설정과 가장 높은 번호의 상태 DB에서 스레드별 작업 디렉터리를 읽을 수 있다. 이 조사에서는 그 개인 자료를 열지 않았다(U3535–3811, 4044–4109, 4552–4553).

### 워크트리와 프로젝트 캐시가 만나는 곳

1. **워크트리 자체는 보호한다.** 14번은 용량 안내다. `git worktree remove`, `prune`, 브랜치 삭제는 호출하지 않는다. 오래됐거나 등록에서 사라진 경로에도 미커밋 변경과 작업 맥락이 남을 수 있다.
2. **워크트리 안의 캐시는 별도다.** C297–422와 P55–80에서 읽을 수 있는 비어 있지 않은 명시적 purge_paths가 기본 탐색 범위를 대체한다. 설정을 읽을 수 없으면 임의로 기본 범위로 돌아가지 않는다. 기본 범위에는 개발 폴더 외에 `~/.codex/worktrees`, `~/.claude/worktrees`, `~/.t3/worktrees`가 포함된다. C484–591, 749–1158의 실제 프로젝트 캐시 삭제는 이 안에서도 가능하다. 추적 파일과 중첩 저장소 검사만으로 미추적 작업물의 가치를 판정할 수 없다.
3. **안내 범위가 더 넓다.** P17–53, 149–152, 334–348의 빠른 안내에는 node_modules, target, build, dist, venv, .venv, .pytest_cache, .mypy_cache, .tox, .nox, .ruff_cache, .gradle, .terragrunt-cache, __pycache__, .next, .nuxt, .output, obj, .turbo, .parcel-cache, .dart_tool, .zig-cache, zig-out, .angular, .svelte-kit, .astro, coverage, DerivedData, Pods, .cxx, .expo, .build가 들어간다. bin과 vendor는 빠진다. 따리에서는 사용자가 지정한 범위와 개별 프로젝트 근거를 적용하며, 워크트리나 에이전트 기록을 읽을 권한을 이 목록에서 얻지 않는다.

## 외장 볼륨 전용 분기

[B1971–1981](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1971-L1981), U1976–2319, O10–118의 `--external`은 기본 15개 구역을 건너뛴다. /Volumes 직계의 실제 외부 볼륨인지 검사하고 내부 디스크, 링크, SMB·NFS·AFP·CIFS·WebDAV와 식별 실패를 거절한다. 선택한 마운트가 바뀌었는지 삭제 직전에도 확인한다.

- 최상위 .TemporaryItems는 별도 삭제 대상이다. 기본 보호를 각각 해제한 경우 .DS_Store와 AppleDouble `._*` 파일도 대상으로 삼는다. 같은 파일시스템 안에서 조사하며 .Trashes, Spotlight, fseventsd, 문서 버전, 설치 준비 영역 등을 건너뛴다.
- **따리에서는 미지원**이다. 외장 볼륨의 소유 관계와 메타데이터 보존을 개별 검토해야 한다. 이 분기를 사용하지 않아도 기본 13번이 백업 볼륨을 살필 수 있다는 차이에 주의한다.
