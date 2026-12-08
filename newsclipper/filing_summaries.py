"""Public descriptions for terms explicitly identified by the filing's form."""

import re
from datetime import date
from decimal import Decimal

from newsclipper.models import NewsItem
from newsclipper.filing_parties import filed_merger


def filing_terms(rows: list[list[str]], report: str, *, evidence_rows: list | None = None) -> dict:
    """Extract the business and buyer, or an exercised call on additional shares."""
    if "정정" in report or "철회" in report:
        return {}
    business, buyer, won_amounts = set(), set(), set()
    supporting_rows = []
    share_rows = []
    share_values = {"count": set(), "ratio": set()}
    existing_shares = False
    call_exercised = False
    for index, cells in enumerate(rows):
        if len(cells) < 2:
            continue
        label = re.sub(r"^[\s\d.)]+|\s+", "", cells[0])
        value = cells[1].strip()
        if "타법인주식" in report and re.search(r"(?:양수|취득)결정", report):
            existing_shares |= ((label == "취득방법" and bool(re.fullmatch(r"전환사채\s*대용납입|현금\s*취득\s*\(구주(?:취득|매수)\)", value)))
                                or (label == "양수목적" and bool(re.search(r"지분\s*(?:인수|양수)", value))))
            if label in {"취득방법", "양수목적"}:
                share_rows.append(cells[:2])
            for name, val in zip(cells, cells[1:]):
                key = re.sub(r"\s+", "", name)
                if key in {"양수주식수(주)", "취득주식수(주)"} and re.fullmatch(r"[\d,]+", val):
                    share_values["count"].add(val)
                    share_rows.append([name, val])
                preceding = rows[index - 1] if index else []
                if (key == "지분비율(%)" and re.fullmatch(r"\d+(?:\.\d+)?", val) and preceding
                        and re.search(r"(?:취득|양수)후소유주식수및지분비율", re.sub(r"\s+", "", preceding[0]))):
                    share_values["ratio"].add(val)
                    share_rows.extend([preceding, [name, val]])
        for amount_label, amount_value in zip(cells, cells[1:]):
            if re.fullmatch(r"(?:[\d.]+)?(?:양도가액|취득금액|양수금액)\(원\)(?:\(A\))?", re.sub(r"\s+", "", amount_label)):
                if re.fullmatch(r"[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+", amount_value.strip()):
                    won_amounts.add(amount_value.strip().replace(",", ""))
                    supporting_rows.append([amount_label, amount_value])
        if "영업양도" in report:
            if label == "양도영업" and re.fullmatch(r"[\w·()/ -]{2,60}", value) and value != "해당사항 없음":
                business.add(value)
                supporting_rows.append(cells[:2])
            if label in {"양수법인", "양수법인(회사와의관계)"}:
                name = re.sub(r"\s*\((?:기타|계열회사|관계회사|해당사항\s*없음)\)\s*$", "", value)
                name = re.sub(r"^(?:유한회사|주식회사|㈜|\(주\))\s*", "", name)
                if re.fullmatch(r"[\w&·. -]{2,60}", name) and name not in {"해당사항 없음", "해당없음", "미정"}:
                    buyer.add(name)
                    supporting_rows.append(cells[:2])
        elif ("타법인주식" in report and "투자판단" in label
              and re.search(r"콜옵션\s*\)?\s*(?:을|를)?\s*행사(?:하여|해|함에\s*따라)[^.\n]{0,160}"
                            r"추가\s*취득(?:하는\s*(?:건|거래)|하기로|을?\s*결정|하였|했|합니다)", value)):
            call_exercised = True
            supporting_rows.append(cells[:2])
    if len(won_amounts) != 1:
        return {}
    won = won_amounts.pop()
    if call_exercised:
        terms = {"kind": "exercised_call", "won": won}
    elif existing_shares and all(len(values) == 1 for values in share_values.values()):
        terms = {"kind": "equity_purchase", "won": won, "share_count": share_values["count"].pop(),
                 "holding_ratio": share_values["ratio"].pop()}
        supporting_rows.extend(share_rows)
    elif len(business) == len(buyer) == 1:
        terms = {"kind": "business_sale", "business": business.pop(), "buyer": buyer.pop(), "won": won}
    else:
        return {}
    if evidence_rows is not None:
        evidence_rows.extend(supporting_rows)
    return terms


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


def _corrected_acquisition(filing, issuer, target, fields):
    roles = filing.metadata.get("transaction_party_roles") or {}
    if not isinstance(target, str) or roles.get("target") != [target] or not target.strip():
        return "", {}
    changes = filing.metadata.get("dart_correction_changes") or []
    reason = str(filing.metadata.get("dart_correction_reason", ""))
    if (re.search(r"주식\s*취득\s*완료.{0,12}확정|주식\s*취득\s*완료에\s*따른", reason)
            and any("취득 완료" in str(row.get("after") or "") for row in changes)
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(fields.get("closing_date", "")))):
        ratio = str(fields.get("holding_ratio", ""))
        if re.fullmatch(r"\d+(?:\.\d+)?", ratio) and 0 < Decimal(ratio) <= 100:
            name = re.sub(r"㈜\s*\([A-Za-z][^()]+\)$", "", target).strip()
            return (f"{issuer}, {name} 주식 취득 완료…확정 지분율 {ratio}%",
                    {"target": name, "holding_ratio": ratio, "completed_purchase": True})
    for row in changes:
        if (re.sub(r"\s+", "", str(row.get("item", ""))) == "취득예정일자"
                and re.fullmatch(_DATE, str(row.get("before", ""))) and _display_date(row["before"])
                and row.get("after") == fields.get("closing_date")
                and row.get("after") in {"미정", "추후 확정 예정"} and re.search(r"일정\s*변경|지연|연기", reason)):
            old_date = _display_date(row["before"])
            return (f"{issuer}, {target} 주식 취득 예정일 {old_date}에서 미정으로 변경",
                    {"target": target, "deferred_from": old_date})
    return "", {}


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
        if "타법인주식" in report and "취득결정" in report:
            headline, visible = _corrected_acquisition(filing, issuer, target, fields)
            if headline:
                return headline, visible
        if (isinstance(target, str) and target
                and any(label.startswith("풋옵션") for label, _ in option_correction_terms(filing.metadata))):
            return f"{issuer}, {target} 풋옵션 행사기간 변경", {"target": target}
        return "", {}
    if merger := filed_merger(filing):
        effective = _display_date(str(fields.get("effective_date", "")))
        if effective and re.fullmatch(_DATE, str(fields.get("effective_date", ""))):
            return (f"{issuer}, {merger[1]} 합병 결정…합병기일 {effective}",
                    {"target": merger[1], "effective_date": fields["effective_date"]})
    if not any(form in report for form in ("영업양도", "타법인주식")):
        return "", {}
    terms = filing.metadata.get("dart_filing_summary_terms")
    if not isinstance(terms, dict) or terms.get("won") != str(fields.get("transaction_amount") or "").replace(",", ""):
        return "", {}
    amount = _display_amount(terms.get("won"))
    if not amount:
        return "", {}
    # A rounded price is visible but its undisplayed exact amount cannot
    # count as delivered. Keep the original official value for exact matches.
    visible = {} if amount.startswith("약 ") else {"transaction_amount": fields["transaction_amount"]}
    if terms.get("kind") == "equity_purchase":
        if (not isinstance(target, str) or (filing.metadata.get("transaction_party_roles") or {}).get("target") != [target]
                or not all(terms.get(key) and terms[key] == fields.get(key) for key in ("share_count", "holding_ratio"))):
            return "", {}
        count, ratio = terms["share_count"], terms["holding_ratio"]
        if not re.fullmatch(r"\d{1,3}(?:,\d{3})*|\d+", count) or not re.fullmatch(r"\d+(?:\.\d+)?", ratio):
            return "", {}
        if int(count.replace(",", "")) <= 0 or not 0 < Decimal(ratio) <= 100:
            return "", {}
        visible.update(target=target, share_count=count, holding_ratio=ratio)
        title = f"{issuer}, {target} {count}주 {amount}에 취득 결정…취득 후 지분율 {ratio}%"
        closing = str(fields.get("closing_date") or "")
        if re.fullmatch(_DATE, closing) and (planned := _display_date(closing)):
            title += f" · 취득 예정일 {planned}"
            visible["closing_date"] = closing
        return title, visible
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
