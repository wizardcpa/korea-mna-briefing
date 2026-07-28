from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, timezone

from newsclipper.dart_reports import is_supporting_financial_report, normalize_dart_report_name
from newsclipper.dart_details import fetch_dart_transaction_detail, should_enrich_dart_report
from newsclipper.entity_identity import build_entity_reference
from newsclipper.models import NewsItem


DART_ENDPOINT = "https://opendart.fss.or.kr/api/list.json"
KST = timezone(timedelta(hours=9))


class DartApiError(RuntimeError):
    pass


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
            metadata = {"corp_code": corp_code, "receipt_no": receipt_no}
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
                if isinstance(parties, list) and len(parties) >= 2:
                    metadata.update(detail)
                    metadata["companies"] = parties
                    metadata["dart_detail_status"] = "ok"
                else:
                    metadata["dart_detail_status"] = "unavailable"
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
