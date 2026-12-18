# 다운로드 캐시 구현 범위

[재검토표](MOLE_CLEAN_REVIEW.md)의 20개 중 아래 9개 규칙에서 일부 형식만 지원한다. 후보와 대조 파일 모두 7일 이상 지난 사용자 소유 단일 링크 파일이어야 한다. 기존 보호 경로·작업 폴더·열린 파일 검사를 적용하고, 실행할 때 같은 근거를 다시 읽는다. 검사 시간·항목 한도는 기존 네 규칙과 공유한다. 설치 명령이나 네트워크 조회를 실행하지 않는다.

| 번호 | 결과 | 확인 조건 또는 제외 이유 |
|---|---|---|
| F01 | 보존 | 배경 BMP는 보호 경로인 `~/Library/Containers`에 있다. 현재 사용 해시도 확인할 수 없어 최신·동률을 포함해 전부 보존한다. |
| F02 | 지원 | 홈의 `.zcompdump` 한 파일만 검사한다. zsh 5 덤프 헤더·배열 5개·위젯·자동 로드·끝맺음을 검사하고 사용자 코드와 접미사 파일을 제외한다. |
| F03 | 지원 | macOS rustup의 rustc·cargo만 허용한다. 파일명과 SHA-256, [설치 매니페스트](https://github.com/rust-lang/rustup/blob/master/src/dist/prefix.rs)와 구성요소 목록, 공식 배포 URL, 실행 파일 및 XZ·gzip 압축을 대조한다. |
| F04 | 보존 | npm의 짧은 키만으로 설치된 네이티브 모듈과 다운로드의 동일성을 입증할 수 없다. |
| F05 | 지원 | [python-build](https://github.com/pyenv/pyenv/blob/master/plugins/python-build/share/python-build/3.12.10) 로컬 정의의 python.org URL·SHA-256과 같은 버전의 설치 실행 파일을 대조한다. CPython tgz·tar.xz만 허용한다. |
| F06 | 지원 | [ruby-build](https://github.com/rbenv/ruby-build/blob/master/share/ruby-build/3.3.6) 로컬 정의의 cache.ruby-lang.org URL·SHA-256과 같은 버전의 설치 실행 파일을 대조한다. tar.gz만 허용한다. |
| F07 | 보존 | 설치된 gem에서 빌드 출처와 공식 배포 체크섬을 독립적으로 확인하지 못한다. |
| F08 | 보존 | pnpm 메타데이터만으로 인증 응답과 오프라인 전용 사용을 구분하지 못한다. |
| F09 | 지원 | [Composer](https://github.com/composer/composer/blob/main/src/Composer/Downloader/FileDownloader.php)의 두 표준 캐시에서 Packagist 기록의 GitHub URL 키·배포 체크섬과 ZIP 내부 패키지명을 대조한다. 빈 체크섬은 제외한다. |
| F10 | 지원 | [NuGet](https://github.com/NuGet/NuGet.Client/blob/dev/src/NuGet.Core/NuGet.Protocol/Utility/FindPackagesByIdNupkgDownloader.cs) 공개 인덱스 형식의 HTTP 캐시에서 정식 3자리 버전만 검사한다. 전역 설치 기록·nupkg·SHA-512·내부 nuspec 이름을 대조한다. |
| F11 | 지원 | 홈의 miniconda3·anaconda3·miniforge3 아래 tar.bz2만 허용한다. 압축본, 추출한 패키지 정보와 파일 목록의 모든 SHA-256을 대조한다. 실제 다중 링크, 공유 설치 및 micromamba는 제외한다. |
| F12 | 지원 | [Arduino 보드 인덱스](https://arduino.github.io/arduino-cli/dev/package_index_json-specification/)와 설치 기록·플랫폼 버전·공식 URL·크기·SHA-256이 일치하는 tar 압축본만 허용한다. 사용자 라이브러리 ZIP은 보존한다. |
| F13 | 보존 | Expo 응답의 출처와 스키마 버전을 확인할 로컬 근거가 부족하다. |
| F14 | 지원 | opam SHA-256 경로의 tar.gz 내용과 SHA-512 경로의 독립 사본을 확인하고 SHA-512 사본을 남긴다. |
| F15 | 보존 | Ruff 바이너리 분석 캐시의 버전과 형식을 판별하지 못한다. |
| F16 | 보존 | mypy의 캐시가 가리키는 프로젝트 소스까지 읽지 않으므로 원본과 분석 쌍의 일치를 확인하지 못한다. |
| F17 | 보존 | PDM의 공용 배포처와 해시를 재계산할 대상이 확인되지 않는다. |
| F18 | 보존 | Poetry 인덱스 응답에서 사설 배포처와 인증 응답을 확실히 분리하지 못한다. |
| F19 | 보존 | `.kube`는 보호 경로이며 클러스터 재접속 여부도 확인하지 않는다. |
| F20 | 보존 | RubyGems의 직렬화된 사본에서 공개 출처와 재다운로드 가능 여부를 안전하게 판별하지 못한다. |

[임시 홈 API 검사](../../tests/unit/test_download_caches.py)에는 합성 패키지와 설치 기록을 사용했다. macOS 기본 zsh 5.9의 실제 `compinit` 생성물도 별도 임시 홈에서 형식을 확인했다. 설치 파일은 실행 권한과 Mach-O 헤더를 검사하며 직접 실행하지 않는다. 로컬 설치 기록의 서명이나 실제 재다운로드 가능성은 검증하지 않았다. Git 체크아웃 안의 빌드 정의, 최근 갱신한 인덱스 등 대조 근거를 안전하게 읽지 못하면 후보에서 빠진다.
