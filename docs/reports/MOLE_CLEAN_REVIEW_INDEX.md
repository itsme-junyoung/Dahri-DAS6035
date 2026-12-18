# Mole 호출별 재검토 색인

[결론과 파일별 허용 조건](MOLE_CLEAN_REVIEW.md) · [기존 함수 색인](MOLE_CLEAN_INDEX.md) · [정리 순서 및 예외](MOLE_CLEAN.md)

이전 색인의 566개 위치에 앱 및 프로세스 검사 도우미를 부르는 116곳을 추가했다. Mole 1.77.0 설치본 11개 파일의 SHA-256을 기존 색인과 대조했다. **행 수는 삭제 대상 수가 아니다.** 한 행이 여러 경로를 다룰 수 있고 같은 경로가 준비·실행·공통 함수에 반복된다. 함수 존재 검사와 미리보기 전용 분기도 있다. 행 번호를 누르면 해당 태그의 소스가 열린다.

는 U·D·A 파일에서 아래 16개 도우미가 명령 첫 단어인 호출을 추가로 확인한 표시다. 동적 인수는 호출부와 상위 함수로 추적한다. 다른 명령이나 직접 처리 분기는 본문과 기존 정리 순서표를 함께 본다.

<details><summary>추가로 대조한 도우미 이름</summary>

- `_dev_safe_clean_process_guarded`
- `_user_safe_clean_process_guarded`
- `_dev_safe_clean_owner_absent_cache`
- `_xcode_safe_clean_guarded`
- `clean_guarded_dev_cache_root`
- `clean_chromium_default_caches`
- `clean_service_worker_cache`
- `mole_safe_clean_app_cache`
- `_dev_clean_service_worker_process_guarded`
- `_codex_desktop_safe_clean_guarded`
- `_claude_desktop_safe_clean_guarded`
- `_codex_staging_safe_clean_guarded`
- `_codex_marketplace_staging_safe_clean_guarded`
- `_codex_runtime_safe_clean_guarded`
- `_app_cache_safe_clean_guarded`
- `_clean_messaging_container_roots`

</details>

| 판정 | 적용 기준 |
|---|---|
| F01–F20 | 해당 번호의 좁은 파일 규칙만 확장 후보로 본다. 호출의 다른 경로는 제외한다. |
| 보호 | 사용자 데이터·재개·복원·인증 상태 또는 따리의 기존 보호 영역이다. |
| 제외 | 관리자 권한, 앱 설치 상태, 외장 볼륨, 도구 전체 변경은 실행하지 않는다. |
| 보고 | 점유·상태 안내만 한다. 삭제 가능량에서 제외한다. |
| 진단 | 장애·실행 기록이다. 보존 기간을 사용자가 정한 경우만 별도 검토한다. |
| 혼합 | 여러 용도가 섞여 있다. 이름만으로 삭제하지 않고 특정 하위 규칙만 허용한다. |
| 검토 | 사용처·비용·원본·작업 상태를 조사하고 필요하면 개별 선택을 받는다. |
| 공통 | 호출부 또는 검사 지점이다. 독립적인 삭제 대상이 아니다. |
| 단계 | 여러 작업을 부르는 진입점이다. 본문의 하위 분류를 따른다. |
| 현재 | 현재 네 가지 중 하나에 일부만 일치한다. 나머지는 허용하지 않는다. |
| 현행+분리 | 기존 네 종류에 속하는 부분만 허용한다. 다른 하위 유형은 재검토표에 따른다. |
| 브라우저 | 등록한 앱별로 검증할 HTTP·코드·그래픽 캐시 후보. 같은 행의 다른 데이터는 허용하지 않는다. |
| 도구 | 전용 정리 기능과 미리보기 범위가 일치할 때만 검토한다. 직접 삭제하지 않는다. |
| 이미지 | 전용 썸네일·표지 사본과 원본을 구분할 수 있을 때만 재검토한다. |
| 분석 | 재생성되는 분석·빌드 캐시다. 인덱스와 실행 상태 검증이 선행된다. |

## B · bin/clean.sh

| 원본 행 | 상위 함수 | 대상 또는 호출 | 판정 |
|---|---|---|---|
| [B1368](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1368) | `_safe_clean_impl` | `safe_remove` | 공통 |
| [B1502](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1502) | `_safe_clean_impl` | `safe_remove` | 공통 |
| [B1975](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1975) | `perform_cleanup` | `clean_external_volume_target` | 제외 |
| [B1984](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1984) | `perform_cleanup` | `clean_deep_system` | 제외 |
| [B1985](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1985) | `perform_cleanup` | `clean_local_snapshots` | 보고 |
| [B1999](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1999) | `perform_cleanup` | `clean_user_essentials` | 단계 |
| [B2000](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2000) | `perform_cleanup` | `clean_finder_metadata` | 보호 |
| [B2005](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2005) | `perform_cleanup` | `clean_app_caches` | 단계 |
| [B2010](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2010) | `perform_cleanup` | `clean_browsers` | 단계 |
| [B2018](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2018) | `perform_cleanup` | `run_cloud_and_office_cleanup` | 단계 |
| [B2033](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2033) | `perform_cleanup` | `clean_developer_tools` | 단계 |
| [B2038](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2038) | `perform_cleanup` | `clean_user_gui_applications` | 단계 |
| [B2043](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2043) | `perform_cleanup` | `clean_virtualization_tools` | 단계 |
| [B2048](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2048) | `perform_cleanup` | `clean_application_support_logs` | 단계 |
| [B2053](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2053) | `perform_cleanup` | `clean_orphaned_app_data` | 단계 |
| [B2054](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2054) | `perform_cleanup` | `clean_orphaned_system_services` | 제외 |
| [B2061](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2061) | `perform_cleanup` | `clean_orphaned_container_stubs` | 보호 |
| [B2062](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2062) | `perform_cleanup` | `show_user_launch_agent_hint_notice` | 보고 |
| [B2066](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2066) | `perform_cleanup` | `clean_apple_silicon_caches` | 제외 |
| [B2072](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2072) | `perform_cleanup` | `clean_cached_device_firmware` | 검토 |
| [B2077](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2077) | `perform_cleanup` | `clean_time_machine_failed_backups` | 보호 |
| [B2082](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2082) | `perform_cleanup` | `check_large_file_candidates` | 보고 |
| [B2087](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2087) | `perform_cleanup` | `show_project_artifact_hint_notice` | 보고 |

## U · lib/clean/user.sh

| 원본 행 | 상위 함수 | 대상 또는 호출 | 판정 |
|---|---|---|---|
| [U28](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L28) | `_user_safe_clean_process_guarded` | `safe_clean_guarded` | 공통 |
| [U33](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L33) | `_user_safe_clean_process_guarded` | `safe_clean` | 공통 |
| [U38](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L38) | `_user_safe_clean_process_guarded` | `safe_clean_guarded` | 공통 |
| [U143](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L143) | `clean_trash` | `safe_remove` | 보호 |
| [U395](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L395) | `_clean_user_log_directory` | `safe_clean_guarded` | 진단 |
| [U475](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L475) | `clean_user_essentials` | `User app cache` | 혼합 |
| [U517](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L517) | `_clean_recent_items` | `Recent items list` | 보호 |
| [U520](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L520) | `_clean_recent_items` | `Recent items preferences` | 보호 |
| [U578](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L578) | `_clean_incomplete_downloads` | `safe_clean_guarded` | 보호 |
| [U725](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L725) | `_clean_mail_downloads` | `safe_remove` | 보호 |
| [U726](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L726) | `_clean_mail_downloads` | `safe_remove` | 보호 |
| [U900](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L900) | `_clean_chromium_old_versions` | `safe_sudo_remove` | 제외 |
| [U902](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L902) | `_clean_chromium_old_versions` | `safe_remove` | 제외 |
| [U1003](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1003)+ | `_clean_chrome_profile_caches_guarded` | `Chrome app cache` | 보호 |
| [U1005](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1005)+ | `_clean_chrome_profile_caches_guarded` | `Chrome code cache` | 브라우저 |
| [U1007](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1007)+ | `_clean_chrome_profile_caches_guarded` | `Chrome GPU cache` | 브라우저 |
| [U1009](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1009)+ | `_clean_chrome_profile_caches_guarded` | `Chrome Dawn cache` | 브라우저 |
| [U1011](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1011)+ | `_clean_chrome_profile_caches_guarded` | `Chrome GR shader cache` | 브라우저 |
| [U1013](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1013)+ | `_clean_chrome_profile_caches_guarded` | `Chrome Graphite Dawn cache` | 브라우저 |
| [U1015](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1015)+ | `_clean_chrome_profile_caches_guarded` | `Chrome component CRX cache` | 검토 |
| [U1017](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1017)+ | `_clean_chrome_profile_caches_guarded` | `Chrome shader cache` | 브라우저 |
| [U1019](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1019)+ | `_clean_chrome_profile_caches_guarded` | `Chrome GR shader cache` | 브라우저 |
| [U1021](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1021)+ | `_clean_chrome_profile_caches_guarded` | `Chrome Dawn cache` | 브라우저 |
| [U1023](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1023)+ | `_clean_chrome_profile_caches_guarded` | `Chrome crash reports` | 진단 |
| [U1025](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1025)+ | `_clean_chrome_profile_caches_guarded` | `Chrome on-device model cache` | 보고 |
| [U1027](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1027)+ | `_clean_chrome_profile_caches_guarded` | `Chrome on-device classifier cache` | 보고 |
| [U1029](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1029)+ | `_clean_chrome_profile_caches_guarded` | `Chrome optimization guide models` | 보고 |
| [U1034](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1034)+ | `_clean_firefox_caches_guarded` | `Firefox cache` | 브라우저 |
| [U1036](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1036)+ | `_clean_firefox_caches_guarded` | `Firefox profile cache` | 브라우저 |
| [U1041](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1041)+ | `_clean_dropbox_caches_guarded` | `Dropbox cache` | 혼합 |
| [U1043](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1043)+ | `_clean_dropbox_caches_guarded` | `Dropbox cache` | 혼합 |
| [U1183](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1183) | `clean_edge_updater_old_versions` | `safe_remove` | 제외 |
| [U1249](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1249) | `clean_support_app_data` | `Crash reporter data` | 진단 |
| [U1262](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1262) | `clean_support_app_data` | `Messages sticker cache` | 보호 |
| [U1263](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1263) | `clean_support_app_data` | `Messages preview attachment cache` | 보호 |
| [U1264](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1264) | `clean_support_app_data` | `Messages preview sticker cache` | 보호 |
| [U1435](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1435) | `_clean_wallpaper_renders` | `Wallpaper agent cache` | F01 |
| [U1447](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1447) | `clean_app_caches` | `Saved application states` | 보호 |
| [U1448](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1448) | `clean_app_caches` | `Photo analysis cache` | 혼합 |
| [U1449](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1449) | `clean_app_caches` | `Apple ID cache` | 보호 |
| [U1450](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1450) | `clean_app_caches` | `WebKit network cache` | 혼합 |
| [U1452](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1452) | `clean_app_caches` | `QuickLook thumbnails` | 현재 |
| [U1453](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1453) | `clean_app_caches` | `QuickLook cache` | 현재 |
| [U1454](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1454) | `clean_app_caches` | `Icon services cache` | 혼합 |
| [U1458](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1458) | `clean_app_caches` | `Identity caches` | 보호 |
| [U1459](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1459) | `clean_app_caches` | `Siri suggestions cache` | 보호 |
| [U1464](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1464) | `clean_app_caches` | `Address Book photo cache` | 보호 |
| [U1476](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1476) | `clean_app_caches` | `Media analysis cache` | 혼합 |
| [U1477](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1477) | `clean_app_caches` | `Media analysis temp files` | 혼합 |
| [U1478](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1478) | `clean_app_caches` | `App Store cache` | 혼합 |
| [U1479](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1479) | `clean_app_caches` | `Apple Configurator temp files` | 보호 |
| [U1480](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1480) | `clean_app_caches` | `Wallpaper aerials temp files` | 보호 |
| [U1481](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1481) | `clean_app_caches` | `Geod temp files` | 혼합 |
| [U1482](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1482) | `clean_app_caches` | `Stocks cache` | 혼합 |
| [U1488](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1488) | `clean_app_caches` | `macOS Help system cache` | 혼합 |
| [U1489](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1489) | `clean_app_caches` | `Maps geo tile cache` | 보호 |
| [U1490](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1490) | `clean_app_caches` | `Memoji picker cache` | 혼합 |
| [U1491](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1491) | `clean_app_caches` | `Music album art cache` | 이미지 |
| [U1492](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1492) | `clean_app_caches` | `CoreDevice service cache` | 혼합 |
| [U1493](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1493) | `clean_app_caches` | `Apple Intelligence extension cache` | 보호 |
| [U1494](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1494) | `clean_app_caches` | `Apple Media Services temp files` | 혼합 |
| [U1495](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1495) | `clean_app_caches` | `Apple Media Services cache` | 혼합 |
| [U1496](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1496) | `clean_app_caches` | `Duet Expert cache` | 보호 |
| [U1497](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1497) | `clean_app_caches` | `Parsecd cache` | 보호 |
| [U1498](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1498) | `clean_app_caches` | `Apple Python cache` | 혼합 |
| [U1540](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1540) | `clean_app_caches` | `_mole_clean_section_budget_spent` | 공통 |
| [U1611](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1611) | `clean_handoff_pasteboard_cache` | `Handoff shared-pasteboard` | 보호 |
| [U1729](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1729) | `process_container_cache` | `safe_remove` | 혼합 |
| [U1929](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1929) | `clean_group_container_caches` | `safe_remove` | 혼합 |
| [U1947](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1947) | `clean_group_container_caches` | `_mole_clean_section_budget_spent` | 공통 |
| [U2237](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2237) | `clean_external_volume_target` | `safe_remove` | 제외 |
| [U2291](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2291) | `clean_external_volume_target` | `safe_remove` | 제외 |
| [U2358](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2358)+ | `_clean_ardia_browser_caches` | `Ardia cache` | 혼합 |
| [U2367](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2367) | `clean_browsers` | `Safari cache` | 보호 |
| [U2374](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2374)+ | `clean_browsers` | `Chrome cache` | 브라우저 |
| [U2417](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2417)+ | `clean_browsers` | `Chrome Service Worker CacheStorage` | 보호 |
| [U2419](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2419) | `clean_browsers` | `GoogleUpdater CRX cache` | 검토 |
| [U2420](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2420) | `clean_browsers` | `GoogleUpdater old files` | 검토 |
| [U2424](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2424)+ | `clean_browsers` | `Chromium cache` | 보호 |
| [U2430](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2430) | `clean_browsers` | `Edge cache` | 브라우저 |
| [U2434](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2434) | `clean_browsers` | `Arc cache` | 브라우저 |
| [U2437](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2437) | `clean_browsers` | `Arc code cache` | 브라우저 |
| [U2438](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2438) | `clean_browsers` | `Arc GPU cache` | 브라우저 |
| [U2439](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2439) | `clean_browsers` | `Arc Dawn cache` | 브라우저 |
| [U2440](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2440) | `clean_browsers` | `Arc GR shader cache` | 브라우저 |
| [U2441](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2441) | `clean_browsers` | `Arc Graphite Dawn cache` | 브라우저 |
| [U2442](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2442) | `clean_browsers` | `Arc shader cache` | 브라우저 |
| [U2443](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2443) | `clean_browsers` | `Arc GR shader cache` | 브라우저 |
| [U2444](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2444) | `clean_browsers` | `Arc Dawn cache` | 브라우저 |
| [U2445](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2445) | `clean_browsers` | `Arc crash reports` | 진단 |
| [U2446](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2446) | `clean_browsers` | `Arc code cache` | 브라우저 |
| [U2447](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2447) | `clean_browsers` | `Arc GPU cache` | 브라우저 |
| [U2448](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2448) | `clean_browsers` | `Arc Dawn cache` | 브라우저 |
| [U2449](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2449) | `clean_browsers` | `Arc GR shader cache` | 브라우저 |
| [U2450](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2450) | `clean_browsers` | `Arc Graphite Dawn cache` | 브라우저 |
| [U2451](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2451) | `clean_browsers` | `Arc shader cache` | 브라우저 |
| [U2452](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2452) | `clean_browsers` | `Arc GR shader cache` | 브라우저 |
| [U2453](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2453) | `clean_browsers` | `Arc Dawn cache` | 브라우저 |
| [U2454](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2454) | `clean_browsers` | `Arc component CRX cache` | 검토 |
| [U2455](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2455) | `clean_browsers` | `Arc extensions CRX cache` | 검토 |
| [U2456](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2456) | `clean_browsers` | `Arc crash reports` | 진단 |
| [U2461](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2461)+ | `clean_browsers` | `Arc Service Worker CacheStorage` | 보호 |
| [U2465](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2465)+ | `clean_browsers` | `Arc Service Worker CacheStorage` | 보호 |
| [U2473](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2473) | `clean_browsers` | `Dia cache` | 혼합 |
| [U2485](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2485) | `clean_browsers` | `Dia HTTP cache` | 브라우저 |
| [U2486](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2486) | `clean_browsers` | `Dia code cache` | 브라우저 |
| [U2487](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2487) | `clean_browsers` | `Dia Graphite Dawn cache` | 브라우저 |
| [U2488](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2488) | `clean_browsers` | `Dia GPU cache` | 브라우저 |
| [U2489](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2489) | `clean_browsers` | `Dia component CRX cache` | 검토 |
| [U2490](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2490) | `clean_browsers` | `Dia extensions CRX cache` | 검토 |
| [U2491](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2491) | `clean_browsers` | `Dia Dawn Graphite cache` | 브라우저 |
| [U2492](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2492) | `clean_browsers` | `Dia Dawn WebGPU cache` | 브라우저 |
| [U2493](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2493) | `clean_browsers` | `Dia GPU cache` | 브라우저 |
| [U2502](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2502)+ | `clean_browsers` | `Dia Service Worker CacheStorage` | 보호 |
| [U2508](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2508)+ | `clean_browsers` | `Brave cache` | 브라우저 |
| [U2516](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2516) | `clean_browsers` | `Brave app cache` | 보호 |
| [U2517](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2517) | `clean_browsers` | `Brave code cache` | 브라우저 |
| [U2518](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2518) | `clean_browsers` | `Brave GPU cache` | 브라우저 |
| [U2519](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2519) | `clean_browsers` | `Brave Dawn cache` | 브라우저 |
| [U2520](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2520) | `clean_browsers` | `Brave GR shader cache` | 브라우저 |
| [U2521](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2521) | `clean_browsers` | `Brave Graphite Dawn cache` | 브라우저 |
| [U2522](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2522) | `clean_browsers` | `Brave component CRX cache` | 검토 |
| [U2523](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2523) | `clean_browsers` | `Brave shader cache` | 브라우저 |
| [U2524](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2524) | `clean_browsers` | `Brave GR shader cache` | 브라우저 |
| [U2525](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2525) | `clean_browsers` | `Brave Dawn cache` | 브라우저 |
| [U2526](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2526) | `clean_browsers` | `Brave crash reports` | 진단 |
| [U2531](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2531)+ | `clean_browsers` | `Brave Service Worker CacheStorage` | 보호 |
| [U2536](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2536) | `clean_browsers` | `Helium cache` | 브라우저 |
| [U2537](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2537) | `clean_browsers` | `Helium GPU cache` | 브라우저 |
| [U2538](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2538) | `clean_browsers` | `Helium component cache` | 검토 |
| [U2539](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2539) | `clean_browsers` | `Helium extensions cache` | 검토 |
| [U2540](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2540) | `clean_browsers` | `Helium shader cache` | 브라우저 |
| [U2541](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2541) | `clean_browsers` | `Helium Dawn cache` | 브라우저 |
| [U2542](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2542) | `clean_browsers` | `Helium shader cache` | 브라우저 |
| [U2543](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2543) | `clean_browsers` | `Helium app cache` | 보호 |
| [U2547](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2547) | `clean_browsers` | `Yandex cache` | 브라우저 |
| [U2548](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2548) | `clean_browsers` | `Yandex shader cache` | 브라우저 |
| [U2549](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2549) | `clean_browsers` | `Yandex GR shader cache` | 브라우저 |
| [U2550](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2550) | `clean_browsers` | `Yandex Dawn cache` | 브라우저 |
| [U2551](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2551) | `clean_browsers` | `Yandex GPU cache` | 브라우저 |
| [U2569](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2569) | `clean_browsers` | `Opera cache` | 브라우저 |
| [U2572](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2572) | `clean_browsers` | `Vivaldi cache` | 브라우저 |
| [U2575](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2575) | `clean_browsers` | `Vivaldi code cache` | 브라우저 |
| [U2576](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2576) | `clean_browsers` | `Vivaldi GPU cache` | 브라우저 |
| [U2577](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2577) | `clean_browsers` | `Vivaldi Dawn cache` | 브라우저 |
| [U2578](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2578) | `clean_browsers` | `Vivaldi GR shader cache` | 브라우저 |
| [U2579](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2579) | `clean_browsers` | `Vivaldi Graphite Dawn cache` | 브라우저 |
| [U2580](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2580) | `clean_browsers` | `Vivaldi shader cache` | 브라우저 |
| [U2581](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2581) | `clean_browsers` | `Vivaldi GR shader cache` | 브라우저 |
| [U2582](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2582) | `clean_browsers` | `Vivaldi Dawn cache` | 브라우저 |
| [U2583](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2583) | `clean_browsers` | `Vivaldi crash reports` | 진단 |
| [U2588](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2588)+ | `clean_browsers` | `Vivaldi Service Worker CacheStorage` | 보호 |
| [U2591](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2591) | `clean_browsers` | `Comet cache` | 브라우저 |
| [U2592](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2592) | `clean_browsers` | `Orion cache` | 브라우저 |
| [U2593](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2593) | `clean_browsers` | `Zen cache` | 브라우저 |
| [U2600](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2600) | `clean_browsers` | `QQ Browser cache` | 브라우저 |
| [U2602](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2602) | `clean_browsers` | `QQ Browser code cache` | 브라우저 |
| [U2603](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2603) | `clean_browsers` | `QQ Browser GPU cache` | 브라우저 |
| [U2604](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2604) | `clean_browsers` | `QQ Browser shader cache` | 브라우저 |
| [U2605](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2605) | `clean_browsers` | `QQ Browser GR shader cache` | 브라우저 |
| [U2606](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2606) | `clean_browsers` | `QQ Browser Dawn cache` | 브라우저 |
| [U2607](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2607) | `clean_browsers` | `QQ Browser component cache` | 검토 |
| [U2608](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2608) | `clean_browsers` | `QQ Browser crash reports` | 진단 |
| [U2616](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2616) | `clean_browsers` | `BrowserOS HTTP cache` | 브라우저 |
| [U2617](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2617) | `clean_browsers` | `BrowserOS code cache` | 브라우저 |
| [U2618](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2618) | `clean_browsers` | `BrowserOS GPU cache` | 브라우저 |
| [U2619](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2619) | `clean_browsers` | `BrowserOS Dawn Graphite cache` | 브라우저 |
| [U2620](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2620) | `clean_browsers` | `BrowserOS Dawn WebGPU cache` | 브라우저 |
| [U2621](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2621) | `clean_browsers` | `BrowserOS shader cache` | 브라우저 |
| [U2622](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2622) | `clean_browsers` | `BrowserOS GR shader cache` | 브라우저 |
| [U2623](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2623) | `clean_browsers` | `BrowserOS Dawn cache` | 브라우저 |
| [U2624](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2624) | `clean_browsers` | `BrowserOS GPU persistent cache` | 브라우저 |
| [U2625](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2625) | `clean_browsers` | `BrowserOS component cache` | 검토 |
| [U2626](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2626) | `clean_browsers` | `BrowserOS crash reports` | 진단 |
| [U2673](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2673)+ | `clean_cloud_storage` | `Google Drive cache` | 혼합 |
| [U2683](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2683) | `clean_cloud_storage` | `Baidu Netdisk cache` | 혼합 |
| [U2690](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2690)+ | `clean_cloud_storage` | `Baidu Netdisk code cache` | 브라우저 |
| [U2695](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2695) | `clean_cloud_storage` | `Alibaba Cloud cache` | 혼합 |
| [U2696](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2696) | `clean_cloud_storage` | `Box cache` | 혼합 |
| [U2704](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2704)+ | `clean_cloud_storage` | `OneDrive cache` | 혼합 |
| [U2723](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2723) | `clean_office_applications` | `Microsoft Word cache` | 혼합 |
| [U2727](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2727) | `clean_office_applications` | `Microsoft Word container cache` | 혼합 |
| [U2728](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2728) | `clean_office_applications` | `Microsoft Word temp files` | 보호 |
| [U2729](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2729) | `clean_office_applications` | `Microsoft Word container logs` | 진단 |
| [U2730](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2730) | `clean_office_applications` | `Microsoft Excel cache` | 혼합 |
| [U2734](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2734) | `clean_office_applications` | `Microsoft Excel container cache` | 혼합 |
| [U2735](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2735) | `clean_office_applications` | `Microsoft Excel temp files` | 보호 |
| [U2736](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2736) | `clean_office_applications` | `Microsoft Excel container logs` | 진단 |
| [U2737](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2737) | `clean_office_applications` | `Microsoft PowerPoint cache` | 혼합 |
| [U2738](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2738) | `clean_office_applications` | `Microsoft Outlook cache` | 혼합 |
| [U2739](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2739) | `clean_office_applications` | `Apple iWork cache` | 혼합 |
| [U2740](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2740) | `clean_office_applications` | `WPS Office cache` | 혼합 |
| [U2741](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2741) | `clean_office_applications` | `Thunderbird cache` | 혼합 |
| [U2742](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2742) | `clean_office_applications` | `Apple Mail cache` | 혼합 |
| [U2759](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2759) | `clean_utm_caches` | `UTM app cache` | 혼합 |
| [U2760](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2760) | `clean_utm_caches` | `UTM sandbox cache` | 혼합 |
| [U2761](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2761) | `clean_utm_caches` | `UTM temporary files` | 보호 |
| [U2885](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2885) | `clean_virtualization_tools` | `VMware Fusion cache` | 혼합 |
| [U2886](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2886) | `clean_virtualization_tools` | `Parallels cache` | 혼합 |
| [U2888](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2888) | `clean_virtualization_tools` | `VirtualBox cache` | 혼합 |
| [U2889](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2889) | `clean_virtualization_tools` | `Lima download cache` | 검토 |
| [U2890](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2890) | `clean_virtualization_tools` | `Vagrant temporary files` | 보호 |
| [U3082](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3082) | `clean_application_support_logs` | `safe_remove` | 혼합 |
| [U3137](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3137) | `clean_application_support_logs` | `safe_remove` | 혼합 |
| [U3139](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3139) | `clean_application_support_logs` | `safe_remove` | 혼합 |
| [U3176](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3176) | `clean_application_support_logs` | `safe_remove` | 진단 |
| [U3228](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3228) | `clean_application_support_logs` | `safe_remove` | 진단 |
| [U3230](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3230) | `clean_application_support_logs` | `safe_remove` | 진단 |
| [U3366](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3366) | `clean_cached_device_firmware` | `safe_remove` | 검토 |
| [U3800](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3800) | `report_agent_worktree_candidates` | `AI agent worktrees` | 보고 |
| [U4239](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4239) | `_check_large_file_candidates_body` | `mole_review_row` | 보고 |
| [U4407](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4407) | `_check_large_file_candidates_body` | `Docker storage` | 보고 |
| [U4575](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4575) | `clean_apple_silicon_caches` | `Rosetta 2 cache` | 제외 |
| [U4576](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4576) | `clean_apple_silicon_caches` | `Rosetta 2 user cache` | 제외 |
| [U4577](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4577) | `clean_apple_silicon_caches` | `Apple Silicon media service cache` | 제외 |

## S · lib/clean/system.sh

| 원본 행 | 상위 함수 | 대상 또는 호출 | 판정 |
|---|---|---|---|
| [S296](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L296) | `clean_deep_system` | `safe_sudo_find_delete` | 제외 |
| [S314](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L314) | `clean_deep_system` | `safe_sudo_find_delete` | 제외 |
| [S344](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L344) | `clean_deep_system` | `safe_sudo_find_delete` | 제외 |
| [S369](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L369) | `clean_deep_system` | `safe_sudo_find_delete` | 제외 |
| [S409](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L409) | `clean_deep_system` | `safe_sudo_find_delete` | 제외 |
| [S430](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L430) | `clean_deep_system` | `adobegc.log` | 제외 |
| [S566](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L566) | `clean_deep_system` | `safe_sudo_remove` | 보호 |
| [S642](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L642) | `clean_deep_system` | `safe_sudo_remove` | 제외 |
| [S716](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L716) | `clean_deep_system` | `safe_sudo_remove` | 제외 |
| [S781](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L781) | `clean_deep_system` | `idleassetsd 임시 다운로드` | 제외 |
| [S822](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L822) | `clean_deep_system` | `safe_sudo_find_delete` | 제외 |
| [S841](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L841) | `clean_deep_system` | `safe_sudo_find_delete` | 제외 |
| [S870](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L870) | `clean_deep_system` | `safe_sudo_find_delete` | 제외 |
| [S931](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L931) | `clean_deep_system` | `MemoryLimitViolations` | 제외 |

## D · lib/clean/dev.sh

| 원본 행 | 상위 함수 | 대상 또는 호출 | 판정 |
|---|---|---|---|
| [D212](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L212) | `clean_corepack_cache` | `Corepack cache` | 보호 |
| [D222](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L222) | `clean_corepack_cache` | `safe_clean` | 보호 |
| [D242](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L242)+ | `_dev_safe_clean_owner_absent_cache` | `_dev_safe_clean_process_guarded` | 공통 |
| [D259](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L259) | `clean_uv_cache` | `clean_tool_cache` | 도구 |
| [D263](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L263)+ | `clean_uv_cache` | `uv cache` | 도구 |
| [D356](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L356) | `clean_github_cli_cache` | `GitHub CLI cache` | 도구 |
| [D494](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L494) | `clean_conda_metadata_caches` | `clean_tool_cache` | F11 |
| [D594](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L594) | `clean_micromamba_caches` | `clean_tool_cache` | F11 |
| [D750](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L750) | `clean_pnpm_stores` | `pnpm cache` | 도구 |
| [D787](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L787)+ | `clean_bun_cache` | `Bun cache` | 혼합 |
| [D809](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L809) | `clean_bun_cache` | `bun cache` | 혼합 |
| [D822](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L822)+ | `clean_bun_cache` | `Orphaned bun cache` | 혼합 |
| [D840](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L840) | `clean_dev_npm` | `npm cache` | 도구 |
| [D855](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L855) | `clean_dev_npm` | `safe_clean` | F04 |
| [D871](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L871) | `clean_dev_npm` | `safe_clean` | F04 |
| [D878](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L878) | `clean_dev_npm` | `safe_clean` | F08 |
| [D883](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L883) | `clean_dev_npm` | `tnpm cache directory` | 혼합 |
| [D884](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L884) | `clean_dev_npm` | `tnpm logs` | 진단 |
| [D888](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L888) | `clean_dev_npm` | `Yarn v1 cache` | 혼합 |
| [D1029](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1029)+ | `clean_guarded_dev_cache_root` | `_dev_safe_clean_process_guarded` | 공통 |
| [D1060](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1060)+ | `clean_pyinstaller_bincache` | `PyInstaller binary cache` | 분석 |
| [D1105](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1105)+ | `clean_clang_module_cache` | `Clang module cache` | 분석 |
| [D1122](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1122) | `clean_dev_python` | `pip cache` | 현행+분리 |
| [D1125](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1125) | `clean_dev_python` | `pyenv cache` | F05 |
| [D1126](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1126) | `clean_dev_python` | `Poetry cache` | 혼합 |
| [D1134](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1134) | `clean_dev_python` | `Poetry artifacts cache` | 검토 |
| [D1135](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1135) | `clean_dev_python` | `Poetry package cache` | F18 |
| [D1138](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1138) | `clean_dev_python` | `PDM cache` | F17 |
| [D1141](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1141) | `clean_dev_python` | `Ruff cache` | F15 |
| [D1142](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1142) | `clean_dev_python` | `MyPy cache` | F16 |
| [D1143](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1143) | `clean_dev_python` | `Pytest cache` | 혼합 |
| [D1290](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1290) | `clean_go_cache_root` | `clean_tool_cache` | 도구 |
| [D1472](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1472) | `clean_dev_mise` | `mise cache` | 혼합 |
| [D1485](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1485) | `clean_dev_mise` | `safe_clean` | 혼합 |
| [D1729](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1729)+ | `clean_rust_dependency_cache_root` | `Cargo registry/cache` | 현재 |
| [D1772](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1772)+ | `clean_instruments_unsaved_traces` | `Instruments unsaved traces` | 보호 |
| [D1846](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1846)+ | `clean_dev_rust` | `Rustup downloads cache` | F03 |
| [D1861](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1861) | `clean_dev_ruby` | `rbenv download cache` | F06 |
| [D1862](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1862) | `clean_dev_ruby` | `gem spec cache` | F20 |
| [D1863](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1863) | `clean_dev_ruby` | `gem package cache` | F07 |
| [D1864](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1864) | `clean_dev_ruby` | `Ruby Bundler cache` | 혼합 |
| [D1870](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1870) | `clean_dev_perl` | `CPAN build artifacts` | 검토 |
| [D1913](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1913) | `check_multiple_versions` | `mole_review_row` | 보고 |
| [D2109](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2109) | `clean_dev_docker` | `Docker BuildX cache` | 검토 |
| [D2118](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2118) | `clean_dev_nix` | `Nix store garbage` | 제외 |
| [D2127](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2127) | `clean_dev_cloud` | `Kubernetes cache` | F19 |
| [D2128](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2128) | `clean_dev_cloud` | `Container storage temp` | 보호 |
| [D2129](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2129) | `clean_dev_cloud` | `Google Cloud logs` | 진단 |
| [D2130](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2130) | `clean_dev_cloud` | `Azure CLI logs` | 진단 |
| [D2164](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2164)+ | `clean_dev_typescript` | `TypeScript cache` | 검토 |
| [D2177](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2177) | `clean_dev_frontend` | `Electron cache` | 검토 |
| [D2178](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2178) | `clean_dev_frontend` | `node-gyp cache` | 혼합 |
| [D2179](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2179) | `clean_dev_frontend` | `node-gyp build cache` | 혼합 |
| [D2180](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2180) | `clean_dev_frontend` | `Turbo cache` | 검토 |
| [D2181](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2181) | `clean_dev_frontend` | `Vite cache` | 분석 |
| [D2182](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2182) | `clean_dev_frontend` | `Vite global cache` | 분석 |
| [D2183](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2183) | `clean_dev_frontend` | `Webpack cache` | 분석 |
| [D2184](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2184) | `clean_dev_frontend` | `Parcel cache` | 분석 |
| [D2185](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2185) | `clean_dev_frontend` | `ESLint cache` | 분석 |
| [D2186](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2186) | `clean_dev_frontend` | `Prettier cache` | 분석 |
| [D2300](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2300)+ | `clean_xcode_documentation_cache` | `Xcode documentation cache` | 제외 |
| [D2338](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2338) | `clean_xcode_documentation_cache` | `safe_sudo_remove` | 제외 |
| [D2542](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2542)+ | `_dev_clean_service_worker_process_guarded` | `Service Worker CacheStorage` | 보호 |
| [D2562](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2562) | `_xcode_safe_clean_guarded` | `safe_clean_guarded` | 공통 |
| [D2574](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2574) | `_xcode_safe_clean_guarded` | `safe_clean` | 공통 |
| [D2579](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2579) | `_xcode_safe_clean_guarded` | `safe_clean_guarded` | 공통 |
| [D2644](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2644)+ | `clean_xcode_xctest_devices` | `Xcode XCTestDevices test data` | 보호 |
| [D2794](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2794) | `clean_xcode_system_coresimulator_caches` | `safe_sudo_remove` | 제외 |
| [D3062](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3062) | `clean_xcode_device_support` | `DeviceSupport 이전 버전` | 보호 |
| [D3133](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3133)+ | `clean_xcode_device_support` | `_xcode_safe_clean_guarded` | 검토 |
| [D3140](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3140)+ | `clean_xcode_device_support` | `_xcode_safe_clean_guarded` | 진단 |
| [D3739](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3739)+ | `clean_dev_mobile` | `Simulator runtime cache` | 제외 |
| [D3744](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3744) | `clean_dev_mobile` | `Android Studio cache` | 혼합 |
| [D3747](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3747) | `clean_dev_mobile` | `Android build cache` | 검토 |
| [D3748](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3748) | `clean_dev_mobile` | `Android SDK cache` | 혼합 |
| [D3749](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3749)+ | `clean_dev_mobile` | `Xcode Interface Builder cache` | 검토 |
| [D3754](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3754) | `clean_dev_mobile` | `Swift package manager cache` | 혼합 |
| [D3755](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3755) | `clean_dev_mobile` | `Swift package manager library cache` | 혼합 |
| [D3757](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3757) | `clean_dev_mobile` | `Expo Go cache` | 검토 |
| [D3758](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3758) | `clean_dev_mobile` | `Expo Android APK cache` | 검토 |
| [D3759](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3759) | `clean_dev_mobile` | `Expo iOS simulator app cache` | 검토 |
| [D3760](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3760) | `clean_dev_mobile` | `Expo native modules cache` | 혼합 |
| [D3761](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3761) | `clean_dev_mobile` | `Expo schema cache` | F13 |
| [D3762](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3762) | `clean_dev_mobile` | `Expo template cache` | 검토 |
| [D3763](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3763) | `clean_dev_mobile` | `Expo versions cache` | F13 |
| [D3860](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3860)+ | `clean_dev_jvm` | `Gradle build cache` | 검토 |
| [D3869](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3869)+ | `clean_dev_jvm` | `Gradle notifications cache` | 검토 |
| [D3878](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3878)+ | `clean_dev_jvm` | `Gradle daemon/workers` | 보호 |
| [D3987](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3987) | `clean_dev_jetbrains_toolbox` | `JetBrains Toolbox old IDE version` | 제외 |
| [D4000](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4000) | `clean_dev_jetbrains_logs` | `JetBrains IDE logs` | 진단 |
| [D4349](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4349) | `clean_versioned_agent_root` | `safe_clean_guarded` | 공통 |
| [D4351](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4351) | `clean_versioned_agent_root` | `safe_clean_guarded` | 제외 |
| [D4375](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4375) | `clean_versioned_agent_root` | `safe_clean` | 제외 |
| [D4522](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4522) | `_claude_desktop_safe_clean_guarded` | `safe_clean_guarded` | 공통 |
| [D4542](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4542) | `_claude_desktop_safe_clean_guarded` | `safe_clean` | 제외 |
| [D4548](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4548) | `_claude_desktop_safe_clean_guarded` | `safe_clean_guarded` | 제외 |
| [D4655](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4655) | `clean_claude_desktop_bundled_versions` | `safe_clean_guarded` | 공통 |
| [D4656](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4656) | `clean_claude_desktop_bundled_versions` | `safe_clean_guarded` | 제외 |
| [D4661](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4661) | `clean_claude_desktop_bundled_versions` | `safe_clean` | 제외 |
| [D4702](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4702)+ | `clean_claude_desktop_bundled_versions` | `_claude_desktop_safe_clean_guarded` | 제외 |
| [D4860](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4860) | `clean_dev_automation_browsers` | `Leaked browser profiles` | 보호 |
| [D5154](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5154) | `clean_dev_orphan_servers` | `mole_review_row ·` | 보고 |
| [D5240](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5240)+ | `clean_dart_analysis_cache` | `Dart analysis cache` | 분석 |
| [D5296](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5296)+ | `clean_nuget_http_cache` | `NuGet HTTP cache` | F10 |
| [D5304](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5304)+ | `clean_nuget_http_cache` | `NuGet plugins cache` | 보호 |
| [D5355](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5355)+ | `clean_arduino_staging_cache` | `Arduino staging cache` | F12 |
| [D5361](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5361) | `clean_dev_other_langs` | `PHP Composer cache (legacy)` | F09 |
| [D5362](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5362) | `clean_dev_other_langs` | `PHP Composer cache` | F09 |
| [D5371](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5371) | `clean_dev_other_langs` | `Bazel cache` | 검토 |
| [D5372](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5372) | `clean_dev_other_langs` | `Zig cache` | 검토 |
| [D5381](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5381) | `clean_dev_cicd` | `Terraform cache` | 혼합 |
| [D5382](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5382) | `clean_dev_cicd` | `Grafana cache` | 혼합 |
| [D5385](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5385) | `clean_dev_cicd` | `Jenkins workspace cache` | 보호 |
| [D5386](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5386) | `clean_dev_cicd` | `GitLab Runner cache` | 혼합 |
| [D5387](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5387) | `clean_dev_cicd` | `GitHub Actions cache` | 혼합 |
| [D5388](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5388) | `clean_dev_cicd` | `CircleCI cache` | 혼합 |
| [D5391](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5391) | `clean_dev_cicd` | `SonarQube cache` | 혼합 |
| [D5395](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5395) | `clean_dev_database` | `Sequel Ace cache` | 혼합 |
| [D5396](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5396) | `clean_dev_database` | `Sequel Pro cache` | 혼합 |
| [D5397](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5397) | `clean_dev_database` | `Redis Desktop Manager cache` | 혼합 |
| [D5398](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5398) | `clean_dev_database` | `Navicat cache` | 혼합 |
| [D5399](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5399) | `clean_dev_database` | `DBeaver cache` | 혼합 |
| [D5400](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5400) | `clean_dev_database` | `Redis Insight cache` | 혼합 |
| [D5493](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5493)+ | `clean_postman_partition_caches` | `Postman partition caches` | 브라우저 |
| [D5501](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5501) | `clean_dev_api_tools` | `Postman cache` | 혼합 |
| [D5503](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5503) | `clean_dev_api_tools` | `Insomnia cache` | 혼합 |
| [D5504](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5504) | `clean_dev_api_tools` | `TablePlus cache` | 혼합 |
| [D5505](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5505) | `clean_dev_api_tools` | `Paw API cache` | 혼합 |
| [D5506](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5506) | `clean_dev_api_tools` | `Charles Proxy cache` | 혼합 |
| [D5507](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5507) | `clean_dev_api_tools` | `Proxyman cache` | 혼합 |
| [D5554](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5554) | `_codex_desktop_safe_clean_guarded` | `safe_clean_guarded` | 공통 |
| [D5559](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5559) | `_codex_desktop_safe_clean_guarded` | `safe_clean` | 공통 |
| [D5564](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5564) | `_codex_desktop_safe_clean_guarded` | `safe_clean_guarded` | 공통 |
| [D5630](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5630)+ | `clean_codex_desktop_caches` | `Codex Desktop cache` | 브라우저 |
| [D5832](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5832) | `_codex_staging_safe_clean_guarded` | `safe_clean_guarded` | 공통 |
| [D5836](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5836) | `_codex_staging_safe_clean_guarded` | `Codex Desktop stale update staging` | 제외 |
| [D5840](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5840) | `_codex_staging_safe_clean_guarded` | `safe_clean_guarded` | 제외 |
| [D6033](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6033)+ | `clean_codex_desktop_staging` | `_codex_staging_safe_clean_guarded` | 제외 |
| [D6220](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6220) | `_clean_codex_daemon_releases_locked` | `Codex daemon old releases` | 제외 |
| [D6400](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6400) | `clean_codex_crashpad_pending` | `safe_remove` | 진단 |
| [D6401](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6401) | `clean_codex_crashpad_pending` | `safe_remove` | 진단 |
| [D6479](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6479) | `_codex_runtime_safe_clean_guarded` | `safe_clean_guarded` | 공통 |
| [D6483](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6483) | `_codex_runtime_safe_clean_guarded` | `Codex CLI runtimes` | 제외 |
| [D6487](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6487) | `_codex_runtime_safe_clean_guarded` | `safe_clean_guarded` | 제외 |
| [D6564](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6564)+ | `clean_codex_runtimes` | `_codex_runtime_safe_clean_guarded` | 제외 |
| [D6674](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6674) | `_codex_marketplace_staging_safe_clean_guarded` | `safe_clean_guarded` | 제외 |
| [D6792](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6792)+ | `clean_codex_marketplace_staging` | `Codex marketplace staging` | 제외 |
| [D6821](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6821) | `clean_chromium_default_caches` | `HTTP · 소유 프로세스 검사 인수가 없는 분기` | 공통 |
| [D6822](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6822) | `clean_chromium_default_caches` | `Code Cache · 소유 프로세스 검사 인수가 없는 분기` | 공통 |
| [D6823](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6823) | `clean_chromium_default_caches` | `GPUCache · 소유 프로세스 검사 인수가 없는 분기` | 공통 |
| [D6824](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6824) | `clean_chromium_default_caches` | `DawnGraphiteCache · 소유 프로세스 검사 인수가 없는 분기` | 공통 |
| [D6825](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6825) | `clean_chromium_default_caches` | `DawnWebGPUCache · 소유 프로세스 검사 인수가 없는 분기` | 공통 |
| [D6829](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6829)+ | `clean_chromium_default_caches` | `HTTP` | 브라우저 |
| [D6831](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6831)+ | `clean_chromium_default_caches` | `Code Cache` | 브라우저 |
| [D6833](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6833)+ | `clean_chromium_default_caches` | `GPUCache` | 브라우저 |
| [D6835](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6835)+ | `clean_chromium_default_caches` | `DawnGraphiteCache` | 브라우저 |
| [D6837](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6837)+ | `clean_chromium_default_caches` | `DawnWebGPUCache` | 브라우저 |
| [D6871](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6871)+ | `clean_antigravity_caches` | `Antigravity/Gemini` | 보호 |
| [D6876](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6876)+ | `clean_antigravity_caches` | `Antigravity Graphite cache` | 보호 |
| [D6878](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6878)+ | `clean_antigravity_caches` | `Antigravity component cache` | 보호 |
| [D6880](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6880)+ | `clean_antigravity_caches` | `Antigravity extension cache` | 보호 |
| [D6882](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6882)+ | `clean_antigravity_caches` | `Antigravity` | 보호 |
| [D6947](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6947)+ | `clean_t3code_desktop_caches` | `T3 Code caches` | 브라우저 |
| [D6981](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6981)+ | `clean_chrome_devtools_mcp_caches` | `Chrome DevTools MCP` | 브라우저 |
| [D6986](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6986)+ | `clean_chrome_devtools_mcp_caches` | `Chrome DevTools MCP Dawn cache` | 브라우저 |
| [D6988](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6988)+ | `clean_chrome_devtools_mcp_caches` | `Chrome DevTools MCP shader cache` | 브라우저 |
| [D6990](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6990)+ | `clean_chrome_devtools_mcp_caches` | `Chrome DevTools MCP Graphite cache` | 브라우저 |
| [D6993](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6993)+ | `clean_chrome_devtools_mcp_caches` | `Chrome DevTools MCP component cache` | 검토 |
| [D6995](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6995)+ | `clean_chrome_devtools_mcp_caches` | `Chrome DevTools MCP extension cache` | 검토 |
| [D6999](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6999)+ | `clean_chrome_devtools_mcp_caches` | `Chrome DevTools MCP` | 보호 |
| [D7110](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7110)+ | `clean_playwright_mcp_caches` | `Playwright MCP cache` | 브라우저 |
| [D7274](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7274) | `clean_agent_browser_old_chrome` | `safe_clean_guarded` | 제외 |
| [D7296](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7296) | `clean_dev_misc` | `Unity cache` | 혼합 |
| [D7297](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7297) | `clean_dev_misc` | `MongoDB Compass cache` | 혼합 |
| [D7298](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7298) | `clean_dev_misc` | `GitHub Desktop cache` | 혼합 |
| [D7299](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7299) | `clean_dev_misc` | `Sentry crash reports` | 진단 |
| [D7300](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7300) | `clean_dev_misc` | `KSCrash reports` | 진단 |
| [D7301](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7301) | `clean_dev_misc` | `Crashlytics data` | 진단 |
| [D7303](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7303)+ | `clean_dev_misc` | `Antigravity cache` | 브라우저 |
| [D7317](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7317)+ | `clean_dev_misc` | `Filo cache` | 브라우저 |
| [D7327](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7327)+ | `clean_dev_misc` | `Claude cache` | 브라우저 |
| [D7338](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7338)+ | `clean_dev_misc` | `Qoder cache` | 브라우저 |
| [D7350](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7350) | `clean_dev_misc` | `Prisma cache` | 혼합 |
| [D7352](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7352) | `clean_dev_misc` | `OpenCode cache` | 혼합 |
| [D7376](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7376) | `clean_dev_misc` | `Cursor Agent logs` | 진단 |
| [D7384](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7384) | `clean_dev_misc` | `Cursor Agent worker logs` | 진단 |
| [D7401](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7401) | `clean_dev_misc` | `Wondershare installer payload` | 검토 |
| [D7417](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7417) | `clean_dev_shell` | `Oh My Zsh cache` | 혼합 |
| [D7419](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7419) | `clean_dev_shell` | `pre-commit cache` | 혼합 |
| [D7423](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7423) | `clean_dev_network` | `curl cache` | 혼합 |
| [D7424](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7424) | `clean_dev_network` | `wget cache` | 혼합 |
| [D7425](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7425) | `clean_dev_network` | `macOS curl cache` | 혼합 |
| [D7426](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7426) | `clean_dev_network` | `macOS wget cache` | 혼합 |
| [D7431](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7431) | `clean_dev_elixir` | `Hex cache` | 혼합 |
| [D7439](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7439) | `clean_dev_ocaml` | `Opam cache` | F14 |
| [D7480](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7480) | `clean_developer_tools` | `clean_dev_npm` | 단계 |
| [D7481](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7481) | `clean_developer_tools` | `clean_dev_python` | 단계 |
| [D7482](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7482) | `clean_developer_tools` | `clean_dev_go` | 단계 |
| [D7483](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7483) | `clean_developer_tools` | `clean_dev_mise` | 단계 |
| [D7484](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7484) | `clean_developer_tools` | `clean_dev_rust` | 단계 |
| [D7485](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7485) | `clean_developer_tools` | `check_rust_toolchains` | 보고 |
| [D7486](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7486) | `clean_developer_tools` | `clean_dev_ruby` | 단계 |
| [D7487](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7487) | `clean_developer_tools` | `clean_dev_perl` | 단계 |
| [D7488](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7488) | `clean_developer_tools` | `clean_dev_docker` | 단계 |
| [D7489](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7489) | `clean_developer_tools` | `clean_dev_cloud` | 단계 |
| [D7490](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7490) | `clean_developer_tools` | `clean_dev_nix` | 제외 |
| [D7491](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7491) | `clean_developer_tools` | `clean_dev_shell` | 단계 |
| [D7492](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7492) | `clean_developer_tools` | `clean_dev_frontend` | 단계 |
| [D7493](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7493) | `clean_developer_tools` | `clean_project_caches` | 검토 |
| [D7494](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7494) | `clean_developer_tools` | `clean_dev_mobile` | 단계 |
| [D7495](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7495) | `clean_developer_tools` | `clean_dev_jvm` | 검토 |
| [D7496](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7496) | `clean_developer_tools` | `clean_dev_jetbrains_toolbox` | 제외 |
| [D7497](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7497) | `clean_developer_tools` | `clean_dev_jetbrains_logs` | 진단 |
| [D7498](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7498) | `clean_developer_tools` | `clean_dev_ai_agents` | 단계 |
| [D7499](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7499) | `clean_developer_tools` | `clean_dev_automation_browsers` | 제외 |
| [D7500](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7500) | `clean_developer_tools` | `clean_dev_orphan_servers` | 보고 |
| [D7501](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7501) | `clean_developer_tools` | `clean_dev_other_langs` | 단계 |
| [D7502](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7502) | `clean_developer_tools` | `clean_dev_cicd` | 단계 |
| [D7503](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7503) | `clean_developer_tools` | `clean_dev_database` | 단계 |
| [D7504](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7504) | `clean_developer_tools` | `clean_dev_api_tools` | 단계 |
| [D7505](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7505) | `clean_developer_tools` | `clean_dev_network` | 단계 |
| [D7506](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7506) | `clean_developer_tools` | `clean_dev_misc` | 단계 |
| [D7507](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7507) | `clean_developer_tools` | `clean_dev_elixir` | 검토 |
| [D7508](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7508) | `clean_developer_tools` | `clean_dev_ocaml` | F14 |
| [D7511](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7511) | `clean_developer_tools` | `clean_xcode_tools` | 검토 |
| [D7512](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7512) | `clean_developer_tools` | `clean_instruments_unsaved_traces` | 보호 |
| [D7513](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7513) | `clean_developer_tools` | `clean_code_editors` | 단계 |
| [D7518](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7518) | `clean_developer_tools` | `safe_clean` | 단계 |
| [D7519](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7519) | `clean_developer_tools` | `Homebrew cache` | 현행+분리 |
| [D7525](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7525) | `clean_developer_tools` | `clean_homebrew` | 단계 |
| [D7527](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7527) | `clean_developer_tools` | `clean_homebrew_service_logs` | 진단 |

## A · lib/clean/app_caches.sh

| 원본 행 | 상위 함수 | 대상 또는 호출 | 판정 |
|---|---|---|---|
| [A192](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L192) | `_app_cache_safe_clean_guarded` | `safe_clean_guarded` | 공통 |
| [A200](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L200) | `_app_cache_safe_clean_guarded` | `safe_clean` | 공통 |
| [A205](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L205) | `_app_cache_safe_clean_guarded` | `safe_clean_guarded` | 공통 |
| [A368](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L368) | `clean_xcode_derived_data` | `Xcode DerivedData` | 검토 |
| [A424](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L424)+ | `clean_xcode_tools` | `Simulator cache` | 검토 |
| [A433](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L433)+ | `clean_xcode_tools` | `Simulator temp files` | 보호 |
| [A443](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L443)+ | `clean_xcode_tools` | `Simulator device data` | 보호 |
| [A453](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L453)+ | `clean_xcode_tools` | `CoreSimulator logs` | 진단 |
| [A486](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L486)+ | `clean_xcode_tools` | `Xcode cache` | 혼합 |
| [A518](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L518)+ | `clean_xcode_tools` | `Xcode build products` | 보호 |
| [A610](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L610) | `clean_editor_obsolete_extensions` | `safe_clean` | 제외 |
| [A626](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L626)+ | `clean_code_editors` | `VS Code cache` | 브라우저 |
| [A633](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L633) | `clean_code_editors` | `Sublime Text cache` | 혼합 |
| [A634](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L634) | `clean_code_editors` | `Zed cache` | 혼합 |
| [A637](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L637)+ | `clean_code_editors` | `Zed npm cache` | 혼합 |
| [A641](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L641) | `clean_code_editors` | `Zed logs` | 진단 |
| [A646](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L646)+ | `clean_code_editors` | `CodeBuddy Extension cache` | 브라우저 |
| [A650](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L650)+ | `clean_code_editors` | `CodeBuddy Extension logs` | 진단 |
| [A656](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L656)+ | `clean_code_editors` | `CodeBuddy CN cache` | 브라우저 |
| [A669](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L669)+ | `clean_code_editors` | `Cursor cache` | 브라우저 |
| [A784](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L784)+ | `clean_feishu_service_worker_caches` | `Service Worker CacheStorage` | 보호 |
| [A861](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L861)+ | `clean_notion_service_worker_caches` | `Notion Service Worker CacheStorage` | 보호 |
| [A912](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L912)+ | `clean_notion_partition_disk_caches` | `Notion web cache` | 브라우저 |
| [A1099](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1099) | `_clean_messaging_container_roots` | `safe_clean_guarded` | 공통 |
| [A1132](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1132)+ | `clean_wechat_container_caches` | `WeChat` | 혼합 |
| [A1163](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1163)+ | `clean_wechat_container_caches` | `WeCom` | 혼합 |
| [A1172](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1172)+ | `clean_communication_apps` | `Discord cache` | 브라우저 |
| [A1173](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1173)+ | `clean_communication_apps` | `Legcord cache` | 브라우저 |
| [A1175](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1175)+ | `clean_communication_apps` | `Vesktop cache` | 브라우저 |
| [A1179](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1179)+ | `clean_communication_apps` | `Slack cache` | 브라우저 |
| [A1180](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1180) | `clean_communication_apps` | `Zoom cache` | 혼합 |
| [A1181](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1181) | `clean_communication_apps` | `WeChat cache` | 혼합 |
| [A1182](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1182) | `clean_communication_apps` | `Telegram cache` | 혼합 |
| [A1184](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1184) | `clean_communication_apps` | `Microsoft Teams cache` | 혼합 |
| [A1185](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1185) | `clean_communication_apps` | `WhatsApp cache` | 혼합 |
| [A1186](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1186) | `clean_communication_apps` | `Skype cache` | 혼합 |
| [A1187](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1187) | `clean_communication_apps` | `Tencent Meeting cache` | 혼합 |
| [A1188](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1188) | `clean_communication_apps` | `WeCom cache` | 혼합 |
| [A1189](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1189) | `clean_communication_apps` | `QQ cache` | 혼합 |
| [A1190](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1190) | `clean_communication_apps` | `Feishu cache` | 혼합 |
| [A1191](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1191)+ | `clean_communication_apps` | `Feishu cache` | 혼합 |
| [A1200](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1200)+ | `clean_communication_apps` | `Microsoft Teams legacy cache` | 브라우저 |
| [A1213](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1213) | `clean_dingtalk` | `DingTalk iDingTalk cache` | 혼합 |
| [A1214](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1214) | `clean_dingtalk` | `AliLang security component` | 제외 |
| [A1216](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1216) | `clean_dingtalk` | `DingTalk logs` | 진단 |
| [A1217](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1217) | `clean_dingtalk` | `DingTalk holmes logs` | 진단 |
| [A1222](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1222) | `clean_ai_apps` | `ChatGPT cache` | 혼합 |
| [A1223](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1223) | `clean_ai_apps` | `Claude desktop cache` | 혼합 |
| [A1224](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1224) | `clean_ai_apps` | `Claude logs` | 진단 |
| [A1225](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1225) | `clean_ai_apps` | `LM Studio cache` | 혼합 |
| [A1297](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1297)+ | `clean_figma_desktop_caches` | `Figma cache` | 브라우저 |
| [A1302](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1302) | `clean_design_tools` | `Sketch cache` | 검토 |
| [A1303](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1303) | `clean_design_tools` | `Sketch app cache` | 검토 |
| [A1305](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1305)+ | `clean_design_tools` | `Adobe cache` | 검토 |
| [A1308](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1308)+ | `clean_design_tools` | `Adobe app caches` | 검토 |
| [A1313](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1313)+ | `clean_design_tools` | `Adobe media cache files` | 검토 |
| [A1373](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1373) | `clean_jianying_pro_generated_caches` | `JianyingPro generated cache` | 검토 |
| [A1377](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1377) | `clean_video_tools` | `ScreenFlow cache` | 검토 |
| [A1378](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1378) | `clean_video_tools` | `Final Cut Pro cache` | 검토 |
| [A1379](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1379) | `clean_video_tools` | `DaVinci Resolve cache` | 검토 |
| [A1380](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1380) | `clean_video_tools` | `DaVinci Resolve CacheClip` | 검토 |
| [A1381](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1381) | `clean_video_tools` | `Premiere Pro cache` | 검토 |
| [A1937](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1937) | `clean_autodesk_fusion_old_bundles` | `safe_remove` | 제외 |
| [A1995](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1995) | `clean_3d_tools` | `Blender cache` | 검토 |
| [A1996](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1996) | `clean_3d_tools` | `Cinema 4D cache` | 검토 |
| [A2019](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2019)+ | `clean_3d_tools` | `Autodesk cache` | 검토 |
| [A2027](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2027) | `clean_3d_tools` | `SketchUp cache` | 검토 |
| [A2068](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2068) | `clean_futu_update_downloads` | `safe_clean_guarded` | 검토 |
| [A2077](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2077) | `clean_productivity_apps` | `MiaoYan cache` | 혼합 |
| [A2078](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2078) | `clean_productivity_apps` | `Klee cache` | 혼합 |
| [A2079](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2079) | `clean_productivity_apps` | `Klee desktop cache` | 혼합 |
| [A2080](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2080) | `clean_productivity_apps` | `Ora browser cache` | 혼합 |
| [A2081](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2081) | `clean_productivity_apps` | `Filo cache` | 혼합 |
| [A2082](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2082) | `clean_productivity_apps` | `Flomo cache` | 혼합 |
| [A2083](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2083) | `clean_productivity_apps` | `Quark video cache` | 혼합 |
| [A2084](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2084) | `clean_productivity_apps` | `NetNewsWire cache` | 혼합 |
| [A2085](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2085) | `clean_productivity_apps` | `MindNode cache` | 혼합 |
| [A2086](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2086) | `clean_productivity_apps` | `Kaku cache` | 혼합 |
| [A2087](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2087) | `clean_productivity_apps` | `Spacedrive thumbnail cache` | 이미지 |
| [A2088](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2088) | `clean_productivity_apps` | `Folo cache` | 브라우저 |
| [A2095](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2095) | `clean_media_players` | `Apple Music cache` | 혼합 |
| [A2096](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2096) | `clean_media_players` | `Apple Podcasts cache` | 혼합 |
| [A2098](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2098) | `clean_media_players` | `Podcasts streamed media` | 보호 |
| [A2099](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2099) | `clean_media_players` | `Podcasts artwork cache` | 이미지 |
| [A2100](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2100) | `clean_media_players` | `Podcasts image cache` | 이미지 |
| [A2101](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2101) | `clean_media_players` | `Podcasts download temp` | 보호 |
| [A2102](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2102) | `clean_media_players` | `Apple TV cache` | 혼합 |
| [A2103](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2103) | `clean_media_players` | `Plex cache` | 혼합 |
| [A2104](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2104) | `clean_media_players` | `NetEase Music cache` | 혼합 |
| [A2105](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2105) | `clean_media_players` | `QQ Music cache` | 혼합 |
| [A2106](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2106) | `clean_media_players` | `QQ Music Mac cache` | 혼합 |
| [A2110](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2110) | `clean_media_players` | `safe_clean` | 보호 |
| [A2111](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2111) | `clean_media_players` | `safe_clean` | 진단 |
| [A2112](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2112) | `clean_media_players` | `safe_clean` | 혼합 |
| [A2113](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2113) | `clean_media_players` | `safe_clean` | 보호 |
| [A2115](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2115) | `clean_media_players` | `QQ Music container cache` | 혼합 |
| [A2116](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2116) | `clean_media_players` | `Kugou Music cache` | 혼합 |
| [A2117](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2117) | `clean_media_players` | `Kuwo Music cache` | 혼합 |
| [A2121](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2121) | `clean_video_players` | `IINA cache` | 혼합 |
| [A2122](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2122) | `clean_video_players` | `VLC cache` | 혼합 |
| [A2123](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2123) | `clean_video_players` | `MPV cache` | 혼합 |
| [A2124](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2124) | `clean_video_players` | `iQIYI cache` | 혼합 |
| [A2125](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2125) | `clean_video_players` | `Tencent Video cache` | 혼합 |
| [A2129](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2129) | `clean_video_players` | `safe_clean` | 검토 |
| [A2130](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2130) | `clean_video_players` | `safe_clean` | 혼합 |
| [A2131](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2131) | `clean_video_players` | `safe_clean` | 보호 |
| [A2133](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2133) | `clean_video_players` | `Bilibili cache` | 혼합 |
| [A2134](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2134) | `clean_video_players` | `Douyu cache` | 혼합 |
| [A2135](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2135) | `clean_video_players` | `Huya cache` | 혼합 |
| [A2136](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2136) | `clean_video_players` | `SenPlayer video cache` | 혼합 |
| [A2137](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2137) | `clean_video_players` | `Stremio cache` | 혼합 |
| [A2139](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2139) | `clean_video_players` | `Stremio server cache` | 혼합 |
| [A2144](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2144) | `clean_download_managers` | `Aria2 cache` | 혼합 |
| [A2145](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2145) | `clean_download_managers` | `Transmission cache` | 혼합 |
| [A2146](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2146) | `clean_download_managers` | `qBittorrent cache` | 혼합 |
| [A2147](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2147) | `clean_download_managers` | `Downie cache` | 혼합 |
| [A2148](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2148) | `clean_download_managers` | `Folx cache` | 혼합 |
| [A2149](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2149) | `clean_download_managers` | `Pacifist cache` | 혼합 |
| [A2193](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2193) | `clean_neatdm_stale_segments` | `safe_remove` | 보호 |
| [A2219](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2219) | `clean_gaming_platforms` | `Steam cache` | 혼합 |
| [A2221](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2221) | `clean_gaming_platforms` | `Steam web cache` | 혼합 |
| [A2222](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2222) | `clean_gaming_platforms` | `Steam app cache` | 혼합 |
| [A2223](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2223) | `clean_gaming_platforms` | `Steam depot cache` | 보호 |
| [A2224](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2224) | `clean_gaming_platforms` | `Steam shader cache` | 검토 |
| [A2225](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2225) | `clean_gaming_platforms` | `Steam logs` | 진단 |
| [A2227](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2227) | `clean_gaming_platforms` | `Epic Games cache` | 혼합 |
| [A2228](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2228) | `clean_gaming_platforms` | `Battle.net cache` | 혼합 |
| [A2230](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2230) | `clean_gaming_platforms` | `Battle.net app cache` | 혼합 |
| [A2232](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2232) | `clean_gaming_platforms` | `EA Origin cache` | 혼합 |
| [A2233](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2233) | `clean_gaming_platforms` | `GOG Galaxy cache` | 혼합 |
| [A2234](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2234) | `clean_gaming_platforms` | `Riot Games cache` | 혼합 |
| [A2236](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2236) | `clean_gaming_platforms` | `Minecraft logs` | 진단 |
| [A2237](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2237) | `clean_gaming_platforms` | `Minecraft crash reports` | 진단 |
| [A2238](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2238) | `clean_gaming_platforms` | `Minecraft web cache` | 혼합 |
| [A2239](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2239) | `clean_gaming_platforms` | `Minecraft web cache 2` | 혼합 |
| [A2242](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2242) | `clean_gaming_platforms` | `Lunar Client game cache` | 혼합 |
| [A2243](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2243) | `clean_gaming_platforms` | `Lunar Client launcher cache` | 혼합 |
| [A2244](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2244) | `clean_gaming_platforms` | `Lunar Client logs` | 진단 |
| [A2245](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2245) | `clean_gaming_platforms` | `Lunar Client offline logs` | 진단 |
| [A2246](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2246) | `clean_gaming_platforms` | `Lunar Client offline file logs` | 진단 |
| [A2248](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2248) | `clean_gaming_platforms` | `PCSX2 cache` | 혼합 |
| [A2250](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2250) | `clean_gaming_platforms` | `PCSX2 shader cache` | 검토 |
| [A2251](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2251) | `clean_gaming_platforms` | `PCSX2 logs` | 진단 |
| [A2254](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2254) | `clean_gaming_platforms` | `RPCS3 cache` | 혼합 |
| [A2255](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2255) | `clean_gaming_platforms` | `RPCS3 logs` | 진단 |
| [A2260](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2260) | `clean_translation_apps` | `Youdao Dictionary cache` | 혼합 |
| [A2261](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2261) | `clean_translation_apps` | `Eudict cache` | 혼합 |
| [A2262](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2262) | `clean_translation_apps` | `Bob Translation cache` | 혼합 |
| [A2266](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2266) | `clean_screenshot_tools` | `CleanShot cache` | 혼합 |
| [A2267](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2267) | `clean_screenshot_tools` | `Camo cache` | 혼합 |
| [A2268](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2268) | `clean_screenshot_tools` | `Xnip cache` | 혼합 |
| [A2272](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2272) | `clean_email_clients` | `Spark cache` | 혼합 |
| [A2273](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2273) | `clean_email_clients` | `Airmail cache` | 혼합 |
| [A2277](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2277) | `clean_task_apps` | `Todoist cache` | 혼합 |
| [A2278](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2278) | `clean_task_apps` | `Any.do cache` | 혼합 |
| [A2282](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2282) | `clean_shell_utils` | `Zsh completion cache` | F02 |
| [A2283](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2283) | `clean_shell_utils` | `less history` | 보호 |
| [A2284](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2284) | `clean_shell_utils` | `Vim temporary files` | 보호 |
| [A2285](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2285) | `clean_shell_utils` | `Cacher logs` | 진단 |
| [A2286](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2286) | `clean_shell_utils` | `Kite logs` | 진단 |
| [A2287](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2287) | `clean_shell_utils` | `Warp cache` | 혼합 |
| [A2288](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2288) | `clean_shell_utils` | `Warp log` | 진단 |
| [A2289](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2289) | `clean_shell_utils` | `Warp Sentry crash reports` | 진단 |
| [A2290](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2290) | `clean_shell_utils` | `Ghostty cache` | 혼합 |
| [A2294](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2294) | `clean_system_utils` | `Input Source Pro cache` | 혼합 |
| [A2295](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2295) | `clean_system_utils` | `WakaTime cache` | 보호 |
| [A2297](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2297) | `clean_system_utils` | `WeType image cache` | 이미지 |
| [A2298](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2298) | `clean_system_utils` | `WeType dict update cache` | 보호 |
| [A2301](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2301)+ | `clean_system_utils` | `mihomo-party cache` | 브라우저 |
| [A2311](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2311) | `clean_system_utils` | `Stash cache` | 혼합 |
| [A2385](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2385)+ | `clean_obsidian_service_worker_caches` | `Obsidian Service Worker CacheStorage` | 보호 |
| [A2417](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2417)+ | `clean_obsidian_electron_caches` | `Obsidian web cache` | 브라우저 |
| [A2424](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2424) | `clean_note_apps` | `Notion cache` | 혼합 |
| [A2425](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2425) | `clean_note_apps` | `Obsidian cache` | 혼합 |
| [A2432](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2432) | `clean_note_apps` | `Logseq cache` | 혼합 |
| [A2433](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2433) | `clean_note_apps` | `Bear cache` | 혼합 |
| [A2434](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2434) | `clean_note_apps` | `Evernote cache` | 혼합 |
| [A2435](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2435) | `clean_note_apps` | `Yinxiang Note cache` | 혼합 |
| [A2439](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2439) | `clean_launcher_apps` | `Alfred cache` | 혼합 |
| [A2440](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2440) | `clean_launcher_apps` | `The Unarchiver cache` | 혼합 |
| [A2444](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2444) | `clean_remote_desktop` | `TeamViewer cache` | 혼합 |
| [A2445](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2445) | `clean_remote_desktop` | `AnyDesk cache` | 혼합 |
| [A2446](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2446) | `clean_remote_desktop` | `ToDesk cache` | 혼합 |
| [A2447](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2447) | `clean_remote_desktop` | `Sunlogin cache` | 혼합 |
| [A2487](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2487) | `clean_update_package_leftovers` | `_mole_collect_stale_regular_files` | 검토 |
| [A2490](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2490) | `clean_update_package_leftovers` | `_mole_collect_stale_regular_files` | 검토 |
| [A2493](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2493) | `clean_update_package_leftovers` | `Update package leftovers` | 검토 |

## O · lib/clean/apps.sh

| 원본 행 | 상위 함수 | 대상 또는 호출 | 판정 |
|---|---|---|---|
| [O80](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L80) | `clean_ds_store_tree` | `safe_remove` | 보호 |
| [O1188](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1188) | `clean_orphaned_app_data` | `safe_clean_guarded` | 보호 |
| [O1300](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1300) | `clean_orphaned_app_data` | `safe_clean_guarded` | 검토 |
| [O2524](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L2524) | `clean_orphaned_system_services` | `safe_sudo_remove` | 제외 |

## C · lib/clean/caches.sh

| 원본 행 | 상위 함수 | 대상 또는 호출 | 판정 |
|---|---|---|---|
| [C230](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L230) | `clean_service_worker_cache` | `safe_remove` | 보호 |
| [C1029](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1029) | `clean_project_cache_target` | `safe_clean` | 공통 |
| [C1031](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1031) | `clean_project_cache_target` | `safe_clean_guarded` | 검토 |
| [C1045](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1045) | `clean_project_cache_target` | `safe_remove` | 검토 |
| [C1220](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1220) | `clean_python_bytecode_cache_group` | `safe_remove` | 검토 |

## W · lib/clean/brew.sh

| 원본 행 | 상위 함수 | 대상 또는 호출 | 판정 |
|---|---|---|---|
| [W690](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L690) | `clean_homebrew_service_logs` | `Homebrew service logs` | 진단 |

## T · lib/clean/snapshots.sh

| 원본 행 | 상위 함수 | 대상 또는 호출 | 판정 |
|---|---|---|---|
| [T53](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/snapshots.sh#L53) | `mole_local_snapshot_rows` | `Time Machine local snapshots` | 보고 |
| [T56](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/snapshots.sh#L56) | `mole_local_snapshot_rows` | `APFS snapshots` | 보고 |
