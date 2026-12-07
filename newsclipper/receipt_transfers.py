"""Match explicit transfers in current coverage to the article actually sent."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re

from newsclipper.company_extractor import is_plausible_transaction_entity
from newsclipper.entity_identity import compact_entity_text
from newsclipper.models import ClassifiedItem, NewsItem

_PARTY = r"[가-힣A-Za-z0-9&]{2,40}"
_LEAD = re.compile(
    rf"^\s*(?:\[[^\]]+\]\s*)*['‘“\"]?(?P<actor>{_PARTY})['’”\"]?\s*[,，]\s*"
    rf"['‘“\"]?(?P<target>{_PARTY}?)['’”\"]?(?:을|를|의)?\s+"
    r"(?:경영권\s+|지분\s+(?P<stake>\d+(?:\.\d+)?)\s*%\s*(?:를|을)?\s*)?"
    r"(?P<action>인수|매각|취득|양도|양수)(?=$|[\s…⋯,·.])"
)
_CLOSE = re.compile(r"^\s*(?:를|을)?\s*(?:완료|종결|마무리)(?=$|[\s…⋯,.!])")
_OTHER_SCOPE = re.compile(
    r"(?:잔여분?|나머지|추가분?|별도|재차|다시)\s*(?:보유\s*)?"
    r"(?:지분|주식|물량|취득|매각|인수|양도|양수)|"
    r"(?:다른|새로운|신규)\s*(?:인수자|매수자|인수자금|계약|입찰)|"
    r"재매각|재인수|분할\s*(?:매각|매수)|(?:매각|인수|취득)\s*(?:철회|취소|무산)|"
    r"(?:가격|조건|대금|지분율)\s*(?:변경|정정|인상|인하)|"
    r"(?:오늘|금일|어제|이번에)\s*[^.!?…⋯|]{0,55}(?:취득|매각|인수|양도|양수)|"
    r"우선주|무의결권|의결권\s*(?:위임|제한)|경영권\s*제외"
)
_GENERIC_TARGET = {"여전사", "금융사", "기업", "자회사", "회사", "계열사", "합작사", "지분", "사업부", "법인", "해외법인"}
_TRANSFER_IDS = ("event:deal:", "event:ownership-transfer:", "event:alias:", "event:article:")


@dataclass(frozen=True)
class VisibleTransfer:
    actor: str
    target: str
    direction: str
    stake: Decimal | None
    completed: bool


@dataclass(frozen=True)
class TransferReceipt:
    owner: str
    title: str
    url: str
    sent_at: datetime
    delivered: frozenset[str]
    transfer: VisibleTransfer | None


def _visible_transfer(title: str) -> VisibleTransfer | None:
    match = _LEAD.match(title)
    if not match or _OTHER_SCOPE.search(title):
        return None
    actor, target = match["actor"], match["target"]
    if (actor == target or {actor, target} & _GENERIC_TARGET
            or not all(is_plausible_transaction_entity(value) for value in (actor, target))):
        return None
    stake = Decimal(match["stake"]) if match["stake"] else None
    if stake is not None and not 0 < stake <= 100:
        return None
    return VisibleTransfer(actor, target, "disposal" if match["action"] in {"매각", "양도"} else "purchase",
                           stake, bool(_CLOSE.match(title[match.end():])))


def append_transfer_receipt(cards: list[TransferReceipt], owners: set[str], delivered: dict,
                            title: str, url: str, sent_at: datetime) -> None:
    """The same actual primary URL must belong to a unique event in this receipt."""
    matches = owners.intersection(delivered)
    if len(matches) != 1:
        return
    owner = next(iter(matches))
    if (not owner.startswith(_TRANSFER_IDS) or not isinstance(delivered[owner], list)
            or not re.search(r"매각|양도|인수|취득|양수", title)):
        return
    cards.append(TransferReceipt(owner, title, url, sent_at, frozenset(delivered[owner]), _visible_transfer(title)))


def _same_party(earlier: str, current: str) -> bool:
    # Korean private equity firms can append PE to a full name. Match whole
    # names in the actor position without merging affiliates that share a prefix.
    def key(name: str) -> str:
        return re.sub(r"^([가-힣]{3,})PE$", r"\1", name, flags=re.IGNORECASE).casefold()

    return key(earlier) == key(current)


def _same_prior_scope(card: TransferReceipt, current: VisibleTransfer) -> bool:
    prior = card.transfer
    if prior:
        return (prior.direction == current.direction and prior.target == current.target
                and _same_party(prior.actor, current.actor)
                and (prior.stake is None or current.stake is None or prior.stake == current.stake))
    # Older headlines can lead with the asset, then explicitly attribute the
    # proposed signing to its owner. Both sides of this construction are required.
    clauses = re.split(r"[…⋯]+|\.{2,}", card.title, maxsplit=1)
    if len(clauses) != 2 or current.direction != "disposal":
        return False
    target_lead = re.sub(r"^\s*(?:\[[^]]+\]\s*)*", "", clauses[0])
    actor = re.match(r"^\s*([가-힣A-Za-z0-9&]+)\s*[,，]", clauses[1])
    return bool(re.match(rf"^['‘“\"]?{re.escape(current.target)}(?:은|는|이|가|의)?(?=[\s'’”\"])", target_lead)
                and "매각" in target_lead and actor and _same_party(actor[1], current.actor)
                and re.search(r"(?:매각|계약|협상)\s*(?:추진|예정|검토|착수|준비|협상|진행)", clauses[1]))


def _transfer_evidence(items: list[ClassifiedItem]):
    for row in items:
        item = row.item
        if item.origin == "dart":
            continue
        if transfer := _visible_transfer(item.title):
            yield transfer, item


def prior_transfer_report(event_id: str, items: list[ClassifiedItem], cards: list[TransferReceipt]) -> dict | None:
    """A genuine new milestone on the same ledger event can cite its earlier dated source."""
    evidence = list(_transfer_evidence(items))
    if len({(t.direction, t.target, t.actor) for t, _ in evidence}) != 1:
        return None
    for card in sorted((c for c in cards if c.owner == event_id), key=lambda c: c.sent_at, reverse=True):
        if _OTHER_SCOPE.search(card.title):
            continue
        for current, item in evidence:
            if card.url == item.url or not item.published_at or card.sent_at >= item.published_at:
                continue
            if _same_prior_scope(card, current):
                return {"title": card.title, "url": card.url, "sent_at": card.sent_at.isoformat(), "basis": "same-event-receipt"}
    return None


def _references_prior_closing(item: NewsItem, card: TransferReceipt) -> bool:
    """A later purchase can have the same size. Require a reference to the prior coverage."""
    sent = card.sent_at.astimezone(timezone(timedelta(hours=9)))
    reported = re.compile(rf"(?<![\d년])(?:(?P<year>20\d{{2}})년\s*)?{sent.month}월\s*{sent.day}일"
                          r"(?:자|에)?\s*(?:(?:공개|게재|발표|보도)(?:한|된)\s*)?(?:보도|기사|공시)")
    prior = card.transfer
    if not prior:
        return False
    closing = re.compile(rf"(?<![가-힣A-Za-z0-9]){re.escape(prior.actor)}(?:이|가|은|는)?\s+"
                         rf"{re.escape(prior.target)}(?:의)?\s+지분\s*(?P<stake>\d+(?:\.\d+)?)\s*%\s*"
                         r"(?:를|을)?\s*(?:인수|취득|양수)(?:를|을)?\s*(?:완료|종결|마무리)")
    for clause in re.split(r"[|…⋯!?]|(?<=다)\.", item.raw_snippet):
        citation = reported.search(clause)
        if not citation or citation["year"] and int(citation["year"]) != sent.year:
            continue
        matched = closing.search(clause)
        if matched and Decimal(matched["stake"]) == prior.stake:
            return True
    return False


def prior_stake_closing_facts(event_id: str, items: list[ClassifiedItem], cards: list[TransferReceipt]) -> set[str]:
    """Across IDs require the sent and current headlines to name the same buyer, target and closed stake."""
    if not event_id.startswith(_TRANSFER_IDS) or not items:
        return set()
    evidence = list(_transfer_evidence(items))
    if len(evidence) != len(items) or len({t for t, _ in evidence}) != 1:
        return set()
    current = evidence[0][0]
    if (current.direction != "purchase" or not current.completed or current.stake is None
            or any(_OTHER_SCOPE.search(item.raw_snippet) for _, item in evidence)):
        return set()
    for card in cards:
        if (card.owner == event_id or card.transfer != current or "status:completed" not in card.delivered
                or any(not item.published_at or card.sent_at >= item.published_at
                       or not _references_prior_closing(item, card) for _, item in evidence)):
            continue
        # Do not import prices or other terms from the older event. The visible
        # stake proves majority control when it exceeds half the shares.
        stake = format(current.stake.normalize(), 'f')
        facts = {"stage:confirmed", "status:completed", "stake-ratio:" + stake}
        if current.stake > 50:
            facts.add("control:control_transfer")
        facts.update("party:" + compact_entity_text(name) for name in (current.actor, current.target))
        return facts
    return set()
