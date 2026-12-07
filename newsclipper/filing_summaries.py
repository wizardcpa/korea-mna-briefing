"""Public descriptions for terms explicitly identified by the filing's form."""

import json
import re
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from newsclipper.models import NewsItem


def filing_terms(rows: list[list[str]], report: str) -> dict:
    """Extract the business and buyer, or an exercised call on additional shares."""
    if "정정" in report or "철회" in report:
        return {}
    business, buyer, won_amounts = set(), set(), set()
    call_exercised = False
    for cells in rows:
        if len(cells) < 2:
            continue
        label = re.sub(r"^[\s\d.)]+|\s+", "", cells[0])
        value = cells[1].strip()
        for amount_label, amount_value in zip(cells, cells[1:]):
            if re.fullmatch(r"(?:[\d.]+)?(?:양도가액|취득금액)\(원\)", re.sub(r"\s+", "", amount_label)):
                if re.fullmatch(r"[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+", amount_value.strip()):
                    won_amounts.add(amount_value.strip().replace(",", ""))
        if "영업양도" in report:
            if label == "양도영업" and re.fullmatch(r"[\w·()/ -]{2,60}", value) and value != "해당사항 없음":
                business.add(value)
            if label in {"양수법인", "양수법인(회사와의관계)"}:
                name = re.sub(r"\s*\((?:기타|계열회사|관계회사|해당사항\s*없음)\)\s*$", "", value)
                name = re.sub(r"^(?:유한회사|주식회사|㈜|\(주\))\s*", "", name)
                if re.fullmatch(r"[\w&·. -]{2,60}", name) and name not in {"해당사항 없음", "해당없음", "미정"}:
                    buyer.add(name)
        elif ("타법인주식" in report and "투자판단" in label
              and re.search(r"콜옵션\s*\)?\s*(?:을|를)?\s*행사(?:하여|해|함에\s*따라)[^.\n]{0,160}"
                            r"추가\s*취득(?:하는\s*(?:건|거래)|하기로|을?\s*결정|하였|했|합니다)", value)):
            call_exercised = True
    if len(won_amounts) != 1:
        return {}
    won = won_amounts.pop()
    if call_exercised:
        return {"kind": "exercised_call", "won": won}
    if len(business) == len(buyer) == 1:
        return {"kind": "business_sale", "business": business.pop(), "buyer": buyer.pop(), "won": won}
    return {}


@lru_cache(maxsize=1)
def _archived_forms() -> dict:
    path = Path(__file__).resolve().parents[1] / "config" / "verified-filing-rows.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _display_terms(filing: NewsItem, fields: dict, report: str) -> dict:
    if "dart_filing_summary_terms" in filing.metadata:
        terms = filing.metadata["dart_filing_summary_terms"]
        return terms if isinstance(terms, dict) else {}
    # Older snapshots omitted these rows. Match the receipt, legal issuer,
    # report, and retained fields before reading the verified table excerpt.
    meta = filing.metadata
    source = _archived_forms().get(str(meta.get("receipt_no", "")))
    if (not source or filing.url != source["source"] or meta.get("corp_code") != source["corp_code"]
            or filing.title.partition(" - ")[0] != source["issuer"] or report != source["report"]
            or any(fields.get(k) != v for k, v in source["matches"].items())):
        return {}
    return filing_terms(source["rows"], report)


def _display_amount(raw: object) -> str:
    if not isinstance(raw, str) or not re.fullmatch(r"[1-9][0-9]{0,23}", raw):
        return ""
    won = int(raw)
    eok = Decimal(won) / 100_000_000
    if eok < 1:
        return f"{won:,}원"
    rounded = eok.quantize(Decimal("0.1"))
    return ("약 " if eok != rounded else "") + f"{rounded:,f}".removesuffix(".0") + "억 원"


_DATE = r"\d{4}\s*[-.년]\s*\d{1,2}\s*[-.월]\s*\d{1,2}\s*일?"


def _display_date(raw: str) -> str:
    try:
        return date(*map(int, re.findall(r"\d+", raw))).isoformat().replace("-", ".")
    except (ValueError, TypeError):
        return ""


def _option_window(value: str) -> str:
    match = re.search(rf"행사\s*시기\s*[:：]\s*({_DATE})\s*[~∼～]\s*({_DATE})", value)
    if match and (start := _display_date(match[1])) and (end := _display_date(match[2])) and start <= end:
        return f"{start}~{end}"
    return ""


def option_correction_terms(meta: dict) -> list[tuple[str, str]]:
    """Pair each visible change with the revised term used for history comparison."""
    options, agreements = set(), set()
    rows = meta.get("dart_correction_changes")
    for change in rows if isinstance(rows, list) else ():
        if not isinstance(change, dict):
            continue
        label = str(change.get("item") or "")
        before, after = (str(change.get(k) or "") for k in ("before", "after"))
        if "풋옵션" in label:
            old = re.search(r"행사\s*시기\s*[:：]\s*(거래\s*종결일로부터\s*\d+\s*년\s*경과\s*후)", before)
            prior = old[1] if old else _option_window(before)
            current = _option_window(after)
            if prior and current and prior != current:
                options.add((f"풋옵션 행사기간 {prior}→{current}", "condition:put-option-period:" + current))
        if "기타" in label or "계약기간" in label:
            match = re.search(rf"합작투자\s*계약기간\s*[:：]\s*({_DATE})\s*까지로?\s*연장", after)
            if match and match[0] not in before and (end := _display_date(match[1])):
                agreements.add((f"합작계약 {end}까지 연장", "condition:joint-venture-end:" + end))
    return [next(iter(group)) for group in (options, agreements) if len(group) == 1]


def is_misread_option_date(metadata: dict, value: object) -> bool:
    """Old archives sometimes used the option paragraph as a closing-date value."""
    if not isinstance(value, str) or not re.search(r"옵션.{0,40}행사\s*시기\s*[:：]", value):
        return False
    rows = metadata.get("dart_correction_changes")
    return isinstance(rows, list) and any(
        isinstance(row, dict) and "풋옵션" in str(row.get("item") or "")
        and isinstance(after := row.get("after"), str) and len(after) > 16 and value.startswith(after)
        for row in rows
    )


def filing_summary(filing: NewsItem) -> tuple[str, dict]:
    """Return the headline and the filed values actually printed in that headline."""
    if filing.origin != "dart":
        return "", {}
    issuer, _, report = filing.title.partition(" - ")
    report = re.sub(r"\s+", "", report)
    fields = filing.metadata.get("transaction_material_fields")
    if not issuer or not isinstance(fields, dict):
        return "", {}
    target = fields.get("target")
    if "정정" in report:
        if (isinstance(target, str) and target
                and any(label.startswith("풋옵션") for label, _ in option_correction_terms(filing.metadata))):
            return f"{issuer}, {target} 풋옵션 행사기간 변경", {"target": target}
        return "", {}
    if not any(form in report for form in ("영업양도", "타법인주식")):
        return "", {}
    terms = _display_terms(filing, fields, report)
    if terms.get("won") != str(fields.get("transaction_amount") or "").replace(",", ""):
        return "", {}
    amount = _display_amount(terms.get("won"))
    if not amount:
        return "", {}
    # A rounded price is visible but its undisplayed exact amount cannot
    # count as delivered. Keep the original official value for exact matches.
    visible = {} if amount.startswith("약 ") else {"transaction_amount": fields["transaction_amount"]}
    if terms.get("kind") == "business_sale":
        business, buyer = terms.get("business"), terms.get("buyer")
        if not all(isinstance(v, str) and v.strip() for v in (business, buyer)):
            return "", {}
        title = f"{issuer}, {business} 양도 결정…양수인 {buyer} · {amount}"
        return title, {**visible, "buyer": buyer, "business_scope": business}
    if terms.get("kind") == "exercised_call" and isinstance(target, str) and target:
        target = re.sub(r"(?:㈜|\(주\))?\s*\(구\s*[.·:]?[^()]*\)$", "", target)
        ratio = str(fields.get("holding_ratio") or "").removesuffix("%")
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,8})?", ratio) and 0 < Decimal(ratio) <= 100:
            title = f"{issuer}, 콜옵션 행사로 {target} 주식 {amount} 추가 취득 결정…취득 후 지분율 {ratio}%"
            return title, {**visible, "target": target, "holding_ratio": fields["holding_ratio"], "exercised_call": True}
    return "", {}


def filing_summary_title(filing: NewsItem) -> str:
    return filing_summary(filing)[0]
