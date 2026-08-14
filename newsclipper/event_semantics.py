from __future__ import annotations

import re


def compact_event_text(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def is_fund_closing_context(value: str) -> bool:
    """Return whether ``closing`` refers to a fund raise, not a deal close."""

    compact = compact_event_text(value)
    if "클로징" not in compact and not re.search(r"\bfundclos(?:e|ing)\b", compact):
        return False
    return bool(
        re.search(
            r"(?:블라인드)?펀드(?:레이징)?.{0,40}클로징"
            r"|클로징.{0,40}(?:블라인드)?펀드(?:레이징)?"
            r"|\bfund.{0,20}clos(?:e|ing)\b",
            compact,
            flags=re.IGNORECASE,
        )
    )


def has_explicit_transaction_price_context(value: str) -> bool:
    """Return whether text directly labels an amount as the deal price."""

    compact = compact_event_text(value)
    return bool(
        re.search(
            r"(?:거래대금|거래금액|매매대금|양수도대금|양수가액|양도가액|"
            r"인수대금|매각대금|인수가|매각가|공개매수가|주당)"
            r".{0,18}\d"
            r"|\d[\d,.]*(?:조|억|만|천|백)?원(?:에|으로)(?:인수|매각|양수|양도)",
            compact,
            flags=re.IGNORECASE,
        )
    )


def has_non_transaction_amount_context(value: str) -> bool:
    """Return whether a nearby amount describes financing or another metric."""

    if has_explicit_transaction_price_context(value):
        return False
    compact = compact_event_text(value)
    if any(
        term in compact
        for term in (
            "펀드클로징",
            "펀드결성",
            "펀드규모",
            "펀드레이징",
            "재무벽",
            "재무부담",
            "자금부담",
            "인수재원",
            "인수금융",
            "인수실탄",
            "매각실탄",
            "이혼자금",
            "재산분할",
            "위자료",
            "개인자금",
            "상속세",
            "증여세",
            "대출",
            "차입",
            "브릿지론",
            "담보대출",
            "기업가치",
            "몸값",
            "희망가",
            "예상가",
            "시장추정",
            "거론",
            "비싸다",
            "통할까",
            "가격부담",
            "평가차익",
            "평가이익",
            "과징금",
            "배당",
            "장기자금",
        )
    ) or bool(re.search(r"\d+호펀드", compact)):
        return True

    # Amounts in an M&A-adjacent article are often operating metrics rather
    # than consideration.  Keep this scoped to an amount and an explicit
    # metric label so company names such as ``자산운용`` do not accidentally
    # hide a genuine acquisition price.
    metric = (
        r"(?:총자산|자산규모|운용자산|영업손실|영업이익|순손실|순이익|"
        r"매출액?|플랫폼거래액|누적거래액|연간거래액|총거래액|gmv|"
        r"선수영입예산|영입예산|이적료)"
    )
    amount = r"\d[\d,.]*(?:조|억|만|천|백)?(?:원|달러)?"
    return bool(
        re.search(rf"{metric}.{{0,18}}{amount}|{amount}.{{0,18}}{metric}", compact)
        # Headlines also abbreviate GMV as ``7조 거래 플랫폼`` without the
        # word ``거래액``.  This describes platform throughput, not IPO or
        # M&A consideration.
        or re.search(rf"{amount}.{{0,6}}거래플랫폼", compact)
    )


def has_confirmed_regulatory_approval(value: str) -> bool:
    """Distinguish an approval outcome from an application or wait state."""

    compact = compact_event_text(value)
    approval_terms = (
        "기업결합최종승인",
        "기업결합조건부승인",
        "기업결합승인",
        "결합최종승인",
        "결합조건부승인",
        "결합승인",
        "조건부승인",
        "인수승인",
        "합병승인",
    )
    pending_suffixes = (
        "신청",
        "요청",
        "심사",
        "대기",
        "기다",
        "지연",
        "예정",
        "추진",
        "검토",
        "가능성",
        "전망",
        "예상",
        "관측",
        "여부",
        "필요",
        "전",
    )
    for term in approval_terms:
        start = 0
        while True:
            index = compact.find(term, start)
            if index < 0:
                break
            suffix = compact[index + len(term) : index + len(term) + 12]
            suffix = re.sub(r"^(?:을|를|이|가|은|는)", "", suffix)
            if not any(suffix.startswith(value) for value in pending_suffixes):
                return True
            start = index + len(term)
    return False


def tax_reform_policy_topic(title: str) -> str:
    """Return a conservative topic for inheritance-related tax reform news."""

    compact = compact_event_text(title)
    if any(
        term in compact
        for term in (
            "가업상속공제",
            "가업승계",
            "제3자승계",
            "사후관리기간",
        )
    ):
        return "business-succession-deduction"
    if any(
        term in compact
        for term in (
            "주가누르기",
            "저pbr",
            "할증과세",
            "상속증여세평가",
            "상속·증여세평가",
        )
    ):
        return "inheritance-valuation"
    if any(
        term in compact
        for term in (
            "상속세율",
            "상속세최고세율",
            "상속세율완화",
        )
    ):
        return "inheritance-tax-rate"
    return ""


def is_tax_reform_policy_title(title: str) -> bool:
    return bool(tax_reform_policy_topic(title))
