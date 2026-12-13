"""Prepare the DART issuer directory and publish credential-free Actions diagnostics."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime
import http.client
from html import escape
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


UNRESOLVED_MARKET_REASONS = {
    "target_unbound": ("거래 대상 미특정", "원문에서 매각·인수의 목적어를 확인"),
    "multiple_targets": ("거래 대상 복수", "대상별로 거래 문장과 거래 범위를 확인"),
    "ambiguous_identity": ("법인 식별 불명확", "동명 법인과 자회사를 법인번호로 구분"),
    "conflicting_evidence": ("대상 국가 근거 상충", "상충한 출처의 법인·사업부와 기준일을 대조"),
    "registry_unavailable": ("공식 등록부 조회 불가", "위의 DART·GLEIF 오류와 명부 기준일을 점검"),
    "publisher_limit": ("원문 조회 한도 도달", "인용 원문을 확인하고 조회 한도 소진 추이를 점검"),
    "no_target_evidence": ("대상 국가 근거 부족", "대상 법인의 본점 또는 거래 대상 자산의 소재지를 확인"),
    "unrecorded": ("세부 사유 기록 없음", "해당 카드의 원문과 당시 감사 자료를 확인"),
    "unrecognized": ("집계표에 없는 사유", "보관된 사유 코드와 실행 버전의 집계표를 대조"),
}


def _market_review_example(text: object) -> str:
    if not isinstance(text, str):
        return ""
    value = " ".join(text.split())
    # Source titles are untrusted. Avoid emitting URLs, Actions commands or
    # Markdown supplied by a publisher in the job log and step summary.
    if not value or "://" in value or "::" in value:
        return ""
    return "<code>" + escape(value[:72] + ("…" if len(value) > 72 else "")) + "</code>"


def _sent_market_review(briefing: dict, unknown_cards: list[dict], receipt: dict) -> list[str]:
    if not unknown_cards:
        return []
    # This Actions step also runs after a dry run or failed send. A dated
    # receipt from another run must never turn selected cards into sent ones.
    generated = briefing.get("generated_at")
    if not (generated and receipt.get("generated_at") == generated
            and receipt.get("channel") == "telegram" and receipt.get("status") == "delivered"):
        return ["- 지역 미확인 발송 사유 집계 보류 · 이번 브리핑의 발송 영수증 없음"]
    delivery = receipt.get("briefing")
    event_ids = delivery.get("event_ids") if isinstance(delivery, dict) else None
    if not isinstance(event_ids, list):
        return ["- 지역 미확인 발송 사유 집계 보류 · 영수증에 발송 이벤트 목록 없음"]

    groups = defaultdict(list)
    for card in unknown_cards:
        if not card.get("event_id") or card["event_id"] not in event_ids:
            continue
        market = card.get("target_market")
        market = market if isinstance(market, dict) else {}
        reason = market.get("unresolved_reason")
        if not reason:  # Only recover reasons explicitly supported by older records.
            if market.get("reason") == "conflicting_target_countries":
                reason = "conflicting_evidence"
            elif market.get("reason") == "target_not_located" and market.get("target_bound") is False:
                reason = "target_unbound"
        if not isinstance(reason, str) or not reason:
            reason = "unrecorded"
        elif reason not in UNRESOLVED_MARKET_REASONS:
            reason = "unrecognized"
        targets = market.get("review_targets")
        names = []
        if isinstance(targets, list):
            names = list(dict.fromkeys(name for target in targets if (name := _market_review_example(target))))
        # A card title identifies the example when the target role is unbound.
        # Its transaction_parties may include an acquirer, adviser or seller.
        sample = "대상 " + " / ".join(names[:2]) if names else ""
        if not sample and (title := _market_review_example(card.get("title"))):
            sample = "제목 " + title
        groups[reason].append(sample)
    if not groups:
        return []
    total = sum(len(cards) for cards in groups.values())
    lines = [f"- 실발송 지역 미확인 {total}건 · 같은 사유가 반복될 때의 점검 사항"]
    for reason, (label, action) in UNRESOLVED_MARKET_REASONS.items():
        if reason in groups:
            examples = list(dict.fromkeys(sample for sample in groups[reason] if sample))[:2]
            line = f"  - {label} {len(groups[reason])}건"
            if examples:
                line += " · " + ", ".join(examples)
            lines.append(line + " · " + action)
    return lines


def _current_run_receipt(briefing: dict) -> dict:
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if not re.fullmatch(r"[0-9]+", run_id):
        return {}
    try:
        day = datetime.fromisoformat(briefing["generated_at_kst"]).date()
        path = Path(".delivery-receipts") / day.isoformat() / f"{run_id}.json"
        receipt = json.loads(path.read_text(encoding="utf-8"))
        workflow = receipt["workflow_run"]
        if workflow.get("run_id") == run_id and (
            not os.environ.get("GITHUB_RUN_ATTEMPT") or workflow.get("run_attempt") == os.environ["GITHUB_RUN_ATTEMPT"]
        ):
            return receipt
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        pass
    return {}


def report_collection_quality(audit: dict, briefing: dict, receipt: dict | None = None) -> tuple[list[str], bool]:
    from newsclipper.renderers import TELEGRAM_MA_SECTION

    lines = []
    degraded = False
    passes = audit.get("source_statuses", {}).get("direct", {}).get("passes", {})
    for phase, label in (("initial", "초기"), ("catchup", "최종 추가 수집")):
        run = passes.get(phase, {})
        info = run.get("source_fetch_statuses", {}).get("thebell_mna", {})
        status = info.get("status")
        if not status and any(row.get("source") == "thebell_mna" for row in run.get("failures", [])):
            status = "failed"  # Older first-page failures had no per-source status.
        if status not in {"ok", "partial_failure", "failed"}:
            continue
        degraded |= status != "ok"
        result = {"ok": "정상", "partial_failure": "부분 실패", "failed": "실패"}[status]
        details = [f"- 더벨 {label} · {result}"]
        if "pages_fetched" in info and "pages_requested" in info:
            details.append(f"페이지 {int(info['pages_fetched'])}/{int(info['pages_requested'])}")
        if "item_count" in info:
            details.append(f"수집 {int(info['item_count'])}건")
        if info:
            details.extend([
                f"재시도 {int(info.get('retry_count', 0))}회",
                f"재시도 소진 {int(info.get('retry_exhausted', 0))}건",
                f"시간 부족 {int(info.get('retry_budget_skipped', 0))}건",
            ])
        if info.get("failed_page"):
            details.append(f"실패 페이지 {int(info['failed_page'])}")
        if info.get("stalled_page"):
            details.append(f"반복 페이지 {int(info['stalled_page'])}")
        lines.append(" · ".join(details))

    cards = briefing.get("delivery_cards")
    if isinstance(cards, list):
        unknown = [card for card in cards if isinstance(card, dict) and card.get("public_section") == TELEGRAM_MA_SECTION]
        lines.append(f"- 발송 선정 {len(cards)}건 · M&A 대상 지역 확인 중 {len(unknown)}건")
        lines.extend(_sent_market_review(briefing, unknown, receipt or {}))
    reviews = audit.get("quality_review")
    if isinstance(reviews, list):
        identity_reasons = {"article_fallback_transaction_identity", "invalid_identity_subject"}
        identity = sum(not identity_reasons.isdisjoint(row.get("reason_codes", [])) for row in reviews)
        lines.append(f"- 품질 검토 보류 {len(reviews)}건 · 거래 식별 사유 포함 {identity}건")
    return lines, degraded


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--directory", type=Path, help="daily run: report the restored snapshot; never download")
    action.add_argument("--refresh", type=Path, help="weekly job: download and replace the snapshot")
    action.add_argument("--audit", type=Path)
    args = parser.parse_args()
    failed = False
    collection_lines = []
    collection_degraded = False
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
        audit = {}
        try:
            audit = json.loads(args.audit.read_text(encoding="utf-8"))
            lines, degraded = report_registry(audit)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            lines, degraded = ["국가 정보 조회 통계를 확인할 수 없습니다."], True

        try:
            briefing = json.loads(args.audit.with_name("briefing.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            briefing = {}
        try:
            collection_lines, collection_degraded = report_collection_quality(audit, briefing, _current_run_receipt(briefing))
        except (AttributeError, TypeError, ValueError, KeyError):
            collection_lines = ["브리핑 수집과 선별 통계를 확인할 수 없습니다."]

    print("\n".join(lines + collection_lines))
    if collection_degraded:
        print("::warning::더벨 M&A 수집이 일부 또는 전부 실패했습니다. 실행 요약에서 수집 회차를 확인하세요.")
    if degraded:
        print("::warning::국가 정보 조회가 제한되었습니다. 실행 요약에서 원인을 확인하세요.")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as output:
            output.write("### 국가 정보 조회\n\n" + "\n".join(lines) + "\n\n")
            if collection_lines:
                output.write("### 브리핑 수집과 선별\n\n" + "\n".join(collection_lines) + "\n\n")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
