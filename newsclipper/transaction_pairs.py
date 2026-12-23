"""Ordered buyer/target identity and stronger evidence for a common news event.

An identity match is enough for an audit warning. Combining two articles also
requires the same present-tense action and compatible commercial terms.
"""
from __future__ import annotations

from functools import lru_cache
import re

from newsclipper.amounts import financing_or_valuation_role, iter_foreign_currency_amounts, iter_korean_won_amounts
from newsclipper.company_extractor import announced_corporate_acquisition_parties, qualified_acquisition_parties
from newsclipper.config import load_json
from newsclipper.entity_identity import compact_entity_text
from newsclipper.event_semantics import announced_tender_relaxation, compact_event_text, current_combination_approval
from newsclipper.transaction_dossiers import normalized

Pair = tuple[str, str]
_NAME = r"[가-힣a-z0-9&+]{2,32}"
_JOINT = r"\s*[·ㆍ∙・\-]\s*"
# Order is observed in the assertion. A list of companies or a sorted
# event:deal id alone tells us nothing about which company is buying which.
_ACQUISITION = re.compile(
    rf"^(?:공정위|공정거래위원회)?\s*[,，]?\s*"
    rf"(?P<buyer>{_NAME}(?:{_JOINT}{_NAME}){{0,4}})(?:\s*컨소시엄)?(?:의)?"
    r"(?:\s*[,，]\s*|\s+|\s*-\s*)"
    r"(?:(?:나스닥|코스닥|코스피)\s*상장\s+)?(?:(?:해외|국내|미국|중국|일본|美|中|日)\s+)?"
    r"(?:(?:자회사|계열사|법인)\s+)?"
    rf"(?P<target>{_NAME}?)(?:의|을|를)?\s+"
    r"(?:(?:경영권|지분|주식)\s*)?(?:\d+(?:\.\d+)?\s*%\s*(?:지분\s*)?)?"
    r"(?:(?:약\s*)?\d[\d,.]*\s*(?:조|억|만)\s*(?:원|달러|유로|엔)?(?:에)?\s*)?"
    r"(?:공동\s*)?(?:인수(?!가[격액])|공개\s*매수|취득|양수|기업\s*결합|흡수\s*합병)"
)
_GENERIC = {"공정위", "공정거래위원회", "경영권", "지분", "주식", "자회사", "계열사", "기업", "회사",
            "업체", "법인", "인수", "컨소시엄", "단독", "공개매수", "우선협상대상자", "사업부", "기업결합"}


@lru_cache(maxsize=1)
def _scoped_aliases():
    rows = load_json("config/verified-transaction-aliases.json")["aliases"]
    return [(compact_entity_text(row["name"]), {compact_entity_text(a) for a in row["aliases"]},
             compact_entity_text(row["party"]), compact_entity_text(row.get("co_buyer", "")))
            for row in rows]


def verified_target_name(buyer: str, target: str) -> str | None:
    """Resolve a verified issuer spelling for this named buyer only."""
    actor, issuer = compact_entity_text(buyer), compact_entity_text(target)
    for name, aliases, party, co_buyer in _scoped_aliases():
        if not co_buyer and actor == party and (issuer == name or issuer in aliases):
            return name
    return None


def _canonical_pair(buyers: list[str], target: str) -> Pair | None:
    members = {compact_entity_text(s) for s in buyers}
    target = compact_entity_text(target)
    if not members or any(not s or s.isdigit() or s in _GENERIC for s in members | {target}):
        return None
    if len(members) == 1:
        target = verified_target_name(next(iter(members)), target) or target
    else:
        for name, aliases, party, co_buyer in _scoped_aliases():
            if target == party and co_buyer in members and members & aliases:
                members = (members - aliases) | {name}
    return ("·".join(sorted(members)), target) if target not in members else None


@lru_cache(maxsize=4096)
def _headline_pair(title: str) -> Pair | None:
    text = re.sub(r"""['"“”‘’]""", "", normalized(title)).strip()
    if match := _ACQUISITION.match(text):
        actor = re.sub(r"(?:컨소시엄)?의?$", "", match["buyer"])
        # Do not strip arbitrary final syllables in legal names such as 11번가.
        actor = re.sub(r"(그룹|은행|증권|전자|홀딩스|게임즈|제약|산업|건설)(?:이|가)$", r"\1", actor)
        return _canonical_pair(re.split(_JOINT, actor), match["target"])
    pair = qualified_acquisition_parties(title) or announced_corporate_acquisition_parties(title)
    if pair:
        return _canonical_pair([pair[0]], pair[1])
    return None


def transaction_pair(card: dict) -> Pair | None:
    """Read an ordered pair, using secondary headlines only if unambiguous."""
    if pair := _headline_pair(card.get("title", "")):
        return pair
    roles = card.get("transaction_party_roles") or {}
    targets, buyers = roles.get("target", []), roles.get("buyer", [])
    if isinstance(targets, list) and len(targets) == 1 and isinstance(buyers, list) and buyers:
        return _canonical_pair(buyers, targets[0])
    evidence = list(card.get("evidence") or [])
    evidence.extend(link.get("title") for link in card.get("source_links") or [] if isinstance(link, dict))
    pairs = {_headline_pair(e) for e in evidence if isinstance(e, str)}
    pairs.discard(None)
    return pairs.pop() if len(pairs) == 1 else None


def transaction_pairs(cards: list[dict]) -> list[Pair | None]:
    return [transaction_pair(card) for card in cards]


def displayed_party_aliases(title: str) -> set[str]:
    """Avoid presenting the short and full name of one party as separate companies."""
    pair = _headline_pair(title)
    if not pair:
        return set()
    buyer, target = pair
    names = set()
    members = set(buyer.split("·"))
    for name, aliases, party, co_buyer in _scoped_aliases():
        if ((co_buyer and {name, co_buyer} <= members and target == party)
                or (not co_buyer and buyer == party and target == name)):
            names.update(aliases | {name})
    return names


def _action(title: str) -> str:
    text = compact_event_text(title)
    if re.search(r"정정|추가(?:인수|취득)|재인수|연장|변경|인상|인하|철회|결렬|취소|무산|부인|반박|반대|불허|"
                 r"재추진|검토|부결|유예|승인조건|공시|시리즈|라운드|해지|해제|파기|포기|중단|"
                 r"미납|미지급|연기|지연|제동|정지|금지|불발|실패|사실(?:이)?(?:아냐|아니|아님)", text):
        return ""
    if current_combination_approval(title):
        return "conditional-approval" if "조건부" in text else "approval"
    if re.search(r"공정위|기업결합|승인|심사|우선협상|우협|무산|협상|검토|유력|인수설", text):
        return ""
    if "공개매수" in text:
        return "tender-relaxation" if announced_tender_relaxation(title) else ""
    if re.search(r"예정|전망|추진|계획|목표|[?？]", text):
        return ""
    if re.search(r"(?:인수|취득|거래|납입)(?:완료|종결|마무리)", text):
        return "closing"
    if re.search(r"본계약|계약체결", text):
        return "contract"
    return "purchase" if re.search(r"인수(?:결정)?(?:$|[…⋯])", text) else ""


def _terms(card):
    facts = card.get("facts") or card.get("material_facts") or []
    title = card["title"]
    prices = set()
    conditions = {f for f in facts if f.startswith(("round:", "round-tranche:", "condition:"))
                  and f != "condition:control-transfer"}
    for text in [title, *(f for f in facts if f.startswith(("price:", "amount:")))]:
        quotes = {("KRW", m.eok) for m in iter_korean_won_amounts(text, include_small_amounts=True)
                  if not financing_or_valuation_role(text, m.start, m.end)}
        quotes.update((m.currency, m.value) for m in iter_foreign_currency_amounts(text)
                      if not financing_or_valuation_role(text, m.start, m.end))
        prices.update(quotes)
        # Unit prices such as price:15000원 and other unparsed amounts
        # constrain the match but cannot prove the total consideration.
        if text != title and not quotes:
            conditions.add(text)
    ratios = {float(v) for v in re.findall(r"(\d+(?:\.\d+)?)\s*%", title)}
    ratios.update(float(m[1]) for f in facts if (m := re.fullmatch(r"stake-ratio:(\d+(?:\.\d+)?)", f)))
    dates = set(re.findall(r"(?:\d+월\s*)?\d+일|20\d\d-\d\d-\d\d", title))
    return prices, ratios, dates, conditions


def same_deal_update(left: dict, right: dict) -> bool:
    """Match current reports, never equating a prior bid, approval and settlement."""
    for card in (left, right):
        if (card.get("protected") or card.get("origin") == "dart" or card.get("story_role") == "filing"
                or card.get("event_id", "").startswith("event:leg:")
                or any(f.startswith(("filing:", "deal-field:"))
                       for f in (card.get("facts") or card.get("material_facts") or []))):
            return False
    pair = _headline_pair(left["title"])
    if not pair or pair != _headline_pair(right["title"]):
        return False
    action = _action(left["title"])
    if not action or action != _action(right["title"]):
        return False
    a, b = _terms(left), _terms(right)
    if any(x and y and x != y for x, y in zip(a, b)) or a[3] != b[3]:
        return False
    # Generic purchase reports need an independently shared consideration.
    return action in {"approval", "conditional-approval", "tender-relaxation"} or bool(a[0] & b[0])
