from __future__ import annotations

import html
import io
import re
import urllib.parse
import urllib.request
import zipfile
from typing import Any


DART_DOCUMENT_ENDPOINT = "https://opendart.fss.or.kr/api/document.xml"
DART_MAIN_ENDPOINT = "https://dart.fss.or.kr/dsaf001/main.do"
DART_VIEWER_ENDPOINT = "https://dart.fss.or.kr/report/viewer.do"

ROLE_TERMS = {
    "target": ("발행회사", "대상회사", "양수대상회사"),
    "merger_party": ("합병상대회사", "피합병회사", "합병회사"),
    "surviving_company": ("존속회사", "합병존속회사"),
    "dissolving_company": ("소멸회사", "합병소멸회사"),
    "buyer": ("양수인", "매수인", "인수자"),
    "seller": ("양도인", "매도인", "거래상대방"),
}
ROLE_PRIORITY = (
    "target",
    "merger_party",
    "surviving_company",
    "dissolving_company",
    "buyer",
    "seller",
)
COMPANY_LABEL_TERMS = ("회사명", "법인명", "상호", "성명")
VALUE_LABEL_TERMS = ("양수금액", "양도가액", "취득금액", "처분금액", "거래금액", "거래대금")
DART_ROLE_ONLY_TERMS = {
    "대표",
    "대표자",
    "대표이사",
    "사내이사",
    "기타비상무이사",
    "양수인",
    "양도인",
    "매수인",
    "매도인",
    "인수자",
    "거래상대방",
    "발행회사",
    "대상회사",
    "회사명",
    "법인명",
    "상호",
    "성명",
}
EXECUTIVE_ROLE_PREFIX_RE = re.compile(
    r"^(?:대표이사|대표자|사내이사|기타비상무이사|감사|회장|부회장)",
    flags=re.IGNORECASE,
)
LEGAL_COMPANY_PREFIX_RE = re.compile(r"^(?:주식회사|유한회사|\(\s*주\s*\)|㈜)\s*", flags=re.IGNORECASE)
LEGAL_COMPANY_SUFFIX_RE = re.compile(
    r"\s*(?:주식회사|유한회사|\(\s*주\s*\)|㈜|limited|ltd\.?|inc\.?|corp\.?)$",
    flags=re.IGNORECASE,
)


def fetch_dart_transaction_detail(
    receipt_no: str,
    *,
    corp_name: str,
    report_name: str,
    api_key: str | None = None,
    timeout: int = 12,
) -> dict[str, Any]:
    """Fetch and parse transaction parties without making DART availability fatal."""

    document = ""
    if api_key:
        try:
            document = _fetch_official_document(receipt_no, api_key, timeout=timeout)
        except Exception:
            document = ""
    if not document:
        try:
            document = _fetch_public_document(receipt_no, timeout=timeout)
        except Exception:
            return {}
    if not document:
        return {}
    return extract_dart_transaction_detail(document, corp_name=corp_name, report_name=report_name)


def extract_dart_transaction_detail(
    document: str,
    *,
    corp_name: str,
    report_name: str,
) -> dict[str, Any]:
    rows = _html_rows(document)
    role_values: dict[str, list[str]] = {role: [] for role in ROLE_TERMS}

    for cells in rows:
        if not cells:
            continue
        normalized_cells = [_normalize_label(value) for value in cells]
        for role, terms in ROLE_TERMS.items():
            role_indexes = [
                index
                for index, value in enumerate(normalized_cells)
                if any(term in value for term in terms)
            ]
            if not role_indexes:
                continue
            company_label_indexes = [
                index
                for index, value in enumerate(normalized_cells)
                if any(term in value for term in COMPANY_LABEL_TERMS)
            ]
            if not company_label_indexes:
                role_indexes = [
                    index
                    for index in role_indexes
                    if re.sub(r"^\d+", "", normalized_cells[index]) in terms
                ]
                if not role_indexes:
                    continue
            start = company_label_indexes[-1] + 1 if company_label_indexes else role_indexes[-1] + 1
            for value in cells[start:]:
                company = _clean_company_value(value)
                if company:
                    _append_unique(role_values[role], company)
                    break

    for block in _html_blocks(document):
        for match in re.finditer(
            r"([가-힣A-Za-z0-9&.·㈜()\- ]{2,80}?)\s*"
            r"\((합병회사|피합병회사|존속회사|소멸회사|합병존속회사|합병소멸회사)\)",
            block,
            flags=re.IGNORECASE,
        ):
            company = _clean_company_value(match.group(1))
            role_label = match.group(2)
            role = (
                "surviving_company"
                if "존속" in role_label
                else "dissolving_company"
                if "소멸" in role_label
                else "merger_party"
            )
            if company:
                _append_unique(role_values[role], company)

    issuer = _clean_company_value(corp_name) or corp_name.strip()
    issuer_key = _company_key(issuer)
    parties = [issuer] if issuer else []
    for role in ROLE_PRIORITY:
        role_values[role].sort(key=_party_quality, reverse=True)
        for company in role_values[role]:
            if _company_key(company) != issuer_key:
                _append_unique(parties, company, key=_company_key)

    result: dict[str, Any] = {
        "transaction_type": _transaction_type(report_name),
        "transaction_parties": parties,
    }
    compact_roles = {role: values for role, values in role_values.items() if values}
    if compact_roles:
        result["transaction_party_roles"] = compact_roles
    transaction_value = _extract_transaction_value(rows)
    if transaction_value:
        result["transaction_value"] = transaction_value
    return result


def should_enrich_dart_report(report_name: str) -> bool:
    normalized = _normalize_label(report_name)
    return any(
        term in normalized
        for term in (
            "회사합병",
            "합병결정",
            "합병등종료",
            "타법인주식",
            "출자증권양수",
            "출자증권취득",
            "영업양수",
            "영업양도",
            "주식양수도",
            "최대주주변경",
            "공개매수",
        )
    )


def _fetch_official_document(receipt_no: str, api_key: str, *, timeout: int) -> str:
    query = urllib.parse.urlencode({"crtfc_key": api_key, "rcept_no": receipt_no})
    request = urllib.request.Request(
        f"{DART_DOCUMENT_ENDPOINT}?{query}",
        headers={"User-Agent": "korea-mna-briefing/1.0"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read()
    if not payload.startswith(b"PK"):
        return ""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = [
            name
            for name in archive.namelist()
            if name.lower().endswith((".xml", ".html", ".htm"))
        ]
        parts = [_decode_document(archive.read(name)) for name in names]
    return "\n".join(part for part in parts if part)


def _fetch_public_document(receipt_no: str, *, timeout: int) -> str:
    main_query = urllib.parse.urlencode({"rcpNo": receipt_no})
    main_request = urllib.request.Request(
        f"{DART_MAIN_ENDPOINT}?{main_query}",
        headers={"User-Agent": "Mozilla/5.0 korea-mna-briefing/1.0"},
    )
    with urllib.request.urlopen(main_request, timeout=timeout) as response:
        main_html = _decode_document(response.read())

    match = re.search(
        rf"viewDoc\(\s*[\"']{re.escape(receipt_no)}[\"']\s*,\s*[\"'](?P<dcm>\d+)[\"']\s*,\s*[\"']0[\"']",
        main_html,
    )
    if not match:
        match = re.search(r"node1\[['\"]dcmNo['\"]\]\s*=\s*['\"](?P<dcm>\d+)['\"]", main_html)
    if not match:
        return ""

    viewer_query = urllib.parse.urlencode(
        {
            "rcpNo": receipt_no,
            "dcmNo": match.group("dcm"),
            "eleId": "0",
            "offset": "0",
            "length": "0",
            "dtd": "dart4.xsd",
        }
    )
    viewer_request = urllib.request.Request(
        f"{DART_VIEWER_ENDPOINT}?{viewer_query}",
        headers={"User-Agent": "Mozilla/5.0 korea-mna-briefing/1.0"},
    )
    with urllib.request.urlopen(viewer_request, timeout=timeout) as response:
        return _decode_document(response.read())


def _html_rows(document: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for row_html in re.findall(r"<tr\b[^>]*>(.*?)</tr>", document, flags=re.IGNORECASE | re.DOTALL):
        cells = [
            _clean_html(cell)
            for cell in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row_html, flags=re.IGNORECASE | re.DOTALL)
        ]
        cleaned = [cell for cell in cells if cell]
        if cleaned:
            rows.append(cleaned)
    return rows


def _html_blocks(document: str) -> list[str]:
    blocks = re.findall(r"<(?:td|p)\b[^>]*>(.*?)</(?:td|p)>", document, flags=re.IGNORECASE | re.DOTALL)
    return [value for block in blocks if (value := _clean_html(block))]


def _clean_html(value: str) -> str:
    value = re.sub(r"<br\s*/?>", " ", value, flags=re.IGNORECASE)
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value).replace("\xa0", " ")
    return re.sub(r"\s+", " ", value).strip()


def _normalize_label(value: str) -> str:
    return re.sub(r"[^가-힣a-z0-9]+", "", value.lower())


def _clean_company_value(value: str) -> str:
    numbered_parts = re.split(r"\(\s*\d+\s*\)", value)
    if len(numbered_parts) > 1:
        value = numbered_parts[-1]
    value = re.sub(r"^\s*\(?\d+\)?[.)]?\s*", "", value)
    value = re.sub(r"\s+외\s+(?:공개매수\s*)?응모주주.*$", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+", " ", value).strip(" .,:;|-/")
    if EXECUTIVE_ROLE_PREFIX_RE.search(value):
        return ""
    value = re.sub(
        r"^(?:양수인|양도인|매수인|매도인|인수자|거래상대방|발행회사|대상회사|회사명|법인명|상호)"
        r"\s*[:：\-]?\s*",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = LEGAL_COMPANY_PREFIX_RE.sub("", value)
    value = LEGAL_COMPANY_SUFFIX_RE.sub("", value).strip(" .,:;|-/")
    if not value or len(value) > 80:
        return ""
    normalized = _normalize_label(value)
    if len(normalized) < 2 or not re.search(r"[가-힣A-Za-z]", value):
        return ""
    if normalized in DART_ROLE_ONLY_TERMS:
        return ""
    if any(
        term in normalized
        for term in (
            "해당사항없음",
            "기재정정",
            "회사명성명",
            "본점소재지",
            "대표자",
            "주요사업",
            "자본금",
            "국적",
            "관계",
            "합병방법",
            "거래대금지급",
            "주식매수청구",
            "매수청구권",
            "접수장소",
            "해당거래증권회사",
            "취소하거나철회",
            "최근사업연도재무내용",
            "자산총계",
            "부채총계",
            "자본총계",
            "매출액",
            "당기순이익",
        )
    ):
        return ""
    if re.search(r"[가-힣]", value) and len(value.split()) > 5:
        return ""
    if normalized in {"대한민국", "한국", "스위스", "미국", "일본", "중국", "영국", "네덜란드"}:
        return ""
    return value


def _party_quality(value: str) -> tuple[int, int]:
    normalized = value.lower()
    legal_suffix = bool(
        re.search(r"(?:주식회사|㈜|\(주\)|\b(?:ag|ltd\.?|inc\.?|corp\.?)$)", normalized, flags=re.IGNORECASE)
    )
    return (1 if legal_suffix else 0, -len(value))


def _extract_transaction_value(rows: list[list[str]]) -> str:
    for cells in rows:
        for index, label in enumerate(cells[:-1]):
            normalized = _normalize_label(label)
            if not any(term in normalized for term in VALUE_LABEL_TERMS):
                continue
            value = cells[index + 1].strip()
            if re.search(r"\d", value):
                return value
    return ""


def _transaction_type(report_name: str) -> str:
    normalized = _normalize_label(report_name)
    if "공개매수" in normalized:
        return "take-private"
    if any(term in normalized for term in ("최대주주변경", "주식양수도", "자산양수도")):
        return "control-transfer"
    if "합병" in normalized:
        return "merger"
    if any(term in normalized for term in ("양수", "취득")):
        return "acquisition"
    if any(term in normalized for term in ("양도", "처분")):
        return "sale"
    return "transaction"


def _company_key(value: str) -> str:
    value = re.sub(r"(?:주식회사|㈜|\(주\)|유한회사|limited|ltd\.?|inc\.?|corp\.?)", "", value, flags=re.IGNORECASE)
    return re.sub(r"[^가-힣a-z0-9]+", "", value.lower())


def _append_unique(values: list[str], value: str, *, key=lambda item: item.lower()) -> None:
    normalized = key(value)
    if normalized and all(key(existing) != normalized for existing in values):
        values.append(value)


def _decode_document(payload: bytes) -> str:
    for encoding in ("utf-8", "euc-kr", "cp949"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    return payload.decode("utf-8", errors="replace")
