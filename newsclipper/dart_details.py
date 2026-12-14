from __future__ import annotations

import hashlib
import html
import io
import re
import urllib.parse
import urllib.request
import zipfile
from decimal import Decimal
from typing import Any
from newsclipper.country_codes import ISO_ALPHA2
from newsclipper.filing_summaries import filing_terms
from newsclipper.tender_terms import extract_tender_terms
from newsclipper.tender_results import tender_result_rows


DART_DOCUMENT_ENDPOINT = "https://opendart.fss.or.kr/api/document.xml"
DART_MAIN_ENDPOINT = "https://dart.fss.or.kr/dsaf001/main.do"
DART_VIEWER_ENDPOINT = "https://dart.fss.or.kr/report/viewer.do"

ROLE_TERMS = {
    "target": ("발행회사", "대상회사", "양수대상회사"),
    "merger_party": ("합병상대회사", "피합병회사", "합병회사"),
    "surviving_company": ("존속회사", "합병존속회사"),
    "dissolving_company": ("소멸회사", "합병소멸회사"),
    "buyer": ("양수인", "매수인", "인수자", "영업양수자"),
    "seller": ("양도인", "매도인", "거래상대방", "영업양도자"),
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
COMPANY_FIELD_BOUNDARY_TERMS = {
    "대표이사",
    "대표자",
    "대표",
    "자본금",
    "주요사업",
    "본점소재지",
    "소재지",
    "국적",
    "설립일자",
    "설립일",
    "결산월",
    "회사와의관계",
    "발행회사와의관계",
}
VALUE_LABEL_TERMS = ("양수금액", "양도금액", "양수가액", "양도가액", "취득금액", "처분금액", "거래금액", "거래대금")
DART_ROLE_ONLY_TERMS = {
    "대표",
    "대표자",
    "대표이사",
    "사내이사",
    "기타비상무이사",
    "양수인",
    "양도인",
    "영업양수자",
    "영업양도자",
    "매수인",
    "매도인",
    "인수자",
    "거래상대방",
    "거래대상회사",
    "거래대상법인",
    "발행회사",
    "대상회사",
    "대상법인",
    "합병상대회사",
    "합병회사",
    "피합병회사",
    "존속회사",
    "소멸회사",
    "회사명",
    "법인명",
    "상호",
    "성명",
    "직위명",
    "직위",
    "직업",
    "대상기간",
    "취득일자",
    "처분일자",
    "계약일자",
    "계약체결일",
    "합병기일",
    "효력발생일",
    "합병법인",
    "피합병법인",
    "생년월일또는법인등록번호등",
    "생년월일또는사업자등록번호등",
    "비고",
}
MERGER_ROLE_MARKERS = (
    "합병법인",
    "피합병법인",
    "합병회사",
    "피합병회사",
    "존속회사",
    "소멸회사",
)
MATERIAL_FIELD_LABELS = {
    "transaction_amount": (
        "양수금액",
        "양도금액",
        "양수가액",
        "양도가액",
        "취득금액",
        "처분금액",
        "거래금액",
        "거래대금",
        "양수도대금",
    ),
    "share_count": (
        "양수주식수",
        "양도주식수",
        "취득주식수",
        "처분주식수",
        "양수도주식수",
        "주식수",
    ),
    "holding_ratio": (
        "취득후지분비율",
        "처분후지분비율",
        "취득후소유비율",
        "처분후소유비율",
        "소유주식비율",
        "지분비율",
        "지분율",
    ),
    "ownership_relationship": (
        "회사와의관계",
        "발행회사와의관계",
        "계열회사와의관계",
        "소유관계",
    ),
    "merger_ratio": ("합병비율", "합병교환비율"),
    "exchange_ratio": ("주식교환비율", "교환비율", "이전비율"),
    "contract_date": ("계약체결일", "계약일자"),
    "payment_date": ("대금지급일", "대금지급일정", "지급일정"),
    "effective_date": ("효력발생일", "합병기일"),
    "closing_date": (
        "거래종결일",
        "양수예정일",
        "양도예정일",
        "취득예정일",
        "처분예정일",
        "종료예정일",
        "양수일자",
        "양도일자",
    ),
    "business_scope": ("양수목적물", "양도목적물"),
    "conditions": (
        "선행조건",
        "거래조건",
        "계약조건",
        "주요조건",
    ),
}
DART_SCHEMA_LABEL_TERMS = {
    *DART_ROLE_ONLY_TERMS,
    *COMPANY_FIELD_BOUNDARY_TERMS,
    *VALUE_LABEL_TERMS,
    *(
        term
        for terms in MATERIAL_FIELD_LABELS.values()
        for term in terms
    ),
    "구분",
    "내역",
    "비고",
    "항목",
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
    detail = extract_dart_transaction_detail(document, corp_name=corp_name, report_name=report_name)
    if evidence := detail.get("dart_filing_summary_evidence"):
        evidence.update(receipt_no=receipt_no, source_url=f"{DART_MAIN_ENDPOINT}?rcpNo={receipt_no}",
                        document_text_sha256=hashlib.sha256(document.encode("utf-8")).hexdigest())
    return detail


def extract_dart_transaction_detail(
    document: str,
    *,
    corp_name: str,
    report_name: str,
) -> dict[str, Any]:
    continued_rows: set[int] = set()
    rows = _html_rows(document, continued_rows=continued_rows)
    transaction_type = _transaction_type(report_name)
    role_terms = dict(ROLE_TERMS)
    if transaction_type == "sale":
        role_terms["seller"] = tuple(term for term in ROLE_TERMS["seller"] if term != "거래상대방")
        role_terms["buyer"] = (*ROLE_TERMS["buyer"], "거래상대방")
    role_values: dict[str, list[str]] = {role: [] for role in ROLE_TERMS}

    for cells in rows:
        if not cells:
            continue
        normalized_cells = [_normalize_label(value) for value in cells]
        for role, terms in role_terms.items():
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
                if company_label_indexes and _is_company_field_boundary(value):
                    break
                company = _clean_company_value(value)
                if company:
                    _append_unique(role_values[role], company)
                    break
        for value in cells:
            inline_party = _inline_merger_role_party(value)
            if inline_party:
                role, company = inline_party
                _append_unique(role_values[role], company)

    for block in _html_blocks(document):
        inline_party = _inline_merger_role_party(block)
        if inline_party:
            role, company = inline_party
            _append_unique(role_values[role], company)

    if not role_values["target"] and transaction_type == "sale":
        explicit_target = _explicit_full_disposal_target(document)
        if explicit_target:
            _append_unique(role_values["target"], explicit_target)

    issuer = _clean_company_value(corp_name) or corp_name.strip()
    issuer_key = _company_key(issuer)
    parties = [issuer] if issuer else []
    for role in ROLE_PRIORITY:
        role_values[role].sort(key=_party_quality, reverse=True)
        for company in role_values[role]:
            if _company_key(company) != issuer_key:
                _append_unique(parties, company, key=_company_key)

    result: dict[str, Any] = {
        "transaction_type": transaction_type,
        "transaction_parties": parties,
    }
    summary_rows = []
    if terms := filing_terms(rows, re.sub(r"\s+", "", report_name), evidence_rows=summary_rows):
        result["dart_filing_summary_terms"] = terms
        result["dart_filing_summary_evidence"] = {"kind": "collected_document_rows", "rows": summary_rows}
    if "공개매수신고서" in report_name and (terms := extract_tender_terms(rows)):
        result["dart_tender_terms"] = terms
    if re.fullmatch(r"공개\s*매수\s*결과\s*보고서", report_name) and (values := tender_result_rows(rows)):
        result["dart_tender_result_rows"] = values
    material_fields = _extract_transaction_material_fields(
        rows,
        parties=parties,
        role_values=role_values,
    )
    transaction_value = str(material_fields.get("transaction_amount") or "")
    if transaction_value:
        result["transaction_value"] = transaction_value
    # A labeled counterparty belongs on the opposite side from the issuer.
    if transaction_type == "sale" and role_values["buyer"]:
        role_values["seller"] = [issuer]
    elif transaction_type == "acquisition" and role_values["seller"]:
        role_values["buyer"] = [issuer]
    compact_roles = {role: values for role, values in role_values.items() if values}
    if compact_roles:
        result["transaction_party_roles"] = compact_roles
    if transaction_type in {"acquisition", "sale"}:
        if country := _target_nationality(rows, role_values["target"], continued_rows):
            result["dart_target_nationality"] = country
    if transaction_type == "merger":
        from newsclipper.market_subjects import merger_address_rows
        if location := merger_address_rows(rows, continued_rows):
            result["dart_absorbed_company_location"] = location
    if transaction_type == "merger" and _has_internal_merger_evidence(
        document,
        issuer=issuer,
        role_values=role_values,
    ):
        result["internal_reorganization"] = True
    if _is_non_mna_self_share_action(
        document,
        report_name=report_name,
    ):
        # Keep the filing available to audit/JSON outputs, but let public
        # delivery fail closed.  An issuer buying treasury shares for
        # cancellation or compensation is a capital-management action, not a
        # change-of-control transaction merely because the form says 공개매수.
        result["non_mna_corporate_action"] = True
    if material_fields:
        result["transaction_material_fields"] = material_fields
    if "주식교환" in _normalize_label(report_name) and (exchange := _share_exchange_roles(rows, issuer)):
        # 12/01 "SK - 주식교환ㆍ이전결정" and "에스케이에코플랜트 - 주식교환ㆍ
        # 이전결정" are one exchange; both filings name the future parent.
        parent, target = exchange["buyer"][0], exchange["target"][0]
        result["transaction_party_roles"] = exchange
        result["transaction_parties"] = [parent, target]
        result.setdefault("transaction_material_fields", {}).update(target=target, parties=[parent, target])
    if transaction_type == "acquisition" and (relationship := acquisition_relationship(rows)):
        # Kept outside transaction_material_fields: those values become
        # delivered facts, and a new key would make sent filings "updates".
        result["dart_acquisition_relationship"] = relationship
        if is_affiliate_capital_injection(relationship):
            # 12/01 썬테크 (위드피에스, 종속회사, 주주배정 유상증자 참여) and
            # 서진시스템 (텍슨, 주요 종속회사, 대여금 출자전환): capital put into
            # a company the issuer already controls is not a transaction.
            result["dart_affiliate_capital_injection"] = True
            result["non_mna_corporate_action"] = True
    if transaction_type == "acquisition" and (distribution := in_kind_distribution(rows)):
        # 12/02 유진기업·동양·유진증권 "타법인주식및출자증권취득결정" for
        # 우리금융지주: shares received when a PEF they invested in as LPs was
        # liquidated (유진증권 0.41%, no consideration paid). Not an acquisition.
        result["dart_in_kind_distribution"] = distribution
        result["non_mna_corporate_action"] = True
    if "정정" in report_name and (changes := extract_correction_changes(rows)):
        result["dart_correction_changes"] = changes["changes"]
        if changes.get("reason"):
            result["dart_correction_reason"] = changes["reason"]
    if "철회" in report_name and (withdrawal := extract_withdrawal_summary(document)):
        result["dart_withdrawal"] = withdrawal
    return result


_AFFILIATE_RELATION = re.compile(r"종속|자회사|계열")
_NEW_SHARE_METHOD = re.compile(r"유상\s*증자|출자\s*전환|신주|설립|현물\s*출자|증자\s*참여|자본\s*(?:금\s*)?(?:증액|확충)")


def acquisition_relationship(rows: list[list[str]]) -> dict[str, str]:
    """The issuer's relation to the company whose shares it acquires, and how."""
    fields: dict[str, str] = {}
    for cells in rows:
        labels = [re.sub(r"^\d+", "", _normalize_label(str(cell))) for cell in cells]
        for index, label in enumerate(labels[:-1]):
            value = re.sub(r"\s+", " ", str(cells[index + 1])).strip()
            if label == "회사와관계" and "relation" not in fields:
                fields["relation"] = value
            elif label == "취득방법" and "method" not in fields:
                fields["method"] = value
    return fields


def is_affiliate_capital_injection(relationship: dict[str, str]) -> bool:
    """New shares of a subsidiary or group affiliate. A purchase of existing
    shares (구주) from outside holders can still change control and stays."""
    relation = relationship.get("relation", "")
    method = relationship.get("method", "")
    return bool(_AFFILIATE_RELATION.search(relation) and _NEW_SHARE_METHOD.search(method)
                and not re.search(r"구주|장외\s*매수|양수", method))


def in_kind_distribution(rows: list[list[str]]) -> dict[str, str]:
    """Acquisition method and purpose that describe a liquidation payout."""
    fields: dict[str, str] = {}
    for cells in rows:
        if len(cells) < 2:
            continue
        label = _normalize_label(cells[0])
        value = " ".join(str(cell) for cell in cells[1:]).strip()
        if "취득방법" in label:
            fields["method"] = value
        elif "취득목적" in label:
            fields["purpose"] = value
    text = " ".join(fields.values())
    if re.search(r"현물\s*(?:취득|분배)|잔여\s*재산\s*분배", text) and re.search(r"청산|해산|잔여\s*재산", text):
        return fields
    return {}


def _share_exchange_roles(rows: list[list[str]], issuer: str) -> dict[str, list[str]]:
    """The complete parent and the company exchanged into it."""
    counterparty = parent = subsidiary = ""
    for cells in rows:
        normalized = [_normalize_label(value) for value in cells]
        if len(cells) >= 2 and normalized[0] == "종속회사인":
            subsidiary = _clean_company_value(cells[1])
        if any("대상법인" in value for value in normalized) and any("회사명" in value for value in normalized):
            index = next(i for i, value in enumerate(normalized) if "회사명" in value)
            counterparty = counterparty or _clean_company_value(cells[index + 1]) if index + 1 < len(cells) else counterparty
        if any(value.endswith(("완전모회사명", "완전모회사")) for value in normalized) and len(cells) >= 2:
            parent = parent or _clean_company_value(cells[-1])
    if not parent or not counterparty:
        return {}

    def key(value: str) -> str:
        return _company_key(re.sub(r"\([^)]*\)|주식회사|㈜|\(주\)", "", value))

    # Compare the two roles printed in the exchange table. The submitting
    # company can have a new name, or report on behalf of its subsidiary.
    if key(counterparty) == key(parent):
        target = subsidiary or issuer
    else:
        target = counterparty
    if not key(target) or key(target) == key(parent):
        return {}
    target = re.sub(r"\s*주식회사\s*|\s*\([^)]*\)\s*", "", target).strip() or target
    parent = re.sub(r"\s*주식회사\s*|\s*\([^)]*\)\s*", "", parent).strip() or parent
    # DART spells group prefixes in Hangul ("에스케이에코플랜트"); the news
    # reporting the same exchange writes "SK에코플랜트".
    from newsclipper.entity_identity import acronym_to_hangul
    for acronym in ("SK", "LG", "GS", "CJ", "KT", "HD", "LS"):
        spelled = acronym_to_hangul(acronym)
        if target.startswith(spelled) and len(target) > len(spelled) + 1:
            target = acronym + target[len(spelled):]
            break
    return {"buyer": [parent], "target": [target]}


def _short_correction_label(value: str) -> str:
    label = re.sub(r"^\s*(?:\d+|[가-하])[.)]\s*", "", value).strip()
    label = re.sub(r"^계약\s*내역\s*-\s*", "", label)
    return re.sub(r"\s+", " ", label)[:30]


def extract_correction_changes(rows: list[list[str]]) -> dict[str, Any]:
    """Read a DART correction table: each item's value before and after.

    12/01: "피앤씨테크 - [기재정정]…양수결정" moved its closing from
    2026-11-30 to 2027-03-31; "벡트로보틱스 - [기재정정]…" cut the shares from
    8,801,533 to 7,201,533. Two layouts exist: [항목, 정정사유, 정정전, 정정후]
    and a separate 정정사유 row above [정정항목, 정정전, 정정후].
    """
    reason = ""
    changes: list[dict[str, str]] = []
    header: tuple[int, int, int] | None = None
    for cells in rows:
        if not cells:
            header = None
            continue
        normalized = [_normalize_label(value) for value in cells]
        if len(cells) >= 2 and re.fullmatch(r"[\d.]*정정사유", normalized[0]) and not reason:
            reason = re.sub(r"\s+", " ", cells[1]).strip()[:80]
            continue
        if any(value in {"정정전", "정정전내용"} for value in normalized) and any(
                value in {"정정후", "정정후내용"} for value in normalized):
            before = next(index for index, value in enumerate(normalized) if value in {"정정전", "정정전내용"})
            after = next(index for index, value in enumerate(normalized) if value in {"정정후", "정정후내용"})
            header = (0, before, after)
            continue
        if header == (0, 2, 3) and len(cells) == 3 and re.search(r"교환|신주권|신주의\s*상장", cells[0]):
            # A vertically merged reason cell appears only in the first row.
            cells = [cells[0], "", cells[1], cells[2]]
        if header is None or len(cells) <= max(header):
            continue
        item, before, after = (re.sub(r"\s+", " ", cells[index]).strip() for index in header)
        if not item or before == after:
            continue
        changes.append({"item": _short_correction_label(item), "before": before[:120], "after": after[:120]})
    if not changes:
        return {}
    return {"changes": changes[:12], "reason": reason}


def extract_withdrawal_summary(document: str) -> dict[str, str]:
    """The withdrawn decision's target, amount and reason (12/01 시너지이노베이션)."""
    text = re.sub(r"\s+", " ", _clean_html(document))
    target = re.search(r"철회대상\s*주식\s*[:：]\s*(?:주식회사\s*)?(?P<name>[가-힣A-Za-z0-9&.()]{2,30}?)(?:\(주\))?\s*(?:보통주|우선주|주식|\d)", text)
    amount = re.search(r"(?:양도|양수|처분|취득)\s*금액\s*[:：][^(（]{0,40}[(（]\s*[₩￦]?\s*(?P<amount>[\d,]{5,})\s*[)）]", text)
    reason = re.search(r"철회\s*사유\s*-?\s*(?P<reason>[^.。]{10,200}?(?:지급하지\s*(?:않|못)|미지급|미납|해제|해지|불이행|합의|철회)[^.。]{0,60})", text)
    result = {}
    if target:
        result["target"] = target["name"]
    if amount:
        result["amount"] = amount["amount"]
    if reason:
        result["reason"] = reason["reason"].strip()[:160]
    return result


def _target_nationality(rows, targets, continued_rows):
    """Only an explicit first-column rowspan can extend the target's fields."""
    if len(targets) != 1:
        return None
    target = targets[0]
    countries = set()
    in_target = False
    for index, cells in enumerate(rows):
        if index not in continued_rows:
            in_target = (
                len(cells) >= 3
                and re.sub(r"^\d+", "", _normalize_label(cells[0])) in ROLE_TERMS["target"]
                and _normalize_label(cells[1]) in COMPANY_LABEL_TERMS
                and _company_key(cells[2]) == _company_key(target)
            )
            cells = cells[3:]
        if not in_target:
            continue
        # Keep the nationality tied to a company field. A new section,
        # party, representative or unfamiliar layout ends the scope even
        # when a malformed rowspan reaches into the next role.
        for i in range(0, len(cells), 2):
            label = _normalize_label(cells[i])
            if label in {"자본금", "자본금원", "본점소재지", "주요사업", "설립일", "설립일자"}:
                continue
            if label != "국적" or i + 1 == len(cells):
                in_target = False
                break
            raw = cells[i + 1].strip()
            code = {"대한민국": "KR", "한국": "KR", "미국": "US", "일본": "JP", "중국": "CN",
                    "영국": "GB", "독일": "DE", "프랑스": "FR", "캐나다": "CA", "호주": "AU",
                    "싱가포르": "SG", "베트남": "VN"}.get(raw, raw.upper())
            if code not in ISO_ALPHA2:
                return None
            countries.add(code)
    if len(countries) == 1:
        return {"target": target, "country": countries.pop()}
    return None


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
            "주식교환",
        )
    )


def _is_non_mna_self_share_action(
    document: str,
    *,
    report_name: str,
) -> bool:
    """Identify issuer treasury-share actions that do not transfer control."""

    report = _normalize_label(report_name)
    if "공개매수" not in report:
        return False
    text = _normalize_label(_clean_html(document))
    has_self_share = any(
        term in text
        for term in (
            "자기주식",
            "자사주",
            "발행회사의자기주식",
            "회사가자기주식을",
        )
    )
    if not has_self_share:
        return False
    has_control_transaction = any(
        term in text
        for term in (
            "경영권확보",
            "경영권인수",
            "최대주주변경",
            "지배권확보",
            "자진상장폐지",
            "상장폐지목적",
        )
    )
    if has_control_transaction:
        return False
    return any(
        term in text
        for term in (
            "소각",
            "주주환원",
            "임직원보상",
            "성과보상",
            "주식매수선택권",
            "우리사주",
            "자기주식취득",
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


def _html_rows(document: str, *, continued_rows: set[int] | None = None) -> list[list[str]]:
    # Retain the explicit scope of a spanning role cell without duplicating
    # it into data columns used by price, correction and party parsers.
    remaining = 0
    rows: list[list[str]] = []
    token_pattern = re.compile(
        r"<tr\b[^>]*>(?P<row>.*?)</tr>|(?P<table_end></table\s*>)|(?P<boundary></?(?:table|tbody|thead|tfoot)\b[^>]*>)",
        flags=re.IGNORECASE | re.DOTALL,
    )
    for match in token_pattern.finditer(document):
        if match.group("boundary") or match.group("table_end"):
            remaining = 0
            if not match.group("table_end"):
                continue
            # Preserve table scope so a ``정정 후`` header cannot affect rows
            # from an unrelated table later in the same DART document.
            if rows and rows[-1]:
                rows.append([])
            continue
        row_html = match.group("row") or ""
        cells = [
            _clean_html(cell)
            for _, cell in re.findall(r"<(td|th|te|tu)\b[^>]*>(.*?)</\1>", row_html, flags=re.IGNORECASE | re.DOTALL)
        ]
        if continued_rows is not None:
            if not any(cells):
                remaining = 0
            elif remaining:
                continued_rows.add(len(rows))
                remaining -= 1
            else:
                first = re.match(r"\s*<(?:td|th|te|tu)\b([^>]*)>", row_html, re.I)
                if first and (span := re.search(
                    r"""\srowspan\s*=\s*(["']?)([1-9]\d?)\1(?=\s|$)""", first[1], re.I,
                )):
                    remaining = int(span[2]) - 1
        if any(cells):
            # Column positions are meaningful in before/after correction
            # tables. Dropping an empty after-cell shifts the reason into it.
            rows.append(cells)
    return rows


def _html_blocks(document: str) -> list[str]:
    blocks = re.findall(r"<(td|te|tu|p)\b[^>]*>(.*?)</\1>", document, flags=re.IGNORECASE | re.DOTALL)
    return [value for _, block in blocks if (value := _clean_html(block))]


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
    # 12/02-03: "우리금융지주(대한민국)", "전진건설로봇 주식회사 (대한민국)",
    # "한라글로벌해운(주) (예정)", "메타바이오메드(이하 \"대상회사\")": a
    # nationality, a planned-entity note or a defined term is no part of the name.
    for _ in range(2):
        value = re.sub(r"\s*\(\s*(?:대한민국|한국|Republic\s+of\s+Korea|Korea|예정|가칭|설립\s*예정|신설\s*예정|이하[^)]*)\s*\)\s*$",
                       "", value, flags=re.IGNORECASE)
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
    if _is_dart_schema_label(normalized):
        return ""
    if any(marker in normalized for marker in MERGER_ROLE_MARKERS):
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
            "직위명",
            "취득일자",
            "처분일자",
            "계약체결일",
            "효력발생일",
            "합병기일",
        )
    ):
        return ""
    if normalized in {
        "껍데기만",
        "보유한",
        "거론되는",
        "제시했다",
        "취득한",
        "처분한",
        "사실상",
        "여부",
    }:
        return ""
    if re.search(r"[가-힣]", value) and len(value.split()) > 5:
        return ""
    if normalized in {"대한민국", "한국", "스위스", "미국", "일본", "중국", "영국", "네덜란드"}:
        return ""
    return value


def _is_dart_schema_label(normalized: str) -> bool:
    """Return whether a cell is a DART field label rather than a party name."""

    if normalized in DART_SCHEMA_LABEL_TERMS:
        return True
    # Rows of the "최근 거래 내역" relationship table (11/26 대한광통신 merger
    # filing: seller "채권", "매출거래") are not counterparties.
    if re.fullmatch(r"(?:채권|채무|매출|매입|매출거래|매입거래|채권채무|거래내역|기타거래|자금거래|자산거래|기타수익거래|기타비용거래)", normalized):
        return True
    return bool(
        re.fullmatch(
            r"(?:양수도|양수|양도|취득|처분)(?:예정)?주식수(?:주)?"
            r"|(?:양수|양도|취득|처분|거래)(?:금액|가액|대금)(?:원[a-z]?)?"
            r"|(?:공개매수가격|공개매수대금)(?:대상회사)?|금액원"
            r"|(?:양수|양도|취득|처분|거래|계약|합병)(?:예정)?(?:년도|연도|일자|일|기간)",
            normalized,
        )
    )


def is_dart_schema_label_value(value: object) -> bool:
    """Return whether an arbitrary parsed value is a DART field label."""

    return _is_dart_schema_label(_normalize_label(str(value or "")))


def _is_company_field_boundary(value: str) -> bool:
    """Return whether a cell starts a new field after a company-name field."""

    normalized = _normalize_label(value)
    return any(
        normalized == term or normalized.startswith(term)
        for term in COMPANY_FIELD_BOUNDARY_TERMS
    )


def _inline_merger_role_party(value: str) -> tuple[str, str] | None:
    """Parse only a self-contained ``company (merger role)`` value.

    DART notes also contain prose such as ``합병법인(존속회사)인 A사는
    피합병법인(소멸회사)인 B사...``. Searching inside that sentence turns
    role labels and sentence fragments into companies, so narrative blocks
    deliberately fail this full-value match.
    """

    match = re.fullmatch(
        r"\s*(?:[-·]\s*|\(\s*\d+\s*\)\s*)?"
        r"(?:합병\s*(?:전|후)\s*[:：]\s*)?"
        r"(?P<company>[가-힣A-Za-z0-9&.·㈜()\- ]{2,80}?)\s*"
        r"\((?P<role>합병회사|피합병회사|존속회사|소멸회사|"
        r"합병존속회사|합병소멸회사)\)\s*[.,;]?\s*",
        value,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    company = _clean_company_value(match.group("company"))
    if not company:
        return None
    role_label = match.group("role")
    role = (
        "surviving_company"
        if "존속" in role_label
        else "dissolving_company"
        if "소멸" in role_label
        else "merger_party"
    )
    return role, company


def _explicit_full_disposal_target(document: str) -> str:
    """Recover a target only from an explicit all-shares disposal sentence."""

    pattern = re.compile(
        r"당사가\s+(?:보유한|보유하고\s+있는)\s+"
        r"(?P<company>[가-힣A-Za-z0-9&.·㈜()\- ]{2,80}?)\s+"
        r"주식\s+전부(?:를|을)\s+(?:처분|양도)",
        flags=re.IGNORECASE,
    )
    for block in _html_blocks(document):
        match = pattern.search(block)
        if not match:
            continue
        company = _clean_company_value(match.group("company"))
        if company:
            return company
    return ""


def _party_quality(value: str) -> tuple[int, int]:
    normalized = value.lower()
    legal_suffix = bool(
        re.search(r"(?:주식회사|㈜|\(주\)|\b(?:ag|ltd\.?|inc\.?|corp\.?)$)", normalized, flags=re.IGNORECASE)
    )
    return (1 if legal_suffix else 0, -len(value))


def _extract_transaction_value(rows: list[list[str]]) -> str:
    # Both public value and history facts must use the same current column.
    # Reading the cell immediately after the label selects ``정정 전`` in a
    # correction table and disagrees with the material transaction amount.
    fields = _extract_transaction_material_fields(rows, parties=[], role_values={})
    value = str(fields.get("transaction_amount") or "")
    return value if re.search(r"\d", value) else ""


def _extract_transaction_material_fields(
    rows: list[list[str]],
    *,
    parties: list[str],
    role_values: dict[str, list[str]],
) -> dict[str, Any]:
    """Extract stable, labeled deal facts suitable for correction diffs."""

    result: dict[str, Any] = {}
    correction_after_column: int | None = None
    currency_unit = ""
    for cells in rows:
        if not cells:
            correction_after_column = None
            continue
        unit_match = re.fullmatch(r"\(?\s*단위\s*[:：]\s*(백만\s*원|천\s*원|억\s*원|원)\s*\)?", " ".join(cells).strip())
        if unit_match:
            currency_unit = re.sub(r"\s+", "", unit_match.group(1))
            continue
        row_after_column = _correction_after_column([cells])
        if row_after_column is not None:
            correction_after_column = row_after_column
            continue
        # In a correction table only the item column labels the fact. A
        # sentence in the old-value column can mention other terms (such as
        # "4 years after closing" in an option period) without revising them.
        labels = cells[:1] if correction_after_column is not None else cells[:-1]
        for index, label in enumerate(labels):
            normalized_label = _normalize_label(label)
            field = next(
                (
                    field_name
                    for field_name, label_terms in MATERIAL_FIELD_LABELS.items()
                    if any(term in normalized_label for term in label_terms)
                ),
                None,
            )
            if not field:
                continue
            value = ""
            if correction_after_column is not None:
                if correction_after_column < len(cells) and correction_after_column > index:
                    value = _clean_material_value(cells[correction_after_column])
                # An empty/deleted/missing new value is not permission to
                # reuse the old value (or the correction-reason column).
            else:
                value = _next_material_value(cells, index + 1)
            if not value:
                continue
            if field in {"transaction_amount", "share_count", "holding_ratio"}:
                # A missing TE/TU value must never turn the next TD label
                # (for example 소유주식수(주)) into a numeric deal fact.
                if not re.match(r"^[+−-]?\d", value):
                    continue
                if field == "share_count" and not re.fullmatch(r"[\d,]+(?:\.\d+)?\s*(?:주|좌)?", value):
                    continue
            if field == "transaction_amount" and re.fullmatch(r"[\d,]+(?:\.\d+)?", value):
                label_unit = re.search(r"\((백만\s*원|천\s*원|억\s*원|원)\)", label)
                unit = re.sub(r"\s+", "", label_unit.group(1)) if label_unit else currency_unit
                multiplier = {"백만원": 1_000_000, "천원": 1_000, "억원": 100_000_000}.get(unit)
                if multiplier:
                    value = format(Decimal(value.replace(",", "")) * multiplier, "f")
            # Prefer the first explicit value for a field. DART correction
            # tables commonly repeat the same label in explanatory footnotes.
            result.setdefault(field, value)

    targets = role_values.get("target") or role_values.get("merger_party") or []
    if targets:
        result["target"] = targets[0]
    if parties:
        result["parties"] = list(parties)
    return result


def _correction_after_column(rows: list[list[str]]) -> int | None:
    """Return the ``정정 후`` column used by DART correction summary tables."""

    for cells in rows:
        normalized = [_normalize_label(value) for value in cells]
        if not any(value in {"정정전", "정정전내용"} for value in normalized):
            continue
        for index, value in enumerate(normalized):
            if value in {"정정후", "정정후내용"}:
                return index
    return None


def _clean_material_value(raw_value: str) -> str:
    value = re.sub(r"\s+", " ", raw_value).strip(" .,:;|")
    normalized = _normalize_label(value)
    if not normalized or _is_dart_schema_label(normalized):
        return ""
    if normalized in {"삭제", "항목삭제", "내용삭제", "기재삭제", "삭제함", "공란", "미기재"}:
        return ""
    if normalized in {
        term
        for terms in MATERIAL_FIELD_LABELS.values()
        for term in terms
    }:
        return ""
    if any(
        term in normalized
        for term in (
            "해당사항없음",
            "기재정정",
            "참고하시기바랍니다",
            "상기내용은",
            "정정전",
            "정정후",
            "정정사유",
        )
    ):
        return ""
    if len(value) > 300:
        return ""
    return value


def _next_material_value(cells: list[str], start: int) -> str:
    for raw_value in cells[start:]:
        value = _clean_material_value(raw_value)
        if value:
            return value
    return ""


def _transaction_type(report_name: str) -> str:
    normalized = _normalize_label(report_name)
    if "공개매수" in normalized:
        return "take-private"
    if "자산양수도" in normalized:
        return "asset-transfer"
    if any(term in normalized for term in ("최대주주변경", "주식양수도")):
        return "control-transfer"
    if "주식교환" in normalized or "주식이전" in normalized:
        return "acquisition"
    if "합병" in normalized:
        return "merger"
    if any(term in normalized for term in ("양수", "취득")):
        return "acquisition"
    if any(term in normalized for term in ("양도", "처분")):
        return "sale"
    return "transaction"


def _has_internal_merger_evidence(
    document: str,
    *,
    issuer: str,
    role_values: dict[str, list[str]],
) -> bool:
    """Recognize ownership linking the actual merger counterparties."""

    merger_parties = [issuer]
    for role in ("merger_party", "surviving_company", "dissolving_company"):
        merger_parties.extend(role_values.get(role) or [])
    party_keys = {
        key
        for value in merger_parties
        if (key := _company_key(str(value)))
    }
    if len(party_keys) < 2:
        return False

    ownership_terms = tuple(_normalize_label(term) for term in (
        "완전자회사",
        "100%자회사",
        "주식을100%소유",
        "주식을100%보유",
        "지분을100%소유",
        "지분100%를소유",
        "발행주식총수를소유",
    ))
    issuer_key = _company_key(issuer)
    counterpart_keys = party_keys.difference({issuer_key})
    for cells in _html_rows(document):
        evidence = _normalize_label(" ".join(cells))
        if not any(term in evidence for term in ownership_terms):
            continue
        has_relationship_label = any(
            term in evidence
            for term in (
                "회사와의관계",
                "발행회사와의관계",
                "계열회사와의관계",
                "소유관계",
            )
        )
        if (
            has_relationship_label
            and any(key in evidence for key in counterpart_keys)
        ):
            return True

    # Narrative ownership evidence is accepted only when the same block names
    # at least two merger parties. A 1:0 ratio or an unrelated subsidiary
    # mentioned elsewhere in the filing is not sufficient.
    for block in _html_blocks(document):
        evidence = _normalize_label(block)
        if not any(term in evidence for term in ownership_terms):
            continue
        if sum(key in evidence for key in party_keys) >= 2:
            return True
    return False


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
