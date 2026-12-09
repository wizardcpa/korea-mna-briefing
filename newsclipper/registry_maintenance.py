"""Prepare the DART issuer directory and publish credential-free Actions diagnostics."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import http.client
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlencode
from xml.etree import ElementTree
from zipfile import BadZipFile

from newsclipper import official_geography as registry


def directory_status(path: Path, day: date) -> tuple[bool, str]:
    """Daily send path: describe the restored snapshot. Never downloads.

    12/08-12/09: the in-run bulk download timed out twice before each send and
    the pipeline dropped the whole directory. The download now runs in the
    weekly dart-directory-refresh workflow, and an older snapshot stays usable.
    """
    snapshot = registry.load_directory_snapshot(path, day, max_age_days=registry.STALE_DIRECTORY_MAX_DAYS)
    if snapshot is None:
        reason = "복원 파일의 유효한 명부 없음" if path.exists() else "캐시 없음"
        return False, f"DART 법인 목록 없음 · {reason} · DART directory refresh 워크플로 실행 필요"
    age = (day - date.fromisoformat(snapshot["fetched_on"])).days
    scope = f"전체 법인명 {len(snapshot['all_names']):,}개" if snapshot.get("all_names") else "상장사만"
    message = (f"DART 법인 목록 {snapshot['fetched_on']} 기준 ({age}일 경과) · "
               f"상장사명 {len(snapshot['names']):,}개 · {scope}")
    fresh = age <= registry.LISTED_DIRECTORY_TTL_DAYS and bool(snapshot.get("all_names"))
    if not fresh:
        message += " · 주간 갱신 실패 여부 확인 필요 (조회 결과는 실시간 기업개황으로 재확인)"
    return fresh, message


def refresh_directory(path: Path, day: date, api_key: str, *, attempts: int = 4,
                      attempt_seconds: float = 180., total_seconds: float = 900.) -> tuple[bool, str]:
    """Weekly job: download the complete corpCode archive with generous timeouts.

    The previous file is replaced only after the new archive parses and
    contains a plausible listed-company map.
    """
    if not api_key:
        return False, "DART 법인 목록 갱신 실패 · API 키 없음"
    deadline = time.monotonic() + total_seconds
    url = registry.DART + "corpCode.xml?" + urlencode({"crtfc_key": api_key})
    for attempt in range(1, attempts + 1):
        started = time.monotonic()
        try:
            payload = registry._read(url, min(deadline, started + attempt_seconds), 30_000_000, attempt_seconds)
            directory, listed = registry._dart_directories(payload)
            if len(listed) < registry.LISTED_DIRECTORY_MIN_ENTRIES:
                return False, "DART 법인 목록 갱신 실패 · 불완전한 상장사 목록"
            if not registry.save_listed_directory(path, listed, day, all_names=directory):
                return False, "DART 법인 목록 갱신 실패 · 캐시 저장 오류"
            return True, (f"DART 법인 목록 갱신 · 상장사명 {len(listed):,}개 · 전체 법인명 {len(directory):,}개 · "
                          f"요청 {attempt}회 · {time.monotonic() - started:.0f}초")
        except (OSError, http.client.HTTPException, ValueError, KeyError, RuntimeError, BadZipFile, ElementTree.ParseError) as error:
            # No raw exception text: DART errors can echo the credential-bearing URL.
            failure = f"DART 법인 목록 갱신 실패 · {registry.registry_error_type(error)} · 요청 {attempt}회"
            pause = min(60., 10. * 2 ** (attempt - 1))
            if attempt == attempts or not registry.transient_registry_error(error) or time.monotonic() + pause + 30 >= deadline:
                return False, failure
            time.sleep(pause)
    return False, "DART 법인 목록 갱신 실패"


def report_registry(audit: dict) -> tuple[list[str], bool]:
    lines = []
    degraded = False
    for phase, label in (("geography_enrichment", "기사 분류"), ("target_market_recheck", "발송 전 재확인")):
        stats = audit["source_statuses"][phase]["official_registry"]
        for service, name in (("dart_directory", "DART 목록"), ("dart_company", "DART 기업개황"), ("gleif", "GLEIF")):
            counters = stats["services"].get(service, {})
            requests, hits, retries, errors, skipped = (
                int(counters.get(key, 0)) for key in ("requests", "cache_hits", "retries", "errors", "budget_skipped")
            )
            # No raw exception strings or URLs, including credential-bearing DART requests.
            error_types = ", ".join(
                f"{kind} {int(count)}" for kind, count in sorted(counters.get("error_types", {}).items())
                if kind in {"timeout", "network", "invalid_response", "tls_verification"} or re.fullmatch(r"http_[1-5][0-9]{2}|dart_status_(?:[0-9]{3}|unknown)", kind)
            )
            suffix = f" ({error_types})" if error_types else ""
            lines.append(f"- {label} / {name} · 요청 {requests} · 캐시 {hits} · 재시도 {retries} · 오류 {errors}{suffix} · 예산 초과 {skipped}")
            if errors or skipped:
                degraded = True
        source = {"cache": "", "stale_cache": "기한 경과 · ", "fetched": "실행 중 내려받음 · "}.get(stats.get("listed_directory"))
        if source is not None:
            fetched_on = stats.get("listed_directory_fetched_on") or "오늘"
            lines.append(f"- {label} / DART 법인 목록 · {source}{fetched_on} 기준")
        elif stats.get("full_directory") == "not_downloaded":
            lines.append(f"- {label} / DART 법인 목록 · 없음 (주간 갱신 필요)")
    return lines, degraded


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--directory", type=Path, help="daily run: report the restored snapshot; never download")
    action.add_argument("--refresh", type=Path, help="weekly job: download and replace the snapshot")
    action.add_argument("--audit", type=Path)
    args = parser.parse_args()
    failed = False
    day = datetime.now(registry.KST).date()
    if args.directory:
        fresh, message = directory_status(args.directory, day)
        lines, degraded = [message], not fresh
        env_path = os.environ.get("GITHUB_ENV")
        if env_path:
            with Path(env_path).open("a", encoding="utf-8") as env_file:
                print(f"{registry.NO_DOWNLOAD_ENV}={args.directory.resolve()}", file=env_file)
    elif args.refresh:
        refreshed, message = refresh_directory(args.refresh, day, os.environ.get("DART_API_KEY", ""))
        lines, degraded, failed = [message], not refreshed, not refreshed
    else:
        try:
            audit = json.loads(args.audit.read_text(encoding="utf-8"))
            lines, degraded = report_registry(audit)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            lines, degraded = ["국가 정보 조회 통계를 확인할 수 없습니다."], True

    print("\n".join(lines))
    if degraded:
        print("::warning::국가 정보 조회가 제한되었습니다. 실행 요약에서 원인을 확인하세요.")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as output:
            output.write("### 국가 정보 조회\n\n" + "\n".join(lines) + "\n\n")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
