"""Public descriptions for terms explicitly identified by the filing's form."""

import re
from datetime import date
from decimal import Decimal

from newsclipper.models import NewsItem
from newsclipper.filing_parties import filed_merger, is_form_label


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
    if eok >= 10_000:
        # 12/09 삼성전자 19,019,882,141,651원: "약 19조 199억 원", not "약 190,198.8억 원".
        whole = int(eok.quantize(Decimal("1")))
        trillions, rest = divmod(whole, 10_000)
        return ("약 " if Decimal(whole) != eok else "") + f"{trillions}조" + (f" {rest:,}억" if rest else "") + " 원"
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


_NATIONALITY_SUFFIX = re.compile(
    r"\s*\((?:대한민국|한국|미국|일본|중국|홍콩|대만|싱가포르|베트남|인도네시아|인도|태국|말레이시아|필리핀|"
    r"영국|독일|프랑스|네덜란드|스위스|스웨덴|이탈리아|스페인|헝가리|폴란드|체코|룩셈부르크|아일랜드|"
    r"캐나다|멕시코|브라질|호주|케이맨(?:\s*제도)?|버뮤다|아랍에미리트|UAE)\)$"
)
_AFFILIATE = re.compile(r"종속|자회사|계열")


def _legal_name(value: object) -> str:
    name = re.sub(r"^(?:주식회사|유한회사|㈜|\(주\))\s*|\s*(?:주식회사|유한회사|㈜|\(주\))$", "", str(value or "").strip())
    return name if re.fullmatch(r"[가-힣A-Za-z0-9&·.,() -]{2,60}", name) else ""


def _same_legal_name(left: str, right: str) -> bool:
    return re.sub(r"\s+", "", _legal_name(left)).casefold() == re.sub(r"\s+", "", _legal_name(right)).casefold() != ""


def _share_filing_from_fields(filing, issuer, report, target, fields) -> tuple[str, dict]:
    """A share acquisition or disposal headline from the labeled filing fields.

    Only labels with one meaning in the form are shown: the issuer of the
    shares, the price and the planned date. A share count can be the
    issuer's total, so it is left out. A resulting 100% stake is shown only
    when the collector read the issuer's relation to the company and it is
    not an affiliate: 12/01 서진시스템 converted a loan into shares of 텍슨,
    already wholly owned, and "취득 후 지분율 100%" read as a buyout.

    These headlines are display-only and return no printed fields: a filing
    already delivered under its form name, or inside a news card, must not
    become an update merely because its fields are now printed.
    """
    if not re.search(r"타법인주식및출자증권(?:취득|처분|양수|양도)결정", report):
        return "", {}
    roles = filing.metadata.get("transaction_party_roles") or {}
    if not isinstance(target, str) or not isinstance(roles, dict) or roles.get("target") != [target]:
        return "", {}
    name = re.sub(r"\s*(?:㈜|\(주\))\s*$", "", target).strip()
    # The form's "회사명(국적)" cell: 12/01 "위드피에스(대한민국)", and an
    # English name after a Korean one: 12/02 "우리금융지주(Woori Financial
    # Group Inc.)".
    name = _NATIONALITY_SUFFIX.sub("", name).strip()
    name = re.sub(r"^(?P<korean>[^()]*[가-힣][^()]*?)\s*\([A-Za-z][A-Za-z0-9&.,' -]*\)$", r"\g<korean>", name)
    if not _legal_name(name) or is_form_label(name) or _same_legal_name(name, issuer):
        return "", {}
    raw_amount = str(fields.get("transaction_amount") or "")
    if not re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*", raw_amount):
        return "", {}
    amount = _display_amount(raw_amount.replace(",", ""))
    if not amount:
        return "", {}
    buying = bool(re.search(r"취득|양수", report))
    title = f"{issuer}, {name} 주식 {amount}에 {'취득' if buying else '처분'} 결정"
    ratio = str(fields.get("holding_ratio") or "").removesuffix("%")
    # A full disposal can have identical numeric share count and proceeds.
    # Keep the two units visible, but never infer a per-share price.
    receipt = str(filing.metadata.get("receipt_no", ""))
    if (not buying and "처분결정" in report and filing.metadata.get("dart_detail_status") == "ok"
            and re.fullmatch(r"\d{14}", receipt) and fields.get("share_count") == raw_amount
            and filing.metadata.get("transaction_value") == raw_amount
            and re.fullmatch(r"0(?:\.0+)?", ratio) and fields.get("parties") == [issuer, target]):
        shares = int(raw_amount.replace(",", ""))
        title = f"{issuer}, {name} 주식 {shares:,}주 처분 결정 · 공시상 처분 총액 {shares:,}원"
    relation = filing.metadata.get("dart_acquisition_relationship") or {}
    unrelated = isinstance(relation, dict) and "relation" in relation and not _AFFILIATE.search(str(relation["relation"]))
    if buying and unrelated and re.fullmatch(r"100(?:\.0+)?", ratio):
        title += "…취득 후 지분율 100%"
    closing = str(fields.get("closing_date") or "")
    if re.fullmatch(_DATE, closing) and (planned := _display_date(closing)):
        filed = receipt[:8] if re.fullmatch(r"\d{14}", receipt) else ""
        qualifier = "공시상 " if planned.replace(".", "") < filed else ""
        title += f" · {qualifier}{'취득' if buying else '처분'} 예정일 {planned}"
    return title, {}


def _filed_combination(filing, issuer, report, fields) -> tuple[str, dict] | None:
    """Mergers the issuer is absorbed into, completed mergers and share exchanges.

    Display-only, like _share_filing_from_fields.
    """
    if "정정" in report or "철회" in report:
        return None
    roles = filing.metadata.get("transaction_party_roles") or {}
    roles = roles if isinstance(roles, dict) else {}
    effective_raw = str(fields.get("effective_date", ""))
    effective = _display_date(effective_raw) if re.fullmatch(_DATE, effective_raw) else ""
    if "회사합병결정" in report and effective:
        # 12/09 "SK시그넷 - 주요사항보고서(회사합병결정)": the issuer is the
        # company dissolved into SK일렉링크.
        match = re.fullmatch(r"\s*([^:=]+?)\s*:\s*([^:=]+?)\s*=\s*\d+(?:\.\d+)?\s*:\s*\d+(?:\.\d+)?.*",
                             str(fields.get("merger_ratio", "")))
        survivors = [name for name in roles.get("surviving_company") or [] if isinstance(name, str)]
        dissolved = [name for name in roles.get("dissolving_company") or [] if isinstance(name, str)]
        if (match and len(survivors) == 1 and _same_legal_name(match[1], survivors[0])
                and _same_legal_name(match[2], issuer) and len(dissolved) == 1 and _same_legal_name(dissolved[0], issuer)):
            survivor = _legal_name(survivors[0])
            return f"{issuer}, {survivor}에 흡수합병 결정…합병기일 {effective}", {}
    if "합병등종료보고서" in report and effective:
        # 12/09 "사조대림 - 합병등종료보고서(합병)": the merger has been completed.
        parties = [name for name in roles.get("merger_party") or [] if isinstance(name, str)]
        others = [_legal_name(name) for name in parties if not _same_legal_name(name, issuer)]
        if len(parties) == 2 and len(others) == 1 and others[0]:
            return f"{issuer}, {others[0]} 합병 완료 보고…합병기일 {effective}", {}
    if re.search(r"주식교환[ㆍ·]?이전결정", report):
        # 12/09 "롯데렌탈 - 주요사항보고서(주식교환ㆍ이전결정)": 렉시콘코리아홀드코
        # takes the remaining shares for 59,000원 cash each.
        text = str(fields.get("exchange_ratio", ""))
        match = re.match(r"\s*([^:=]+?)\s*:\s*([^:=]+?)\s*=\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)", text)
        if match and _same_legal_name(match[2], issuer) and (parent := _legal_name(match[1])):
            if not _same_legal_name(parent, issuer):
                cash = re.search(r"1주당\s*현금\s*([1-9]\d{0,2}(?:,\d{3})*)\s*원", text)
                final = ord(parent[-1]) - 0xAC00
                particle = "과" if 0 <= final < 11172 and final % 28 else "와"
                title = f"{issuer}, {parent}{particle} 주식교환 결정"
                if cash and "현금교부형" in text:
                    title += f"…현금교부형 1주당 {cash[1]}원"
                else:
                    title += f"…교환비율 {match[3]}:{match[4]}"
                return title, {}
    return None


def corrected_share_schedule(filing: NewsItem) -> tuple[str, dict]:
    """Render one explicit share transfer rescheduling, never a completion."""
    meta = filing.metadata
    if filing.origin != "dart" or not meta.get("dart_is_correction"):
        return "", {}
    issuer, _, form = filing.title.partition(" - ")
    action = re.search(r"타법인주식및출자증권(취득|처분|양수|양도)결정", re.sub(r"\s+", "", form))
    fields, roles = meta.get("transaction_material_fields"), meta.get("transaction_party_roles")
    changes = meta.get("dart_correction_changes")
    if (not action or not isinstance(fields, dict) or not isinstance(roles, dict)
            or not isinstance(changes, list) or not changes or not all(isinstance(c, dict) for c in changes)
            or re.search(r"철회|해제|취소|완료|종결에\s*따른", form + str(meta.get("dart_correction_reason") or ""))):
        return "", {}
    buying = action[1] in {"취득", "양수"}
    target = fields.get("target")
    # A direct acquisition decision can name only the target in the role
    # table. Require the issuer/target pair and a corroborating date change.
    direct = (action[1] == "취득" and meta.get("dart_detail_status") == "ok"
              and meta.get("dart_report_family") == "타법인주식및출자증권취득결정"
              and fields.get("parties") == [issuer, target] and roles == {"target": [target]}
              and re.search(r"선행조건\s*충족에\s*따른\s*취득\s*예정일자?\s*변경",
                            str(meta.get("dart_correction_reason") or "")))
    if direct:
        changes = [c for c in changes if not (
            re.fullmatch(r"기타\s*투자판단과\s*관련한\s*중요사항", str(c.get("item", "")))
            and "취득예정일자" in re.sub(r"\s", "", str(c.get("after", ""))))]
    if (not isinstance(target, str) or not _legal_name(target) or is_form_label(target)
            or _same_legal_name(issuer, target) or roles.get("target") != [target]
            or len(changes) != 1 or (not direct and roles.get("buyer" if buying else "seller") != [issuer])):
        return "", {}
    row = changes[0]
    if re.sub(r"\s+", "", str(row.get("item"))) not in {action[1] + "예정일자", action[1] + "예정일"}:
        return "", {}
    dates = [str(v or "") for v in (row.get("before"), row.get("after"), fields.get("closing_date"))]
    if not all(re.fullmatch(_DATE, v) and _display_date(v) for v in dates):
        return "", {}
    before, after, filed = map(_display_date, dates)
    if before == after or after != filed:
        return "", {}
    kind = "취득" if buying else "처분"
    return (f"{issuer}, {target} 주식 {kind} 예정일 {before}→{after}로 변경",
            {"target": target, "closing_date": fields["closing_date"]})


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
        if (schedule := corrected_share_schedule(filing))[0]:
            return schedule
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
    if combination := _filed_combination(filing, issuer, report, fields):
        return combination
    if not any(form in report for form in ("영업양도", "타법인주식")):
        return "", {}
    terms = filing.metadata.get("dart_filing_summary_terms")
    if not isinstance(terms, dict):
        # 12/09: none of the eight share filings carried document terms, so
        # every card showed the bare form name. The labeled official fields
        # still identify the target, price and dates.
        return _share_filing_from_fields(filing, issuer, report, target, fields)
    if terms.get("won") != str(fields.get("transaction_amount") or "").replace(",", ""):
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
