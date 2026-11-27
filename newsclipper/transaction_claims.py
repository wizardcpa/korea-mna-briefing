"""Local, auditable amount roles; values in different roles are not deal prices.

This parser deliberately does not convert currencies or infer an undisclosed
price. Consumers must still bind claims to a verified transaction and require
evidence for every amount they want to explain.
"""
from __future__ import annotations

from newsclipper import regex as re
from newsclipper.amounts import financing_or_valuation_role, iter_foreign_currency_amounts, iter_korean_won_amounts


def amount_role_claims(text: str, *, source_url: str = "") -> list[dict[str, str]]:
    claims = []
    # Search observations and sentence boundaries cannot lend each other roles.
    for clause in re.split(r"\s*\|\s*|(?<!\d)[.!?。](?!\d)|[\n]", str(text or "")):
        if re.search(r"지난해|작년|과거|당시|앞서|이전\s*거래|지난\s*\d+년|"
                     r"별개|별도로|별도\s*(?:회사|거래|투자)|다른\s*(?:회사|기업|투자)", clause):
            continue
        amounts = sorted(
            [(a.start, a.end, a.raw, "krw", a.eok * 100_000_000) for a in iter_korean_won_amounts(clause)]
            + [(a.start, a.end, a.raw, a.currency, a.value) for a in iter_foreign_currency_amounts(clause)],
        )
        for index, (start, end, raw, currency, value) in enumerate(amounts):
            left = max(start - 70, amounts[index - 1][1] if index else 0)
            right = min(end + 45, amounts[index + 1][0] if index + 1 < len(amounts) else len(clause))
            before, after = clause[left:start], clause[end:right]
            role = "unresolved"
            if typed_role := financing_or_valuation_role(clause, start, end):
                role = typed_role
            elif re.search(r"(?:주당|(?:1\s*)?ADS\s*당|1\s*주당)\s*$", before, re.I):
                role = "price_per_share"
            elif re.search(r"(?:매출|순이익|보험료|자기자본|영업이익|소각액|배당금).{0,15}$", before):
                role = "operating_metric"
            elif re.search(r"(?:기업가치|EV|밸류에이션).{0,15}$", before, re.I):
                role = "enterprise_value"
            elif re.search(r"(?:공장|설비|데이터센터).{0,16}(?:증설|건설|확충|투자).{0,10}$", before):
                role = "capital_spending"
            elif re.search(r"(?:대출|보증|인수금융|차입|조달)(?:금액|금|액|규모)?(?:은|는|이|가)?\s*(?:약|총)?\s*$", before):
                role = "financing"
            elif re.search(r"(?:전체|총)\s*(?:인수|거래|투자)(?:\s*(?:대금|금액|규모|자금|가격))?(?:은|는|이|가)?\s*(?:약)?\s*$", before):
                role = "transaction_total"
            elif re.search(r"(?:투자액|투자금액|출자액|출자금|추가\s*취득금액|취득\s*예정금액)(?:은|는|이|가)?\s*(?:각각\s*)?(?:약|총)?\s*$", before):
                role = "contribution"
            elif re.match(r"\s*(?:을|를|의|규모(?:의)?)?\s*(?:추가\s*)?(?:투입|투자|출자|부담|보태|들여|베팅)", after):
                role = "contribution"
            elif re.search(r"(?:인수대금|매각대금|거래금액|거래대금|인수가|매각가)(?:은|는|이|가)?\s*(?:약|총)?\s*$", before):
                role = "transaction_total"
            claims.append({"currency": currency, "value": str(value), "raw": raw.strip(),
                           "role": role, "source_url": source_url,
                           "evidence": clause[left:right].strip(), "clause": clause.strip()})
    return claims
