from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable

from newsclipper.dart_reports import is_supporting_financial_report, normalize_dart_report_name
from newsclipper.dart_details import fetch_dart_transaction_detail, should_enrich_dart_report
from newsclipper.entity_identity import build_entity_reference
from newsclipper.models import NewsItem


DART_ENDPOINT = "https://opendart.fss.or.kr/api/list.json"
KST = timezone(timedelta(hours=9))
_DART_CORRECTION_PREFIX_RE = re.compile(
    r"^\s*(?:\[(?P<bracket>(?:기재|첨부|일괄)?정정)\]\s*|"
    r"(?P<plain>(?:기재|첨부|일괄)?정정)\s*)+",
    flags=re.IGNORECASE,
)
_ORIGINAL_RECEIPT_FIELDS = (
    "original_rcept_no",
    "original_receipt_no",
    "origin_rcept_no",
    "parent_rcept_no",
    "original_rcp_no",
)


class DartApiError(RuntimeError):
    pass


def dart_correction_kind(report_name: str) -> str:
    """Return the correction prefix without making it part of report identity."""

    match = _DART_CORRECTION_PREFIX_RE.match(str(report_name or ""))
    if not match:
        return ""
    value = match.group("bracket") or match.group("plain") or "정정"
    return normalize_dart_report_name(value)


def dart_report_family(report_name: str) -> str:
    """Return a correction-insensitive DART report family."""

    without_correction = _DART_CORRECTION_PREFIX_RE.sub(
        "",
        str(report_name or ""),
        count=1,
    )
    return normalize_dart_report_name(without_correction)


def dart_event_family_keys(
    *,
    report_name: str,
    corp_code: object = None,
    corp_name: str = "",
    receipt_no: object = None,
    original_receipt_no: object = None,
    transaction_parties: Iterable[object] | object = (),
    is_correction: bool | None = None,
) -> list[str]:
    """Build ordered identity aliases for an original filing and corrections.

    The original receipt is strongest. When OpenDART does not expose that
    linkage, issuer + report family + transaction parties is the semantic
    fallback. Issuer + report family remains provenance only and must not by
    itself identify a correction chain.
    """

    family = dart_report_family(report_name)
    issuer = _dart_identity_token(corp_code) or _dart_identity_token(corp_name)
    if not issuer or not family:
        return []
    correction = bool(dart_correction_kind(report_name)) if is_correction is None else is_correction
    original_receipt = _dart_identity_token(original_receipt_no)
    current_receipt = _dart_identity_token(receipt_no)
    keys: list[str] = []
    receipt_anchor = original_receipt or ("" if correction else current_receipt)
    if receipt_anchor:
        keys.append(f"dart:receipt:{issuer}:{receipt_anchor}")

    if isinstance(transaction_parties, (str, bytes)):
        raw_parties: Iterable[object] = [transaction_parties]
    else:
        try:
            raw_parties = list(transaction_parties)
        except TypeError:
            raw_parties = []
    parties = sorted(
        {
            value
            for party in raw_parties
            if (value := _dart_identity_token(party))
            and value != issuer
        }
    )
    if parties:
        party_digest = hashlib.sha256("|".join(parties).encode("utf-8")).hexdigest()[:16]
        keys.append(f"dart:deal:{issuer}:{family}:{party_digest}")
    keys.append(f"dart:family:{issuer}:{family}")
    return keys


def _dart_identity_token(value: object) -> str:
    return re.sub(r"[^가-힣a-z0-9]", "", str(value or "").strip().lower())


def _original_receipt_no(row: dict[str, Any]) -> str:
    for field in _ORIGINAL_RECEIPT_FIELDS:
        value = str(row.get(field) or "").strip()
        if value:
            return value
    return ""


class DartClient:
    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.environ.get("DART_API_KEY")

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def fetch(
        self,
        start_date: date,
        end_date: date,
        report_keywords: list[str],
        exclude_keywords: list[str] | None = None,
    ) -> list[NewsItem]:
        if not self.configured:
            return []

        items: list[NewsItem] = []
        excludes = exclude_keywords or []
        rows = self._fetch_rows(start_date, end_date)
        for row in rows:
            report_name = row.get("report_nm", "")
            normalized_name = normalize_dart_report_name(report_name)
            if any(normalize_dart_report_name(keyword) in normalized_name for keyword in excludes):
                continue
            if not _is_relevant_mna_report(normalized_name, report_keywords):
                continue
            received = _parse_dart_date(row.get("rcept_dt"))
            receipt_no = row.get("rcept_no", "")
            url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt_no}" if receipt_no else "https://dart.fss.or.kr/"
            corp_name = row.get("corp_name", "").strip()
            title = f"{corp_name} - {report_name.strip()}".strip(" -")
            corp_code = row.get("corp_code")
            stock_code = row.get("stock_code")
            correction_kind = dart_correction_kind(report_name)
            original_receipt_no = _original_receipt_no(row)
            metadata = {
                "corp_code": corp_code,
                "receipt_no": receipt_no,
                "dart_report_family": dart_report_family(report_name),
                "dart_is_correction": bool(correction_kind),
            }
            if correction_kind:
                metadata["dart_correction_kind"] = correction_kind
            if original_receipt_no:
                metadata["dart_original_receipt_no"] = original_receipt_no
            if stock_code:
                metadata["stock_code"] = stock_code
            issuer_reference = build_entity_reference(
                name=corp_name,
                role="issuer",
                dart_corp_code=corp_code,
                stock_code=stock_code,
            )
            if issuer_reference:
                metadata["entity_refs"] = [issuer_reference]
            if receipt_no and should_enrich_dart_report(report_name):
                detail = fetch_dart_transaction_detail(
                    receipt_no,
                    corp_name=corp_name,
                    report_name=report_name,
                    api_key=self.api_key,
                )
                parties = detail.get("transaction_parties") if isinstance(detail, dict) else None
                if isinstance(detail, dict) and detail:
                    metadata.update(detail)
                if isinstance(parties, list) and parties:
                    metadata["companies"] = parties
                has_structured_detail = bool(
                    (
                        isinstance(parties, list)
                        and len(parties) >= 2
                    )
                    or (
                        isinstance(detail, dict)
                        and (
                            detail.get("transaction_material_fields")
                            or detail.get("internal_reorganization")
                        )
                    )
                )
                if has_structured_detail:
                    metadata["dart_detail_status"] = "ok"
                else:
                    metadata["dart_detail_status"] = "unavailable"
            metadata["dart_event_family_keys"] = dart_event_family_keys(
                report_name=report_name,
                corp_code=corp_code,
                corp_name=corp_name,
                receipt_no=receipt_no,
                original_receipt_no=original_receipt_no,
                transaction_parties=metadata.get("transaction_parties") or (),
                is_correction=bool(correction_kind),
            )
            items.append(
                NewsItem(
                    title=title,
                    url=url,
                    source="OpenDART",
                    published_at=received,
                    raw_snippet=report_name,
                    origin="dart",
                    metadata=metadata,
                )
            )
        return items

    def _fetch_rows(self, start_date: date, end_date: date) -> list[dict]:
        rows: list[dict] = []
        page_no = 1
        total_page = 1
        while page_no <= total_page:
            params = urllib.parse.urlencode(
                {
                    "crtfc_key": self.api_key,
                    "bgn_de": start_date.strftime("%Y%m%d"),
                    "end_de": end_date.strftime("%Y%m%d"),
                    "page_no": page_no,
                    "page_count": 100,
                }
            )
            request = urllib.request.Request(f"{DART_ENDPOINT}?{params}")
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = json.loads(response.read().decode("utf-8"))

            status = str(payload.get("status") or "000").strip()
            message = str(payload.get("message") or "").strip()
            if status == "013":
                return rows
            if status != "000":
                raise DartApiError(_format_dart_error(status, message))

            rows.extend(payload.get("list") or [])
            try:
                total_page = int(payload.get("total_page") or 1)
            except (TypeError, ValueError):
                total_page = 1
            page_no += 1
        return rows


def _parse_dart_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return None
    return datetime.combine(parsed, time.max.replace(microsecond=0), tzinfo=KST)


def _is_relevant_mna_report(normalized_name: str, report_keywords: list[str]) -> bool:
    if is_supporting_financial_report(normalized_name):
        return False
    if any(term in normalized_name for term in ["투자설명서", "집합투자증권", "증권투자신탁", "분할매매"]):
        return False
    if not any(normalize_dart_report_name(keyword) in normalized_name for keyword in report_keywords):
        return False
    if "분할" in normalized_name and not any(term in normalized_name for term in ["회사분할", "분할합병", "분할결정"]):
        return False
    return True


def _format_dart_error(status: str, message: str) -> str:
    if message:
        return f"OpenDART {status}: {message}"
    return f"OpenDART {status}"
