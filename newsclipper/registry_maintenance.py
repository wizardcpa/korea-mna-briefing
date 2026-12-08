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


def prepare_directory(path: Path, day: date, api_key: str) -> tuple[bool, str]:
    snapshot = registry.load_directory_snapshot(path, day)
    has_listed = bool(snapshot and len(snapshot["names"]) >= registry.LISTED_DIRECTORY_MIN_ENTRIES)
    if has_listed and snapshot.get("all_names"):
        return True, f"DART 법인 목록 캐시 사용 · 상장사명 {len(snapshot['names']):,}개"
    fallback = " · 기존 상장사 목록 유지" if has_listed else ""
    if snapshot is None:
        previous = registry.load_directory_snapshot(path, day, max_age_days=registry.TTL_DAYS)
        if previous:
            fallback = f" · 이전 명부 {previous['fetched_on']} · 기사 종목코드 일치 시 기업개황 재확인"
        elif path.exists():
            fallback = " · 복원 파일의 유효한 명부 없음"
    if not api_key:
        return False, "DART 법인 목록 준비 실패 · API 키 없음" + fallback

    # Downloading the complete ZIP and parsing its XML belongs outside the
    # individual company/address lookup window. Leave the old file intact
    # unless the complete replacement passes validation.
    deadline = time.monotonic() + 45
    url = registry.DART + "corpCode.xml?" + urlencode({"crtfc_key": api_key})
    for attempt in (1, 2):
        try:
            payload = registry._read(url, min(deadline, time.monotonic() + 18), 15_000_000, 18)
            directory, listed = registry._dart_directories(payload)
            if len(listed) < registry.LISTED_DIRECTORY_MIN_ENTRIES:
                return False, "DART 법인 목록 준비 실패 · 불완전한 상장사 목록" + fallback
            if not registry.save_listed_directory(path, listed, day, all_names=directory):
                return False, "DART 법인 목록 준비 실패 · 캐시 저장 오류" + fallback
            return True, f"DART 상장사 목록 갱신 · 법인명 {len(listed):,}개 · 요청 {attempt}회"
        except (OSError, http.client.HTTPException, ValueError, KeyError, RuntimeError, BadZipFile, ElementTree.ParseError) as error:
            if attempt == 2 or not registry.transient_registry_error(error) or time.monotonic() + 1 >= deadline:
                return False, f"DART 법인 목록 준비 실패 · {registry.registry_error_type(error)} · 요청 {attempt}회" + fallback
            time.sleep(1)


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
    return lines, degraded


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--directory", type=Path)
    action.add_argument("--audit", type=Path)
    args = parser.parse_args()
    if args.directory:
        prepared, message = prepare_directory(args.directory, datetime.now(registry.KST).date(), os.environ.get("DART_API_KEY", ""))
        lines = [message]
        degraded = not prepared
        env_path = os.environ.get("GITHUB_ENV")
        if env_path:
            with Path(env_path).open("a", encoding="utf-8") as env_file:
                failed_path = "" if prepared else str(args.directory.resolve())
                print(f"DART_DIRECTORY_PREFETCH_FAILED_PATH={failed_path}", file=env_file)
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


if __name__ == "__main__":
    main()
