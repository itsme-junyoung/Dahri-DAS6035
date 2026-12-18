# Mole 1.77.0 함수와 정리 호출 색인

[정리 대상별 판단과 조건](MOLE_CLEAN.md) · [따리 실행 범위](../plan/CLEAN_NOW.md)

설치본의 진입 스크립트와 관련 모듈 10개에서 최상위 함수 547개를 행 번호로 찾을 수 있다. 링크는 같은 태그의 원본을 가리킨다. 설치 과정에서 경로나 행 번호가 바뀌었을 때에는 함수 이름과 설치본 해시를 우선한다.

오른쪽 열은 실행 단계와 정리·안내 도우미가 명시된 566곳을 좁혀 보는 용도다. 줄마다 첫 번째로 일치한 호출을 세고 여러 줄의 인수에서 고정 표시명을 읽을 수 있을 때 함께 붙였다. 동적 인수와 반복문은 여러 대상에 대응한다. 대시는 아래 이름이 나타나지 않았다는 의미다. 다른 명령 전용 함수와 공용 보조 함수도 포함하므로 호출 수를 실제 삭제 건수로 해석할 수 없다. 도구별 명령과 직접 처리하는 예외는 위 조사표에서 확인한다.

| 호출 이름 | 위치 수 |
|---|---:|
| `safe_clean` | 407 |
| `_run_developer_cleanup_step` | 35 |
| `safe_clean_guarded` | 30 |
| `safe_remove` | 29 |
| `_run_cleanup_step` | 21 |
| `clean_tool_cache` | 12 |
| `safe_sudo_find_delete` | 11 |
| `safe_sudo_remove` | 7 |
| `mole_review_row` | 7 |
| `safe_find_delete` | 3 |
| `_mole_clean_section_budget_spent` | 2 |
| `_mole_collect_stale_regular_files` | 2 |

## [bin/clean.sh](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh)

설치본 SHA-256 `96f1bbc119411ed6ed38d5da6f58774e1825e96eec7f79d34c1395c05b597360` · 함수 35개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`prepare_clean_preview_file`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L84) | — |
| [`run_clean_preview_as_invoking_user`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L106) | — |
| [`publish_clean_preview_file`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L110) | — |
| [`defer_cleanup_family`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L159) | — |
| [`format_deferred_cleanup_families`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L174) | — |
| [`_clean_system_disk_kb`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L195) | — |
| [`show_critical_disk_analyze_hint`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L210) | — |
| [`register_dry_run_cleanup_target`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L221) | — |
| [`append_dry_run_cleanup_target`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L244) | — |
| [`record_dry_run_cleanup_target`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L280) | — |
| [`emit_deduplicated_dry_run_ledger`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L343) | — |
| [`write_clean_preview_header`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L486) | — |
| [`render_clean_preview_from_ledger`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L502) | — |
| [`read_clean_sudo_choice`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L564) | — |
| [`read_clean_sudo_password_remainder`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L584) | — |
| [`prompt_for_system_clean`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L597) | — |
| [`cleanup`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L671) | — |
| [`flush_idle_section_slot`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L725) | — |
| [`start_section`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L732) | — |
| [`end_section`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L753) | — |
| [`normalize_paths_for_cleanup`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L774) | — |
| [`_cleanup_path_sizes_kb`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L815) | — |
| [`get_cleanup_path_size_kb`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L866) | — |
| [`classify_cleanup_risk`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L872) | — |
| [`_safe_clean_spinner_label`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L918) | — |
| [`_safe_clean_impl`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L964) | [1368](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1368) safe_remove<br>[1502](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1502) safe_remove |
| [`safe_clean`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1633) | — |
| [`safe_clean_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1641) | — |
| [`_clean_write_refusal`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1650) | — |
| [`_clean_write_check`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1663) | — |
| [`refuse_cleanup_without_write_access`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1683) | — |
| [`start_cleanup`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1711) | — |
| [`perform_cleanup`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1801) | [1975](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1975) _run_cleanup_step · --required<br>[1984](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1984) _run_cleanup_step · clean_deep_system<br>[1985](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1985) _run_cleanup_step · clean_local_snapshots<br>[1999](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L1999) _run_cleanup_step · clean_user_essentials<br>[2000](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2000) _run_cleanup_step · clean_finder_metadata<br>[2005](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2005) _run_cleanup_step · clean_app_caches<br>[2010](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2010) _run_cleanup_step · clean_browsers<br>[2018](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2018) _run_cleanup_step · run_cloud_and_office_cleanup<br>[2033](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2033) _run_cleanup_step · clean_developer_tools<br>[2038](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2038) _run_cleanup_step · clean_user_gui_applications<br>[2043](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2043) _run_cleanup_step · clean_virtualization_tools<br>[2048](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2048) _run_cleanup_step · clean_application_support_logs<br>[2053](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2053) _run_cleanup_step · clean_orphaned_app_data<br>[2054](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2054) _run_cleanup_step · clean_orphaned_system_services<br>[2061](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2061) _run_cleanup_step · clean_orphaned_container_stubs<br>[2062](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2062) _run_cleanup_step · show_user_launch_agent_hint_notice<br>[2066](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2066) _run_cleanup_step · clean_apple_silicon_caches<br>[2072](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2072) _run_cleanup_step · clean_cached_device_firmware<br>[2077](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2077) _run_cleanup_step · clean_time_machine_failed_backups<br>[2082](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2082) _run_cleanup_step · check_large_file_candidates<br>[2087](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2087) _run_cleanup_step · show_project_artifact_hint_notice |
| [`run_cloud_and_office_cleanup`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2342) | — |
| [`main`](https://github.com/tw93/Mole/blob/V1.77.0/bin/clean.sh#L2379) | — |

## [lib/clean/user.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh)

설치본 SHA-256 `eb71d2e03ad36b59b05153bb2c62568eef009468a1b7956296eb751b071a2516` · 함수 93개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`_user_process_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L15) | — |
| [`_user_safe_clean_process_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L19) | [28](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L28) safe_clean_guarded<br>[33](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L33) safe_clean<br>[38](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L38) safe_clean_guarded |
| [`clean_trash`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L46) | [143](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L143) safe_remove |
| [`_user_cache_overlaps_relocated_tool_home`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L176) | — |
| [`_user_cache_deno_delete_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L213) | — |
| [`_user_cache_root_held_by_singleton`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L261) | — |
| [`_user_cache_holds_socket`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L294) | — |
| [`_user_cache_final_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L310) | — |
| [`_user_cache_delete_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L326) | — |
| [`_user_log_delete_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L345) | — |
| [`_clean_user_log_directory`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L359) | [395](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L395) safe_clean_guarded |
| [`clean_user_essentials`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L402) | [475](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L475) safe_clean_guarded · User app cache |
| [`_clean_recent_items`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L503) | [517](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L517) safe_clean · Recent items list<br>[520](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L520) safe_clean · Recent items preferences |
| [`_incomplete_download_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L523) | — |
| [`_clean_incomplete_downloads`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L550) | [578](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L578) safe_clean_guarded |
| [`_mail_attachment_is_untouched_copy`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L600) | — |
| [`_mail_attachment_delete_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L634) | — |
| [`_clean_mail_downloads`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L639) | [725](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L725) safe_remove<br>[726](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L726) safe_remove |
| [`_clean_chromium_old_versions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L764) | [900](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L900) safe_sudo_remove<br>[902](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L902) safe_remove |
| [`is_google_chrome_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L939) | — |
| [`is_microsoft_edge_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L947) | — |
| [`is_brave_browser_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L951) | — |
| [`is_chromium_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L955) | — |
| [`_firefox_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L959) | — |
| [`_dropbox_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L963) | — |
| [`_google_drive_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L967) | — |
| [`_onedrive_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L971) | — |
| [`_mail_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L975) | — |
| [`_arc_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L979) | — |
| [`_vivaldi_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L983) | — |
| [`_qqbrowser_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L987) | — |
| [`_browseros_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L991) | — |
| [`_utm_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L998) | — |
| [`_clean_chrome_profile_caches_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1002) | — |
| [`_clean_firefox_caches_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1033) | — |
| [`_clean_dropbox_caches_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1040) | — |
| [`clean_chrome_old_versions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1048) | — |
| [`clean_edge_old_versions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1066) | — |
| [`clean_edge_updater_old_versions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1084) | [1183](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1183) safe_remove |
| [`clean_brave_old_versions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1216) | — |
| [`clean_finder_metadata`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1235) | — |
| [`clean_support_app_data`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1243) | [1249](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1249) safe_find_delete · Crash reporter data<br>[1262](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1262) safe_clean · Messages sticker cache<br>[1263](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1263) safe_clean · Messages preview attachment cache<br>[1264](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1264) safe_clean · Messages preview sticker cache |
| [`_container_cache_list_entries`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1272) | — |
| [`_container_cache_scan_finish`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1328) | — |
| [`_container_cache_budget_note`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1336) | — |
| [`_wallpaper_stale_render_files`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1355) | — |
| [`_clean_wallpaper_renders`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1427) | [1435](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1435) safe_clean · Wallpaper agent cache |
| [`clean_app_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1440) | [1447](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1447) safe_clean · Saved application states<br>[1448](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1448) safe_clean · Photo analysis cache<br>[1449](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1449) safe_clean · Apple ID cache<br>[1450](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1450) safe_clean · WebKit network cache<br>[1452](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1452) safe_clean · QuickLook thumbnails<br>[1453](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1453) safe_clean · QuickLook cache<br>[1454](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1454) safe_clean · Icon services cache<br>[1458](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1458) safe_clean · Identity caches<br>[1459](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1459) safe_clean · Siri suggestions cache<br>[1464](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1464) safe_clean · Address Book photo cache<br>[1476](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1476) safe_clean · Media analysis cache<br>[1477](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1477) safe_clean · Media analysis temp files<br>[1478](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1478) safe_clean · App Store cache<br>[1479](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1479) safe_clean · Apple Configurator temp files<br>[1480](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1480) safe_clean · Wallpaper aerials temp files<br>[1481](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1481) safe_clean · Geod temp files<br>[1482](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1482) safe_clean · Stocks cache<br>[1488](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1488) safe_clean · macOS Help system cache<br>[1489](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1489) safe_clean · Maps geo tile cache<br>[1490](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1490) safe_clean · Memoji picker cache<br>[1491](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1491) safe_clean · Music album art cache<br>[1492](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1492) safe_clean · CoreDevice service cache<br>[1493](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1493) safe_clean · Apple Intelligence extension cache<br>[1494](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1494) safe_clean · Apple Media Services temp files<br>[1495](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1495) safe_clean · Apple Media Services cache<br>[1496](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1496) safe_clean · Duet Expert cache<br>[1497](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1497) safe_clean · Parsecd cache<br>[1498](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1498) safe_clean · Apple Python cache<br>[1540](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1540) _mole_clean_section_budget_spent |
| [`clean_handoff_pasteboard_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1579) | [1611](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1611) safe_remove |
| [`_mole_dir_has_entries`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1633) | — |
| [`process_container_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1649) | [1729](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1729) safe_remove |
| [`clean_group_container_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1744) | [1929](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1929) safe_remove<br>[1947](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1947) _mole_clean_section_budget_spent |
| [`resolve_existing_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1976) | — |
| [`external_volume_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1990) | — |
| [`validate_external_volume_target`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L1994) | — |
| [`_mole_external_volume_final_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2066) | — |
| [`_report_external_metadata_failure`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2081) | — |
| [`clean_external_volume_target`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2114) | [2237](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2237) safe_remove<br>[2291](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2291) safe_remove |
| [`_ardia_cache_path_is_physical`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2320) | — |
| [`_ardia_cache_owner_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2329) | — |
| [`_clean_ardia_browser_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2340) | — |
| [`clean_browsers`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2364) | [2367](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2367) safe_clean · Safari cache<br>[2419](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2419) safe_clean · GoogleUpdater CRX cache<br>[2420](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2420) safe_clean · GoogleUpdater old files<br>[2430](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2430) safe_clean · Edge cache<br>[2434](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2434) safe_clean · Arc cache<br>[2437](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2437) safe_clean · Arc code cache<br>[2438](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2438) safe_clean · Arc GPU cache<br>[2439](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2439) safe_clean · Arc Dawn cache<br>[2440](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2440) safe_clean · Arc GR shader cache<br>[2441](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2441) safe_clean · Arc Graphite Dawn cache<br>[2442](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2442) safe_clean · Arc shader cache<br>[2443](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2443) safe_clean · Arc GR shader cache<br>[2444](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2444) safe_clean · Arc Dawn cache<br>[2445](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2445) safe_clean · Arc crash reports<br>[2446](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2446) safe_clean · Arc code cache<br>[2447](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2447) safe_clean · Arc GPU cache<br>[2448](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2448) safe_clean · Arc Dawn cache<br>[2449](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2449) safe_clean · Arc GR shader cache<br>[2450](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2450) safe_clean · Arc Graphite Dawn cache<br>[2451](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2451) safe_clean · Arc shader cache<br>[2452](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2452) safe_clean · Arc GR shader cache<br>[2453](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2453) safe_clean · Arc Dawn cache<br>[2454](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2454) safe_clean · Arc component CRX cache<br>[2455](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2455) safe_clean · Arc extensions CRX cache<br>[2456](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2456) safe_clean · Arc crash reports<br>[2473](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2473) safe_clean · Dia cache<br>[2485](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2485) safe_clean · Dia HTTP cache<br>[2486](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2486) safe_clean · Dia code cache<br>[2487](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2487) safe_clean · Dia Graphite Dawn cache<br>[2488](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2488) safe_clean · Dia GPU cache<br>[2489](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2489) safe_clean · Dia component CRX cache<br>[2490](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2490) safe_clean · Dia extensions CRX cache<br>[2491](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2491) safe_clean · Dia Dawn Graphite cache<br>[2492](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2492) safe_clean · Dia Dawn WebGPU cache<br>[2493](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2493) safe_clean · Dia GPU cache<br>[2516](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2516) safe_clean · Brave app cache<br>[2517](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2517) safe_clean · Brave code cache<br>[2518](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2518) safe_clean · Brave GPU cache<br>[2519](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2519) safe_clean · Brave Dawn cache<br>[2520](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2520) safe_clean · Brave GR shader cache<br>[2521](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2521) safe_clean · Brave Graphite Dawn cache<br>[2522](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2522) safe_clean · Brave component CRX cache<br>[2523](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2523) safe_clean · Brave shader cache<br>[2524](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2524) safe_clean · Brave GR shader cache<br>[2525](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2525) safe_clean · Brave Dawn cache<br>[2526](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2526) safe_clean · Brave crash reports<br>[2536](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2536) safe_clean · Helium cache<br>[2537](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2537) safe_clean · Helium GPU cache<br>[2538](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2538) safe_clean · Helium component cache<br>[2539](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2539) safe_clean · Helium extensions cache<br>[2540](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2540) safe_clean · Helium shader cache<br>[2541](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2541) safe_clean · Helium Dawn cache<br>[2542](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2542) safe_clean · Helium shader cache<br>[2543](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2543) safe_clean · Helium app cache<br>[2547](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2547) safe_clean · Yandex cache<br>[2548](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2548) safe_clean · Yandex shader cache<br>[2549](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2549) safe_clean · Yandex GR shader cache<br>[2550](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2550) safe_clean · Yandex Dawn cache<br>[2551](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2551) safe_clean · Yandex GPU cache<br>[2569](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2569) safe_clean · Opera cache<br>[2572](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2572) safe_clean · Vivaldi cache<br>[2575](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2575) safe_clean · Vivaldi code cache<br>[2576](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2576) safe_clean · Vivaldi GPU cache<br>[2577](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2577) safe_clean · Vivaldi Dawn cache<br>[2578](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2578) safe_clean · Vivaldi GR shader cache<br>[2579](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2579) safe_clean · Vivaldi Graphite Dawn cache<br>[2580](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2580) safe_clean · Vivaldi shader cache<br>[2581](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2581) safe_clean · Vivaldi GR shader cache<br>[2582](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2582) safe_clean · Vivaldi Dawn cache<br>[2583](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2583) safe_clean · Vivaldi crash reports<br>[2591](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2591) safe_clean · Comet cache<br>[2592](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2592) safe_clean · Orion cache<br>[2593](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2593) safe_clean · Zen cache<br>[2600](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2600) safe_clean · QQ Browser cache<br>[2602](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2602) safe_clean · QQ Browser code cache<br>[2603](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2603) safe_clean · QQ Browser GPU cache<br>[2604](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2604) safe_clean · QQ Browser shader cache<br>[2605](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2605) safe_clean · QQ Browser GR shader cache<br>[2606](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2606) safe_clean · QQ Browser Dawn cache<br>[2607](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2607) safe_clean · QQ Browser component cache<br>[2608](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2608) safe_clean · QQ Browser crash reports<br>[2616](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2616) safe_clean · BrowserOS HTTP cache<br>[2617](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2617) safe_clean · BrowserOS code cache<br>[2618](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2618) safe_clean · BrowserOS GPU cache<br>[2619](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2619) safe_clean · BrowserOS Dawn Graphite cache<br>[2620](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2620) safe_clean · BrowserOS Dawn WebGPU cache<br>[2621](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2621) safe_clean · BrowserOS shader cache<br>[2622](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2622) safe_clean · BrowserOS GR shader cache<br>[2623](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2623) safe_clean · BrowserOS Dawn cache<br>[2624](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2624) safe_clean · BrowserOS GPU persistent cache<br>[2625](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2625) safe_clean · BrowserOS component cache<br>[2626](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2626) safe_clean · BrowserOS crash reports |
| [`_baidu_netdisk_code_cache_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2634) | — |
| [`clean_cloud_storage`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2646) | [2683](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2683) safe_clean · Baidu Netdisk cache<br>[2695](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2695) safe_clean · Alibaba Cloud cache<br>[2696](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2696) safe_clean · Box cache |
| [`clean_office_applications`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2717) | [2723](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2723) safe_clean · Microsoft Word cache<br>[2727](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2727) safe_clean · Microsoft Word container cache<br>[2728](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2728) safe_clean · Microsoft Word temp files<br>[2729](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2729) safe_clean · Microsoft Word container logs<br>[2730](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2730) safe_clean · Microsoft Excel cache<br>[2734](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2734) safe_clean · Microsoft Excel container cache<br>[2735](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2735) safe_clean · Microsoft Excel temp files<br>[2736](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2736) safe_clean · Microsoft Excel container logs<br>[2737](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2737) safe_clean · Microsoft PowerPoint cache<br>[2738](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2738) safe_clean · Microsoft Outlook cache<br>[2739](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2739) safe_clean · Apple iWork cache<br>[2740](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2740) safe_clean · WPS Office cache<br>[2741](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2741) safe_clean · Thunderbird cache<br>[2742](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2742) safe_clean · Apple Mail cache |
| [`clean_utm_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2746) | [2759](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2759) safe_clean · UTM app cache<br>[2760](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2760) safe_clean · UTM sandbox cache<br>[2761](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2761) safe_clean · UTM temporary files |
| [`clean_tart_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2764) | — |
| [`clean_virtualization_tools`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2883) | [2885](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2885) safe_clean · VMware Fusion cache<br>[2886](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2886) safe_clean · Parallels cache<br>[2888](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2888) safe_clean · VirtualBox cache<br>[2889](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2889) safe_clean · Lima download cache<br>[2890](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2890) safe_clean · Vagrant temporary files |
| [`app_support_entry_count_capped`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2896) | — |
| [`app_support_item_size_bytes`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2913) | — |
| [`app_support_dir_has_regenerable_cache_markers`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2950) | — |
| [`clean_application_support_logs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L2970) | [3082](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3082) safe_remove<br>[3137](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3137) safe_remove<br>[3139](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3139) safe_remove<br>[3176](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3176) safe_remove<br>[3228](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3228) safe_remove<br>[3230](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3230) safe_remove |
| [`_cached_device_firmware_delete_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3275) | — |
| [`clean_cached_device_firmware`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3297) | [3366](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3366) safe_remove |
| [`jetbrains_stale_version_dirs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3418) | — |
| [`jetbrains_installed_selectors`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3456) | — |
| [`jetbrains_unused_cache_dirs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3484) | — |
| [`jetbrains_legacy_plugin_dirs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3512) | — |
| [`_mole_toml_quoted_key`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3535) | — |
| [`mole_agent_recorded_project_folders`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3570) | — |
| [`mole_agent_recorded_repositories`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3614) | — |
| [`agent_worktree_containers`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3693) | — |
| [`report_agent_worktree_candidates`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3772) | [3800](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3800) mole_review_row · AI agent worktrees |
| [`docker_df_review_segment`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3824) | — |
| [`_mole_pnpm_review_paths`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3867) | — |
| [`_large_prefetch_queue_rows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3882) | — |
| [`_large_prefetch_run`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L3949) | — |
| [`_large_prefetch_result`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4025) | — |
| [`_large_prefetch_worktree_wait`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4048) | — |
| [`_large_prefetch_worktree_stop`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4059) | — |
| [`check_large_file_candidates`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4068) | — |
| [`_check_large_file_candidates_body`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4111) | [4239](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4239) mole_review_row<br>[4407](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4407) mole_review_row · Docker storage |
| [`clean_apple_silicon_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4570) | [4575](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4575) safe_clean · Rosetta 2 cache<br>[4576](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4576) safe_clean · Rosetta 2 user cache<br>[4577](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/user.sh#L4577) safe_clean · Apple Silicon media service cache |

## [lib/clean/system.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh)

설치본 SHA-256 `59a236eaff34ece19f5b4c3ad3abac87cc25d154bdddd5a5ff090919aaa82727` · 함수 20개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`is_rebuildable_gpu_cache_dir`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L13) | — |
| [`gpu_cache_dir_is_stale`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L34) | — |
| [`software_update_pending_or_unknown`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L62) | — |
| [`show_large_active_powerlog_notice`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L92) | — |
| [`report_system_cleanup_incomplete`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L111) | — |
| [`system_cleanup_budget_reached`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L125) | — |
| [`report_system_cleanup_budget_reached`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L130) | — |
| [`materialize_completed_system_scan`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L139) | — |
| [`macos_installer_candidate_identity`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L154) | — |
| [`macos_installer_process_is_idle`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L164) | — |
| [`macos_installer_is_apple_signed`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L184) | — |
| [`macos_installer_candidate_still_eligible`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L216) | — |
| [`_materialize_idleassetsd_temp_dirs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L273) | — |
| [`clean_deep_system`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L281) | [296](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L296) safe_sudo_find_delete<br>[314](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L314) safe_sudo_find_delete<br>[344](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L344) safe_sudo_find_delete<br>[369](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L369) safe_sudo_find_delete<br>[409](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L409) safe_sudo_find_delete<br>[430](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L430) safe_sudo_find_delete · adobegc.log<br>[566](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L566) safe_sudo_remove<br>[642](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L642) safe_sudo_remove<br>[716](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L716) safe_sudo_remove<br>[781](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L781) safe_sudo_find_delete · 60m<br>[822](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L822) safe_sudo_find_delete<br>[841](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L841) safe_sudo_find_delete<br>[870](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L870) safe_sudo_find_delete<br>[931](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L931) safe_sudo_find_delete · 30 |
| [`time_machine_candidate_identity`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L969) | — |
| [`time_machine_candidate_still_eligible`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L981) | — |
| [`time_machine_volume_fs_type`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L1030) | — |
| [`clean_time_machine_failed_backups`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L1048) | — |
| [`tm_is_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L1473) | — |
| [`clean_local_snapshots`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/system.sh#L1498) | — |

## [lib/clean/dev.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh)

설치본 SHA-256 `148d3d0007938112fd1bd9719afd6a291db4aad971f55a52da00ea278fe686aa` · 함수 201개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`owner_cache_root_is_safe`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L8) | — |
| [`_owner_cache_size_kb`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L38) | — |
| [`_owner_clean_budget_sec`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L59) | — |
| [`clean_tool_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L82) | — |
| [`clean_corepack_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L190) | [212](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L212) clean_tool_cache · Corepack cache<br>[222](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L222) safe_clean |
| [`uv_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L226) | — |
| [`bun_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L230) | — |
| [`_dev_safe_clean_owner_absent_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L237) | — |
| [`clean_uv_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L247) | [259](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L259) clean_tool_cache |
| [`github_cli_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L267) | — |
| [`_run_github_cli_clear_cache_bound`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L271) | — |
| [`clean_github_cli_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L304) | [356](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L356) clean_tool_cache · GitHub CLI cache |
| [`_owner_json_path_list`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L429) | — |
| [`conda_cache_whitelisted`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L446) | — |
| [`clean_conda_metadata_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L457) | [494](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L494) clean_tool_cache |
| [`micromamba_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L506) | — |
| [`_micromamba_binary`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L516) | — |
| [`_micromamba_clean_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L530) | — |
| [`clean_micromamba_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L542) | [594](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L594) clean_tool_cache |
| [`gradle_daemon_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L600) | — |
| [`pnpm_process_blocks_prune`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L609) | — |
| [`is_safe_pnpm_store_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L629) | — |
| [`list_installed_pnpm_binaries`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L647) | — |
| [`clean_pnpm_stores`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L694) | [750](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L750) clean_tool_cache · pnpm cache |
| [`_bun_pm_project_dir`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L768) | — |
| [`_bun_pm_cache_rm`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L776) | — |
| [`clean_bun_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L784) | [809](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L809) clean_tool_cache · bun cache |
| [`clean_dev_npm`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L828) | [840](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L840) clean_tool_cache · npm cache<br>[855](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L855) safe_clean<br>[871](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L871) safe_clean<br>[878](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L878) safe_clean<br>[883](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L883) safe_clean · tnpm cache directory<br>[884](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L884) safe_clean · tnpm logs<br>[888](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L888) safe_clean · Yarn v1 cache |
| [`guarded_dev_cache_root_physical_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L893) | — |
| [`guarded_dev_cache_cleanup_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L931) | — |
| [`clean_guarded_dev_cache_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L977) | — |
| [`pyinstaller_build_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1039) | — |
| [`clean_pyinstaller_bincache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1046) | — |
| [`clang_module_cache_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1069) | — |
| [`clean_clang_module_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1081) | — |
| [`clean_dev_python`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1115) | [1122](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1122) clean_tool_cache · pip cache<br>[1125](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1125) safe_clean · pyenv cache<br>[1126](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1126) safe_clean · Poetry cache<br>[1134](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1134) safe_clean · Poetry artifacts cache<br>[1135](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1135) safe_clean · Poetry package cache<br>[1138](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1138) safe_clean · PDM cache<br>[1141](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1141) safe_clean · Ruff cache<br>[1142](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1142) safe_clean · MyPy cache<br>[1143](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1143) safe_clean · Pytest cache |
| [`go_cache_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1155) | — |
| [`go_cache_root_physical_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1169) | — |
| [`_run_go_cache_clean_bound`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1196) | — |
| [`clean_go_cache_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1257) | [1290](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1290) clean_tool_cache |
| [`clean_dev_go`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1409) | — |
| [`get_mise_cache_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1443) | — |
| [`clean_dev_mise`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1464) | [1472](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1472) clean_tool_cache · mise cache<br>[1485](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1485) safe_clean |
| [`_mole_validate_custom_tool_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1492) | — |
| [`resolve_tool_home`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1589) | — |
| [`rust_build_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1603) | — |
| [`rustup_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1617) | — |
| [`rustup_downloads_cleanup_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1629) | — |
| [`rust_cache_root_physical_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1660) | — |
| [`rust_cache_cleanup_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1680) | — |
| [`clean_rust_dependency_cache_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1712) | — |
| [`clean_instruments_unsaved_traces`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1743) | — |
| [`_instruments_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1778) | — |
| [`clean_dev_rust`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1795) | — |
| [`clean_dev_ruby`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1860) | [1861](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1861) safe_clean · rbenv download cache<br>[1862](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1862) safe_clean · gem spec cache<br>[1863](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1863) safe_clean · gem package cache<br>[1864](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1864) safe_clean · Ruby Bundler cache |
| [`clean_dev_perl`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1867) | [1870](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1870) safe_clean · CPAN build artifacts |
| [`_version_dirs_besides`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1876) | — |
| [`check_multiple_versions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1894) | [1913](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1913) mole_review_row |
| [`check_rust_toolchains`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1918) | — |
| [`find_orbstack_data_dir`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1940) | — |
| [`_docker_prune_reclaimed_bytes`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1953) | — |
| [`clean_docker_unused_data`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L1980) | — |
| [`clean_dev_docker`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2089) | [2109](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2109) safe_clean · Docker BuildX cache |
| [`clean_dev_nix`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2116) | [2118](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2118) clean_tool_cache · Nix store garbage |
| [`clean_dev_cloud`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2125) | [2127](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2127) safe_clean · Kubernetes cache<br>[2128](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2128) safe_clean · Container storage temp<br>[2129](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2129) safe_clean · Google Cloud logs<br>[2130](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2130) safe_clean · Azure CLI logs |
| [`typescript_cache_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2136) | — |
| [`clean_dev_typescript`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2153) | — |
| [`clean_dev_frontend`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2175) | [2177](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2177) safe_clean · Electron cache<br>[2178](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2178) safe_clean · node-gyp cache<br>[2179](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2179) safe_clean · node-gyp build cache<br>[2180](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2180) safe_clean · Turbo cache<br>[2181](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2181) safe_clean · Vite cache<br>[2182](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2182) safe_clean · Vite global cache<br>[2183](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2183) safe_clean · Webpack cache<br>[2184](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2184) safe_clean · Parcel cache<br>[2185](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2185) safe_clean · ESLint cache<br>[2186](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2186) safe_clean · Prettier cache |
| [`check_android_ndk`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2189) | — |
| [`_xcode_ensure_sudo_session`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2198) | — |
| [`clean_xcode_documentation_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2207) | [2338](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2338) safe_sudo_remove |
| [`_coresimulator_cache_process_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2387) | — |
| [`_coresimulator_booted_device_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2420) | — |
| [`_probe_simulator_activity`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2457) | — |
| [`_coresimulator_activity_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2472) | — |
| [`_xcode_xctest_devices_process_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2476) | — |
| [`_xcode_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2515) | — |
| [`_coresimulator_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2519) | — |
| [`_xctest_devices_activity_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2523) | — |
| [`_xctest_devices_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2527) | — |
| [`_dev_clean_service_worker_process_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2531) | — |
| [`_xcode_safe_clean_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2556) | [2562](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2562) safe_clean_guarded<br>[2574](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2574) safe_clean<br>[2579](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2579) safe_clean_guarded |
| [`clean_xcode_xctest_devices`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2594) | — |
| [`clean_xcode_system_coresimulator_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2651) | [2794](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2794) safe_sudo_remove |
| [`clean_xcode_device_support`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L2841) | [3062](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3062) safe_remove · true |
| [`_sim_runtime_size_kb`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3148) | — |
| [`_simctl_developer_dir_is_usable`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3179) | — |
| [`_simctl_first_launch_complete`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3196) | — |
| [`_simctl_accept_developer_dir`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3204) | — |
| [`_resolve_simctl_developer_dir`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3221) | — |
| [`_run_simctl`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3303) | — |
| [`_simctl_debug_excerpt`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3312) | — |
| [`_debug_simctl_probe_stderr`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3331) | — |
| [`_simctl_orphan_runtime_rows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3371) | — |
| [`check_orphaned_simulator_runtimes`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3438) | — |
| [`clean_dev_mobile`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3480) | [3744](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3744) safe_clean · Android Studio cache<br>[3747](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3747) safe_clean · Android build cache<br>[3748](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3748) safe_clean · Android SDK cache<br>[3754](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3754) safe_clean · Swift package manager cache<br>[3755](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3755) safe_clean · Swift package manager library cache<br>[3757](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3757) safe_clean · Expo Go cache<br>[3758](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3758) safe_clean · Expo Android APK cache<br>[3759](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3759) safe_clean · Expo iOS simulator app cache<br>[3760](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3760) safe_clean · Expo native modules cache<br>[3761](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3761) safe_clean · Expo schema cache<br>[3762](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3762) safe_clean · Expo template cache<br>[3763](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3763) safe_clean · Expo versions cache |
| [`clean_dev_jvm`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3767) | — |
| [`clean_dev_jetbrains_toolbox`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3892) | [3987](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3987) safe_clean · JetBrains Toolbox old IDE version |
| [`clean_dev_jetbrains_logs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L3999) | [4000](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4000) safe_clean · JetBrains IDE logs |
| [`_versioned_agent_scan_deadline`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4013) | — |
| [`_materialize_versioned_agent_entries`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4025) | — |
| [`_versioned_agent_entry_mtime`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4042) | — |
| [`_plan_versioned_agent_cleanup_targets`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4049) | — |
| [`_resolve_versioned_agent_active_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4145) | — |
| [`_versioned_agent_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4218) | — |
| [`_report_versioned_agent_guard_stop`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4315) | — |
| [`clean_versioned_agent_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4321) | [4349](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4349) safe_clean_guarded<br>[4351](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4351) safe_clean_guarded<br>[4375](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4375) safe_clean |
| [`count_versioned_agent_entries`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4380) | — |
| [`claude_desktop_sdk_version_is_safe`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4413) | — |
| [`claude_desktop_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4424) | — |
| [`claude_desktop_sdk_version`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4430) | — |
| [`_claude_desktop_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4450) | — |
| [`_claude_desktop_safe_clean_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4517) | [4522](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4522) safe_clean_guarded<br>[4542](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4542) safe_clean<br>[4548](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4548) safe_clean_guarded |
| [`_deny_versioned_agent_delete`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4561) | — |
| [`clean_claude_desktop_bundled_versions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4565) | [4655](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4655) safe_clean_guarded<br>[4656](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4656) safe_clean_guarded<br>[4661](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4661) safe_clean |
| [`_automation_browser_process_records`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4729) | — |
| [`_automation_browser_process_matches_record`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4747) | — |
| [`clean_dev_automation_browsers`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4764) | [4860](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4860) safe_clean · Leaked browser profiles |
| [`_orphan_dev_server_records`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4887) | — |
| [`_orphan_dev_server_cwds`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4911) | — |
| [`_orphan_dev_server_unescape_lsof_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4921) | — |
| [`_orphan_dev_server_has_caret_escape`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L4986) | — |
| [`_orphan_dev_server_cwd_reason`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5005) | — |
| [`clean_dev_orphan_servers`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5059) | [5154](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5154) mole_review_row ·    |
| [`clean_dev_ai_agents`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5162) | — |
| [`dart_analysis_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5211) | — |
| [`clean_dart_analysis_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5225) | — |
| [`nuget_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5250) | — |
| [`_nuget_cache_ancestors_safe`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5256) | — |
| [`_nuget_cache_guard_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5261) | — |
| [`clean_nuget_http_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5289) | — |
| [`arduino_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5309) | — |
| [`_arduino_staging_ancestors_safe`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5320) | — |
| [`_arduino_staging_guard_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5325) | — |
| [`clean_arduino_staging_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5348) | — |
| [`clean_dev_other_langs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5360) | [5361](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5361) safe_clean · PHP Composer cache (legacy)<br>[5362](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5362) safe_clean · PHP Composer cache<br>[5371](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5371) safe_clean · Bazel cache<br>[5372](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5372) safe_clean · Zig cache |
| [`clean_dev_cicd`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5380) | [5381](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5381) safe_clean · Terraform cache<br>[5382](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5382) safe_clean · Grafana cache<br>[5385](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5385) safe_clean · Jenkins workspace cache<br>[5386](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5386) safe_clean · GitLab Runner cache<br>[5387](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5387) safe_clean · GitHub Actions cache<br>[5388](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5388) safe_clean · CircleCI cache<br>[5391](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5391) safe_clean · SonarQube cache |
| [`clean_dev_database`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5394) | [5395](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5395) safe_clean · Sequel Ace cache<br>[5396](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5396) safe_clean · Sequel Pro cache<br>[5397](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5397) safe_clean · Redis Desktop Manager cache<br>[5398](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5398) safe_clean · Navicat cache<br>[5399](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5399) safe_clean · DBeaver cache<br>[5400](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5400) safe_clean · Redis Insight cache |
| [`postman_desktop_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5402) | — |
| [`postman_partition_cache_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5410) | — |
| [`clean_postman_partition_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5442) | — |
| [`clean_dev_api_tools`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5500) | [5501](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5501) safe_clean · Postman cache<br>[5503](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5503) safe_clean · Insomnia cache<br>[5504](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5504) safe_clean · TablePlus cache<br>[5505](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5505) safe_clean · Paw API cache<br>[5506](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5506) safe_clean · Charles Proxy cache<br>[5507](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5507) safe_clean · Proxyman cache |
| [`codex_desktop_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5510) | — |
| [`codex_runtime_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5530) | — |
| [`_codex_desktop_cache_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5545) | — |
| [`_codex_desktop_safe_clean_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5549) | [5554](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5554) safe_clean_guarded<br>[5559](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5559) safe_clean<br>[5564](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5564) safe_clean_guarded |
| [`clean_codex_desktop_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5572) | — |
| [`codex_sparkle_updater_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5636) | — |
| [`codex_sparkle_staging_has_open_files`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5642) | — |
| [`codex_staging_physical_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5691) | — |
| [`codex_sparkle_staging_physical_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5738) | — |
| [`_codex_staging_entry_is_still_stale`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5747) | — |
| [`_codex_staging_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5792) | — |
| [`_codex_staging_safe_clean_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5825) | [5832](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5832) safe_clean_guarded<br>[5836](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5836) safe_clean · Codex Desktop stale update staging<br>[5840](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5840) safe_clean_guarded |
| [`_codex_app_build_version`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5852) | — |
| [`_codex_installed_build_version`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5872) | — |
| [`_codex_staged_build_version`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5913) | — |
| [`clean_codex_desktop_staging`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L5931) | — |
| [`_codex_daemon_release_name_ok`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6069) | — |
| [`_codex_daemon_resolve_keep`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6076) | — |
| [`_codex_daemon_lock_acquire`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6107) | — |
| [`_codex_daemon_lock_release`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6124) | — |
| [`_codex_daemon_release_open_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6130) | — |
| [`_codex_daemon_release_delete_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6142) | — |
| [`_clean_codex_daemon_releases_locked`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6178) | [6220](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6220) safe_clean_guarded · Codex daemon old releases |
| [`clean_codex_daemon_releases`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6229) | — |
| [`codex_crashpad_handler_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6291) | — |
| [`clean_codex_crashpad_pending`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6300) | [6400](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6400) safe_remove<br>[6401](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6401) safe_remove |
| [`antigravity_or_gemini_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6423) | — |
| [`chrome_devtools_mcp_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6431) | — |
| [`is_codex_runtime_active`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6435) | — |
| [`is_codex_runtime_stale`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6443) | — |
| [`_codex_runtime_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6462) | — |
| [`_codex_runtime_safe_clean_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6473) | [6479](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6479) safe_clean_guarded<br>[6483](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6483) safe_clean · Codex CLI runtimes<br>[6487](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6487) safe_clean_guarded |
| [`clean_codex_runtimes`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6505) | — |
| [`clean_codex_cli`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6600) | — |
| [`_codex_marketplace_staging_entry_is_still_stale`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6609) | — |
| [`_codex_marketplace_staging_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6634) | — |
| [`_codex_marketplace_staging_safe_clean_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6663) | [6674](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6674) safe_clean_guarded |
| [`clean_codex_marketplace_staging`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6683) | — |
| [`clean_chromium_default_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6812) | [6821](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6821) safe_clean<br>[6822](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6822) safe_clean<br>[6823](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6823) safe_clean<br>[6824](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6824) safe_clean<br>[6825](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6825) safe_clean |
| [`clean_antigravity_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6844) | — |
| [`t3code_desktop_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6892) | — |
| [`clean_t3code_desktop_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6902) | — |
| [`clean_chrome_devtools_mcp_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L6951) | — |
| [`_playwright_mcp_profile_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7020) | — |
| [`playwright_mcp_profiles_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7028) | — |
| [`clean_playwright_mcp_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7048) | — |
| [`agent_browser_chrome_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7129) | — |
| [`_agent_browser_has_chrome`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7133) | — |
| [`_agent_browser_physical_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7143) | — |
| [`_plan_agent_browser_chrome_targets`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7156) | — |
| [`_agent_browser_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7237) | — |
| [`clean_agent_browser_old_chrome`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7256) | [7274](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7274) safe_clean_guarded |
| [`clean_dev_misc`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7295) | [7296](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7296) safe_clean · Unity cache<br>[7297](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7297) safe_clean · MongoDB Compass cache<br>[7298](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7298) safe_clean · GitHub Desktop cache<br>[7299](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7299) safe_clean · Sentry crash reports<br>[7300](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7300) safe_clean · KSCrash reports<br>[7301](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7301) safe_clean · Crashlytics data<br>[7350](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7350) safe_clean · Prisma cache<br>[7352](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7352) safe_clean · OpenCode cache<br>[7376](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7376) safe_find_delete · Cursor Agent logs<br>[7384](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7384) safe_find_delete · Cursor Agent worker logs<br>[7401](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7401) safe_clean · Wondershare installer payload |
| [`clean_dev_shell`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7404) | [7417](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7417) safe_clean · Oh My Zsh cache<br>[7419](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7419) safe_clean · pre-commit cache |
| [`clean_dev_network`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7422) | [7423](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7423) safe_clean · curl cache<br>[7424](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7424) safe_clean · wget cache<br>[7425](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7425) safe_clean · macOS curl cache<br>[7426](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7426) safe_clean · macOS wget cache |
| [`clean_dev_elixir`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7430) | [7431](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7431) safe_clean · Hex cache |
| [`clean_dev_ocaml`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7438) | [7439](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7439) safe_clean · Opam cache |
| [`_run_developer_cleanup_step`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7442) | — |
| [`clean_developer_tools`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7476) | [7480](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7480) _run_developer_cleanup_step · clean_dev_npm<br>[7481](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7481) _run_developer_cleanup_step · clean_dev_python<br>[7482](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7482) _run_developer_cleanup_step · clean_dev_go<br>[7483](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7483) _run_developer_cleanup_step · clean_dev_mise<br>[7484](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7484) _run_developer_cleanup_step · clean_dev_rust<br>[7485](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7485) _run_developer_cleanup_step · check_rust_toolchains<br>[7486](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7486) _run_developer_cleanup_step · clean_dev_ruby<br>[7487](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7487) _run_developer_cleanup_step · clean_dev_perl<br>[7488](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7488) _run_developer_cleanup_step · clean_dev_docker<br>[7489](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7489) _run_developer_cleanup_step · clean_dev_cloud<br>[7490](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7490) _run_developer_cleanup_step · clean_dev_nix<br>[7491](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7491) _run_developer_cleanup_step · clean_dev_shell<br>[7492](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7492) _run_developer_cleanup_step · clean_dev_frontend<br>[7493](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7493) _run_developer_cleanup_step · clean_project_caches<br>[7494](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7494) _run_developer_cleanup_step · clean_dev_mobile<br>[7495](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7495) _run_developer_cleanup_step · clean_dev_jvm<br>[7496](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7496) _run_developer_cleanup_step · clean_dev_jetbrains_toolbox<br>[7497](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7497) _run_developer_cleanup_step · clean_dev_jetbrains_logs<br>[7498](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7498) _run_developer_cleanup_step · clean_dev_ai_agents<br>[7499](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7499) _run_developer_cleanup_step · clean_dev_automation_browsers<br>[7500](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7500) _run_developer_cleanup_step · clean_dev_orphan_servers<br>[7501](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7501) _run_developer_cleanup_step · clean_dev_other_langs<br>[7502](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7502) _run_developer_cleanup_step · clean_dev_cicd<br>[7503](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7503) _run_developer_cleanup_step · clean_dev_database<br>[7504](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7504) _run_developer_cleanup_step · clean_dev_api_tools<br>[7505](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7505) _run_developer_cleanup_step · clean_dev_network<br>[7506](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7506) _run_developer_cleanup_step · clean_dev_misc<br>[7507](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7507) _run_developer_cleanup_step · clean_dev_elixir<br>[7508](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7508) _run_developer_cleanup_step · clean_dev_ocaml<br>[7511](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7511) _run_developer_cleanup_step · clean_xcode_tools<br>[7512](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7512) _run_developer_cleanup_step · clean_instruments_unsaved_traces<br>[7513](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7513) _run_developer_cleanup_step · clean_code_editors<br>[7518](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7518) _run_developer_cleanup_step · safe_clean<br>[7519](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7519) safe_clean · Homebrew cache<br>[7525](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7525) _run_developer_cleanup_step · clean_homebrew<br>[7527](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/dev.sh#L7527) _run_developer_cleanup_step · clean_homebrew_service_logs |

## [lib/clean/app_caches.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh)

설치본 SHA-256 `ea4f85dcec4c86d6b6a2320b350411ccf832f8cb9adbb3926a4dabd6a4dd1dc1` · 함수 84개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`_xcode_cleanup_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L5) | — |
| [`_simulator_cleanup_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L9) | — |
| [`_xcode_cleanup_skip_reason`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L23) | — |
| [`_app_cache_cleanup_directories_exist`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L31) | — |
| [`_xcode_app_cache_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L49) | — |
| [`_simulator_app_cache_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L57) | — |
| [`_simulator_device_is_shut_down`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L76) | — |
| [`_simulator_device_leaf_is_eligible`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L122) | — |
| [`_simulator_device_leaf_targets`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L142) | — |
| [`_simulator_device_leaf_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L166) | — |
| [`_defer_app_cache_guard_family`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L178) | — |
| [`_app_cache_safe_clean_guarded`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L186) | [192](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L192) safe_clean_guarded<br>[200](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L200) safe_clean<br>[205](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L205) safe_clean_guarded |
| [`clean_xcode_derived_data`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L215) | [368](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L368) safe_remove · true |
| [`clean_xcode_tools`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L399) | — |
| [`_mole_obsolete_extension_keys`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L555) | — |
| [`clean_editor_obsolete_extensions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L589) | [610](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L610) safe_clean |
| [`_codebuddy_shared_cache_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L616) | — |
| [`clean_code_editors`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L622) | [633](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L633) safe_clean · Sublime Text cache<br>[634](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L634) safe_clean · Zed cache<br>[641](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L641) safe_clean · Zed logs |
| [`feishu_or_lark_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L696) | — |
| [`_feishu_service_worker_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L703) | — |
| [`_feishu_disk_cache_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L710) | — |
| [`clean_feishu_service_worker_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L732) | — |
| [`notion_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L814) | — |
| [`_notion_service_worker_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L820) | — |
| [`clean_notion_service_worker_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L824) | — |
| [`clean_notion_partition_disk_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L873) | — |
| [`wechat_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L943) | — |
| [`wecom_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L950) | — |
| [`_wechat_container_process_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L965) | — |
| [`_wecom_container_process_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L969) | — |
| [`_messaging_container_bind_candidate`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L973) | — |
| [`_wechat_container_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1006) | — |
| [`_wecom_container_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1028) | — |
| [`_clean_messaging_container_roots`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1049) | [1099](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1099) safe_clean_guarded |
| [`clean_wechat_container_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1109) | — |
| [`clean_communication_apps`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1171) | [1180](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1180) safe_clean · Zoom cache<br>[1181](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1181) safe_clean · WeChat cache<br>[1182](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1182) safe_clean · Telegram cache<br>[1184](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1184) safe_clean · Microsoft Teams cache<br>[1185](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1185) safe_clean · WhatsApp cache<br>[1186](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1186) safe_clean · Skype cache<br>[1187](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1187) safe_clean · Tencent Meeting cache<br>[1188](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1188) safe_clean · WeCom cache<br>[1189](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1189) safe_clean · QQ cache<br>[1190](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1190) safe_clean · Feishu cache |
| [`clean_dingtalk`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1212) | [1213](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1213) safe_clean · DingTalk iDingTalk cache<br>[1214](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1214) safe_clean · AliLang security component<br>[1216](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1216) safe_clean · DingTalk logs<br>[1217](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1217) safe_clean · DingTalk holmes logs |
| [`clean_ai_apps`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1221) | [1222](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1222) safe_clean · ChatGPT cache<br>[1223](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1223) safe_clean · Claude desktop cache<br>[1224](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1224) safe_clean · Claude logs<br>[1225](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1225) safe_clean · LM Studio cache |
| [`_adobe_media_cache_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1240) | — |
| [`_adobe_app_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1252) | — |
| [`clean_figma_desktop_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1263) | — |
| [`clean_design_tools`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1301) | [1302](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1302) safe_clean · Sketch cache<br>[1303](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1303) safe_clean · Sketch app cache |
| [`jianying_pro_is_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1318) | — |
| [`clean_jianying_pro_generated_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1341) | [1373](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1373) safe_clean · JianyingPro generated cache |
| [`clean_video_tools`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1376) | [1377](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1377) safe_clean · ScreenFlow cache<br>[1378](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1378) safe_clean · Final Cut Pro cache<br>[1379](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1379) safe_clean · DaVinci Resolve cache<br>[1380](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1380) safe_clean · DaVinci Resolve CacheClip<br>[1381](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1381) safe_clean · Premiere Pro cache |
| [`autodesk_cache_process_state`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1390) | — |
| [`_autodesk_cache_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1406) | — |
| [`_autodesk_fusion_trusted_production_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1428) | — |
| [`_autodesk_fusion_version_dir_version`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1441) | — |
| [`_autodesk_fusion_version_is_older`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1504) | — |
| [`_autodesk_fusion_resolve_current_dir`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1535) | — |
| [`_autodesk_fusion_resolve_current_version`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1589) | — |
| [`_autodesk_fusion_materialize_version_dirs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1622) | — |
| [`_autodesk_fusion_plan_old_versions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1643) | — |
| [`_autodesk_fusion_guard_current_is_unchanged`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1710) | — |
| [`_autodesk_fusion_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1729) | — |
| [`clean_autodesk_fusion_old_bundles`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1807) | [1937](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1937) safe_remove |
| [`clean_3d_tools`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1994) | [1995](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1995) safe_clean · Blender cache<br>[1996](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L1996) safe_clean · Cinema 4D cache<br>[2027](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2027) safe_clean · SketchUp cache |
| [`futu_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2042) | — |
| [`_futu_update_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2048) | — |
| [`clean_futu_update_downloads`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2052) | [2068](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2068) safe_clean_guarded |
| [`clean_productivity_apps`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2076) | [2077](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2077) safe_clean · MiaoYan cache<br>[2078](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2078) safe_clean · Klee cache<br>[2079](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2079) safe_clean · Klee desktop cache<br>[2080](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2080) safe_clean · Ora browser cache<br>[2081](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2081) safe_clean · Filo cache<br>[2082](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2082) safe_clean · Flomo cache<br>[2083](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2083) safe_clean · Quark video cache<br>[2084](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2084) safe_clean · NetNewsWire cache<br>[2085](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2085) safe_clean · MindNode cache<br>[2086](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2086) safe_clean · Kaku cache<br>[2087](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2087) safe_clean · Spacedrive thumbnail cache<br>[2088](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2088) safe_clean · Folo cache |
| [`clean_media_players`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2092) | [2095](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2095) safe_clean · Apple Music cache<br>[2096](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2096) safe_clean · Apple Podcasts cache<br>[2098](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2098) safe_clean · Podcasts streamed media<br>[2099](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2099) safe_clean · Podcasts artwork cache<br>[2100](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2100) safe_clean · Podcasts image cache<br>[2101](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2101) safe_clean · Podcasts download temp<br>[2102](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2102) safe_clean · Apple TV cache<br>[2103](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2103) safe_clean · Plex cache<br>[2104](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2104) safe_clean · NetEase Music cache<br>[2105](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2105) safe_clean · QQ Music cache<br>[2106](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2106) safe_clean · QQ Music Mac cache<br>[2110](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2110) safe_clean<br>[2111](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2111) safe_clean<br>[2112](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2112) safe_clean<br>[2113](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2113) safe_clean<br>[2115](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2115) safe_clean · QQ Music container cache<br>[2116](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2116) safe_clean · Kugou Music cache<br>[2117](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2117) safe_clean · Kuwo Music cache |
| [`clean_video_players`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2120) | [2121](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2121) safe_clean · IINA cache<br>[2122](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2122) safe_clean · VLC cache<br>[2123](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2123) safe_clean · MPV cache<br>[2124](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2124) safe_clean · iQIYI cache<br>[2125](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2125) safe_clean · Tencent Video cache<br>[2129](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2129) safe_clean<br>[2130](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2130) safe_clean<br>[2131](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2131) safe_clean<br>[2133](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2133) safe_clean · Bilibili cache<br>[2134](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2134) safe_clean · Douyu cache<br>[2135](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2135) safe_clean · Huya cache<br>[2136](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2136) safe_clean · SenPlayer video cache<br>[2137](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2137) safe_clean · Stremio cache<br>[2139](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2139) safe_clean · Stremio server cache |
| [`clean_download_managers`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2143) | [2144](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2144) safe_clean · Aria2 cache<br>[2145](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2145) safe_clean · Transmission cache<br>[2146](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2146) safe_clean · qBittorrent cache<br>[2147](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2147) safe_clean · Downie cache<br>[2148](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2148) safe_clean · Folx cache<br>[2149](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2149) safe_clean · Pacifist cache |
| [`clean_neatdm_stale_segments`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2156) | [2193](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2193) safe_remove |
| [`clean_gaming_platforms`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2218) | [2219](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2219) safe_clean · Steam cache<br>[2221](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2221) safe_clean · Steam web cache<br>[2222](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2222) safe_clean · Steam app cache<br>[2223](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2223) safe_clean · Steam depot cache<br>[2224](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2224) safe_clean · Steam shader cache<br>[2225](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2225) safe_clean · Steam logs<br>[2227](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2227) safe_clean · Epic Games cache<br>[2228](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2228) safe_clean · Battle.net cache<br>[2230](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2230) safe_clean · Battle.net app cache<br>[2232](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2232) safe_clean · EA Origin cache<br>[2233](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2233) safe_clean · GOG Galaxy cache<br>[2234](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2234) safe_clean · Riot Games cache<br>[2236](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2236) safe_clean · Minecraft logs<br>[2237](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2237) safe_clean · Minecraft crash reports<br>[2238](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2238) safe_clean · Minecraft web cache<br>[2239](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2239) safe_clean · Minecraft web cache 2<br>[2242](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2242) safe_clean · Lunar Client game cache<br>[2243](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2243) safe_clean · Lunar Client launcher cache<br>[2244](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2244) safe_clean · Lunar Client logs<br>[2245](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2245) safe_clean · Lunar Client offline logs<br>[2246](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2246) safe_clean · Lunar Client offline file logs<br>[2248](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2248) safe_clean · PCSX2 cache<br>[2250](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2250) safe_clean · PCSX2 shader cache<br>[2251](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2251) safe_clean · PCSX2 logs<br>[2254](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2254) safe_clean · RPCS3 cache<br>[2255](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2255) safe_clean · RPCS3 logs |
| [`clean_translation_apps`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2259) | [2260](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2260) safe_clean · Youdao Dictionary cache<br>[2261](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2261) safe_clean · Eudict cache<br>[2262](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2262) safe_clean · Bob Translation cache |
| [`clean_screenshot_tools`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2265) | [2266](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2266) safe_clean · CleanShot cache<br>[2267](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2267) safe_clean · Camo cache<br>[2268](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2268) safe_clean · Xnip cache |
| [`clean_email_clients`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2271) | [2272](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2272) safe_clean · Spark cache<br>[2273](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2273) safe_clean · Airmail cache |
| [`clean_task_apps`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2276) | [2277](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2277) safe_clean · Todoist cache<br>[2278](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2278) safe_clean · Any.do cache |
| [`clean_shell_utils`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2281) | [2282](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2282) safe_clean · Zsh completion cache<br>[2283](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2283) safe_clean · less history<br>[2284](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2284) safe_clean · Vim temporary files<br>[2285](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2285) safe_clean · Cacher logs<br>[2286](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2286) safe_clean · Kite logs<br>[2287](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2287) safe_clean · Warp cache<br>[2288](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2288) safe_clean · Warp log<br>[2289](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2289) safe_clean · Warp Sentry crash reports<br>[2290](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2290) safe_clean · Ghostty cache |
| [`clean_system_utils`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2293) | [2294](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2294) safe_clean · Input Source Pro cache<br>[2295](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2295) safe_clean · WakaTime cache<br>[2297](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2297) safe_clean · WeType image cache<br>[2298](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2298) safe_clean · WeType dict update cache<br>[2311](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2311) safe_clean · Stash cache |
| [`obsidian_running`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2322) | — |
| [`_obsidian_service_worker_delete_guard_allows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2328) | — |
| [`_obsidian_resolve_support_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2332) | — |
| [`clean_obsidian_service_worker_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2345) | — |
| [`clean_obsidian_electron_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2396) | — |
| [`clean_note_apps`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2423) | [2424](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2424) safe_clean · Notion cache<br>[2425](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2425) safe_clean · Obsidian cache<br>[2432](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2432) safe_clean · Logseq cache<br>[2433](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2433) safe_clean · Bear cache<br>[2434](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2434) safe_clean · Evernote cache<br>[2435](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2435) safe_clean · Yinxiang Note cache |
| [`clean_launcher_apps`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2438) | [2439](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2439) safe_clean · Alfred cache<br>[2440](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2440) safe_clean · The Unarchiver cache |
| [`clean_remote_desktop`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2443) | [2444](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2444) safe_clean · TeamViewer cache<br>[2445](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2445) safe_clean · AnyDesk cache<br>[2446](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2446) safe_clean · ToDesk cache<br>[2447](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2447) safe_clean · Sunlogin cache |
| [`_mole_collect_stale_regular_files`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2453) | — |
| [`clean_update_package_leftovers`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2482) | [2487](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2487) _mole_collect_stale_regular_files<br>[2490](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2490) _mole_collect_stale_regular_files<br>[2493](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2493) safe_clean · Update package leftovers |
| [`clean_user_gui_applications`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/app_caches.sh#L2497) | — |

## [lib/clean/apps.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh)

설치본 SHA-256 `4cd80781f988d9fbc9b8f5e0ea07b28bc840dae385c521b246b2ec6ff08db513` · 함수 31개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`clean_ds_store_tree`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L10) | [80](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L80) safe_remove |
| [`publish_installed_apps_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L119) | — |
| [`_mole_launch_agent_plist_strings`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L162) | — |
| [`_mole_launch_agent_is_interpreter`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L188) | — |
| [`_mole_launch_agent_takes_value`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L197) | — |
| [`_mole_launch_agent_flag_known`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L226) | — |
| [`_mole_launch_agent_target`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L270) | — |
| [`_mole_launch_agent_fold_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L347) | — |
| [`_mole_launch_agent_mount_config_files`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L362) | — |
| [`_mole_launch_agent_read_mount_file`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L369) | — |
| [`_mole_launch_agent_load_mount_points`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L403) | — |
| [`_mole_launch_agent_path_provably_missing`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L420) | — |
| [`_mole_launch_agent_job_can_run`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L489) | — |
| [`scan_installed_apps`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L524) | — |
| [`_mdfind_cache_check`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L837) | — |
| [`_mdfind_cache_store`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L849) | — |
| [`is_bundle_orphaned`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L862) | — |
| [`_orphan_path_is_stale`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L940) | — |
| [`is_claude_vm_bundle_orphaned`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L964) | — |
| [`orphan_cleanup_candidate_identity`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1007) | — |
| [`orphan_cleanup_candidate_snapshot`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1017) | — |
| [`orphan_cleanup_candidate_still_eligible`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1043) | — |
| [`clean_orphaned_app_data`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1084) | [1188](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1188) safe_clean_guarded<br>[1300](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1300) safe_clean_guarded |
| [`_privileged_helper_root_exists`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1333) | — |
| [`_privileged_helper_is_developer_id_signed`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1343) | — |
| [`_privileged_helper_bundle_id_from_binary`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1360) | — |
| [`_orphan_service_vendor_protected`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1400) | — |
| [`clean_orphaned_system_services`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L1426) | [2524](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L2524) safe_sudo_remove |
| [`_container_stub_app_exists`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L2588) | — |
| [`_remove_verified_container_stub`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L2634) | — |
| [`clean_orphaned_container_stubs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/apps.sh#L2665) | — |

## [lib/clean/caches.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh)

설치본 SHA-256 `d7b205c5d28f360a771017f6c9ac3cc20030fa9fbf5ecbe35fea467814a124f7` · 함수 31개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`sweep_legacy_analyzer_cache_now`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L22) | — |
| [`start_legacy_analyzer_cache_sweep`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L29) | — |
| [`check_tcc_permissions`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L39) | — |
| [`clean_service_worker_cache`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L80) | [230](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L230) safe_remove |
| [`project_cache_has_indicators`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L274) | — |
| [`discover_project_cache_roots`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L297) | — |
| [`pycache_has_bytecode`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L423) | — |
| [`_process_project_cache_scan_file`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L440) | — |
| [`project_cache_root_is_walkable`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L467) | — |
| [`_project_cache_prune_expression`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L484) | — |
| [`scan_project_cache_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L504) | — |
| [`scan_project_cache_root_with_fallback`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L592) | — |
| [`project_cache_group_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L678) | — |
| [`_project_cache_path_is_ascii`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L708) | — |
| [`_project_cache_list_next_children`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L715) | — |
| [`project_cache_build_git_index`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L749) | — |
| [`project_cache_git_status`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L902) | — |
| [`_project_cache_holds_nested_repo`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L921) | — |
| [`project_cache_has_tracked_files`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L939) | — |
| [`_project_cache_final_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L962) | — |
| [`clean_project_cache_target`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1007) | [1029](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1029) safe_clean<br>[1031](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1031) safe_clean_guarded<br>[1045](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1045) safe_remove |
| [`flush_python_group_if_needed`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1051) | — |
| [`process_project_cache_matches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1065) | — |
| [`_process_project_cache_matches_indexed`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1094) | — |
| [`clean_python_bytecode_cache_group`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1159) | [1220](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1220) safe_remove |
| [`clean_project_caches`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1274) | — |
| [`start_project_cache_prefetch`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1333) | — |
| [`_wait_project_cache_prefetch`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1380) | — |
| [`stop_project_cache_prefetch`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1396) | — |
| [`scan_project_cache_roots`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1419) | — |
| [`collect_project_cache_scans`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/caches.sh#L1563) | — |

## [lib/clean/hints.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh)

설치본 SHA-256 `b90df4d9b7fdd2676cf41d9a490c14858d60392e9e8c568b432d92c402c881a2` · 함수 15개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`hint_get_path_size_kb_with_timeout`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L15) | — |
| [`hint_find_local_dirs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L42) | — |
| [`hint_is_local_dir`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L56) | — |
| [`hint_collect_child_dirs_with_timeout`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L64) | — |
| [`hint_extract_launch_agent_program_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L76) | — |
| [`hint_launch_agent_has_mach_services`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L93) | — |
| [`hint_extract_launch_agent_associated_bundle`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L99) | — |
| [`hint_is_app_scoped_launch_target`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L119) | — |
| [`hint_is_system_binary`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L137) | — |
| [`hint_launch_agent_bundle_exists`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L150) | — |
| [`record_project_artifact_hint`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L161) | — |
| [`hint_record_project_dir_artifacts`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L193) | — |
| [`probe_project_artifact_hints`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L222) | — |
| [`show_project_artifact_hint_notice`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L429) | — |
| [`show_user_launch_agent_hint_notice`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/hints.sh#L501) | — |

## [lib/clean/purge_shared.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh)

설치본 SHA-256 `bde6d46695e87ba7e2a5ad13c057b8c2df69f5abe16a4df6112961833f11ba98` · 함수 15개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`mole_purge_timeout_budget_seconds`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L131) | — |
| [`mole_purge_is_cloud_synced_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L154) | — |
| [`mole_purge_is_project_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L168) | — |
| [`mole_find_git_repo_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L190) | — |
| [`mole_git_repo_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L203) | — |
| [`mole_git_selected_developer_dir`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L217) | — |
| [`mole_git_ls_files`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L234) | — |
| [`mole_git_path_spec`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L270) | — |
| [`mole_path_has_git_tracked_files`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L283) | — |
| [`mole_dir_has_cachedir_tag`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L305) | — |
| [`mole_cachedir_tag_proves_build_output`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L320) | — |
| [`mole_purge_quick_hint_target_names`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L334) | — |
| [`mole_purge_resolve_path_case`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L364) | — |
| [`mole_find_knows_dataless`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L376) | — |
| [`mole_purge_read_paths_config`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/purge_shared.sh#L394) | — |

## [lib/clean/brew.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh)

설치본 SHA-256 `5e42aa2af5e6920d81ba9747616f296f5a43443d994f834955e5ff732f5d9c17` · 함수 19개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`brew_autoremove_preview_has_items`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L11) | — |
| [`show_brew_autoremove_preview`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L20) | — |
| [`run_brew_cleanup_preview`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L44) | — |
| [`show_brew_cleanup_preview`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L57) | — |
| [`brew_cleanup_size_kb`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L102) | — |
| [`brew_cleanup_ran_recently`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L116) | — |
| [`run_brew_autoremove_preview`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L134) | — |
| [`brew_cleanup_resolve_existing_path`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L144) | — |
| [`run_homebrew_link_restore_as_invoking_user`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L167) | — |
| [`restore_homebrew_link`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L171) | — |
| [`snapshot_homebrew_active_links`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L190) | — |
| [`restore_homebrew_active_links`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L240) | — |
| [`clean_homebrew`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L312) | — |
| [`brew_service_log_name_is_log`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L477) | — |
| [`brew_service_log_root`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L487) | — |
| [`brew_service_log_is_eligible`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L508) | — |
| [`brew_service_logs_open_paths`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L542) | — |
| [`_brew_service_log_delete_guard`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L595) | — |
| [`clean_homebrew_service_logs`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L628) | [690](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/brew.sh#L690) safe_clean_guarded · Homebrew service logs |

## [lib/clean/snapshots.sh](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/snapshots.sh)

설치본 SHA-256 `4248131fd9c3cfd89f756e07288dfeb54ea9fc9497507881920ddaa595edcff8` · 함수 3개

| 함수와 정의 위치 | 주요 호출 위치와 식별 가능한 표시명 |
|---|---|
| [`mole_local_snapshot_rows`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/snapshots.sh#L20) | [53](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/snapshots.sh#L53) mole_review_row · Time Machine local snapshots<br>[56](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/snapshots.sh#L56) mole_review_row · APFS snapshots |
| [`_mole_mount_table`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/snapshots.sh#L63) | — |
| [`mole_network_volume_mounted`](https://github.com/tw93/Mole/blob/V1.77.0/lib/clean/snapshots.sh#L77) | — |
