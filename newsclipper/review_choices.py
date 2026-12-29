"""Validate a run-bound review. All text must already be in the packet."""
from __future__ import annotations

import json
import re

from newsclipper.delivery_audit import named_merger
from newsclipper.transaction_evidence import merger_withdrawal_demand
from newsclipper.event_semantics import current_combination_approval, is_operating_contract
from newsclipper.merger_coverage import matches_merger_decision
from newsclipper.non_transaction import non_transaction_reason, review_background_claim
from newsclipper.transaction_pairs import same_deal_update, transaction_pair
from newsclipper.taxonomy import governance_feature

_BINDING = {"date", "run_id", "attempt", "test", "digest"}
_GENERIC = re.compile(
    r"(?:인수|매각|공개매수|투자|유치|투자유치|합병|기업|경영권|주식|지분|거래|사업부|계약|체결|최대|"
    r"시드|스타트업|바이오|반도체|그룹|관계사|자회사|모회사|사모펀드|자산운용|최대주주|은행|국내|"
    r"실적|CPS|PEF?|AI|M&A|IPO|[0-9.,%]+(?:억원?)?)", re.I)
_TERM = ("status:", "price:", "amount:", "round:", "round-tranche:", "stake-ratio:", "condition:")
_MILESTONE = re.compile(
    r"계약\s*(?:체결|해지|해제|파기)|(?:매각|인수|합병|거래)\s*(?:완료|종결|철회|무산)|"
    r"승인(?:했다|됐다|확정)|(?:가격|조건|기일)\s*변경|(?:우선협상대상자|우협)\s*선정")
_PAST = re.compile(r"지난해|작년|재작년|과거|회고|돌아본|인수\s*효과|[1-9]\d*년\s*만에")
_MARKET = re.compile(r"상한가|하한가|급등|급락|(?:원에?\s*)?마감|%\s*(?:상승|하락)|주가(?!치)")
_SUPPORT = re.compile(r"돕는|돕겠|지원(?:한다|사업|프로그램)|지원에\s*나|유치\s*지원|설명회|육성")
_DEMAND = re.compile(r"촉구|요구|반대|중단하라|건의안")
_ACTION = re.compile(r"인적분할|물적분할|흡수합병|공개매수|합병|인수|매각|투자유치")


_FLAGS = {"stage", "party", "region", "amount", "duplicate", "irrelevant", "missing_update"}
_CASE = re.compile(r"미공개.{0,10}(?:정보|이용)|정보.{0,16}(?:부당이득|억|차익)")
_SURVEY = re.compile(r"(?:금융사|금융그룹|업계|산업계|제약사|증권사).{0,25}(?:M&A|인수합병).{0,10}(?:활발|동향|결산|전망|트렌드)")
_SUMMARY = re.compile(r"(?:지원|육성|성과공유|성과\s*공유|성과보고|합산|누적\s*성과)")


class _Unverified(ValueError):
    """Only locally assigned validation codes may enter the public audit."""


def _require(ok, code="evidence_unconfirmed"):
    if not ok:
        raise _Unverified(code)


def _unique_object(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _evidence(card, *, full=False):
    text = [card["title"], *card.get("evidence", [])]
    return text if full else text + [card.get("snippet", "")]


def protected_card(card):
    return (
        card.get("public_section") == "주요 공시"
        or bool(governance_feature(card.get("title", "")))
        or card.get("story_role") == "filing"
        or card.get("origin") == "dart"
        or any(card.get(k) for k in ("event_ids", "transaction_events", "presentation_kind", "related_filings"))
        or any(link.get("origin") == "dart" or "dart.fss.or.kr/" in link.get("url", "")
               for link in card.get("source_links", []))
        or any(f.startswith(("filing:", "deal-field:")) for f in card.get("material_facts", []))
    )


def _names(card):
    return {s.casefold() for s in card.get("parties", []) if len(s) >= 2 and not _GENERIC.fullmatch(s)}


def _filing_anchor(card, kept, keeper, quote):
    """Only a single, matching filing can anchor the removal of an ordinary article."""
    if any(keeper.get(k) for k in ("event_ids", "transaction_events", "presentation_kind")):
        return False
    if quote not in card["title"] or quote not in kept["title"]:
        return False
    facts = keeper.get("material_facts", [])
    if "filing:merger-decision" in facts:
        leg = keeper["event_id"].split("|")
        if len(leg) != 4 or leg[0] != "event:leg:merger":
            return False
        _, actor, target, scope = leg
        return (quote in {actor, target}
                and re.fullmatch(r"\d{4}-\d\d-\d\d:\d+(?:\.\d+)?/\d+(?:\.\d+)?", scope) is not None
                and {card["deal_status"], kept["deal_status"]} <= {"announced", "signed"}
                and matches_merger_decision(card["title"], actor, target, scope=scope))
    # Even two named parties can do multiple transactions. Outside a verified
    # merger require the same headline and stage, not just a common issuer.
    return (any(f.startswith("filing:") for f in facts)
            and card["title"] == kept["title"] and card["deal_status"] == kept["deal_status"]
            and len(_names(card) & _names(kept)) >= 2)


def _duplicate(card, kept, source, keeper, quote, *, full=False):
    # Reject an indirect or generic match, and preserve every distinct commercial term.
    # A dated, locally verified pre-money report may spell the issuer differently.
    # Never use the editor's own assertion as the identity evidence.
    paired = card.get("valuation_of") == kept["id"] and source.get("event_type") == "startup_funding"
    if paired:
        _require(quote in card["title"] and len(quote) >= 3)
    else:
        _require(quote.casefold() in _names(card) | _names(kept))
        _require(any(quote in s for s in _evidence(kept, full=full)))
    _require(source.get("event_type") == keeper.get("event_type"), "different_event_type")
    filing = protected_card(keeper)
    matched_update = False
    if filing:
        _require(full and _filing_anchor(card, kept, keeper, quote), "unconfirmed_filing_match")
    else:
        # Validate against the original headlines and terms, independent of
        # the model's proposal. A shared name or price cannot identify a deal.
        if full and source.get("event_type") == "mna":
            left, right = transaction_pair(source), transaction_pair(keeper)
            _require(not (left and right and left != right), "different_parties")
            if left and right and source.get("title") and keeper.get("title"):
                matched_update = (quote in card["title"] and quote in kept["title"]
                                  and same_deal_update(source, keeper))
                # A label match must not bypass a conflicting headline or terms.
                if source["title"] != keeper["title"] and card["deal_status"] == kept["deal_status"]:
                    _require(matched_update, "distinct_update")
        _require(matched_update or card["deal_status"] == kept["deal_status"], "different_stage")
    # "observed" just means no milestone was extracted from this report.
    facts = {f for f in source.get("material_facts", []) if f.startswith(_TERM) and f != "status:observed"}
    if matched_update and current_combination_approval(source["title"]):
        # Legacy cards may reflect a background bid or an earlier review.
        # Never discard an unmatched price, condition or completed payment.
        facts -= {"status:preferred-bidder", "status:regulatory-review", "status:regulatory-approved"}
    _require(facts.issubset(keeper.get("material_facts", [])), "distinct_terms")
    if _MILESTONE.search(card["title"]):
        _require(set(_MILESTONE.findall(card["title"])) <= set(_MILESTONE.findall(kept["title"])), "distinct_milestone")
    if paired or filing or matched_update:
        return
    # One seller can sell multiple subsidiaries, or a fund can invest in multiple targets.
    left, right = _names(card), _names(kept)
    common_party = any(
        name != quote.casefold() and name not in quote.casefold() and quote.casefold() not in name
        and all(any(name in s.casefold() for s in _evidence(c)) for c in (card, kept))
        for name in left | right
    )
    _require(common_party or card["title"] == kept["title"]
             or any(f.startswith(("price:", "amount:", "stake-ratio:")) for f in facts))
    if left - right and right - left:
        _require(any(n in part.casefold() for n in left - right for part in _evidence(kept))
                 or any(n in part.casefold() for n in right - left for part in _evidence(card)))


def _non_deal(reason, card, quote, packet, source, unavailable=()):
    title = card["title"]
    if reason == "demand_only" and "철회" in title and packet.get("review_scope") == "all_cards":
        # A failed label can come from a verb-less quote. Require a second
        # explicit attribution AND a surviving report on this same merger.
        merger = named_merger(title)
        _require(merger and merger_withdrawal_demand(title) and merger_withdrawal_demand(quote)
                 and quote in card.get("evidence", []) and re.search("촉구|요구", quote))
        _require(not any(f.startswith(("price:", "amount:", "stake-ratio:", "condition:"))
                         for f in source.get("material_facts", [])), "distinct_terms")
        _require(any(other["id"] != card["id"] and other["id"] not in unavailable
                     and named_merger(other["title"]) == merger and merger_withdrawal_demand(other["title"])
                     and re.search("해야|촉구|요구|하라", other["title"]) for other in packet["cards"]),
                 "no_retained_followup")
        return
    if packet.get("review_scope") == "all_cards" and (context := non_transaction_reason(title)):
        # A signed construction order isn't a signed acquisition. The local
        # snippet check can veto a headline-only decision, e.g. fresh funding.
        _require(context == reason and quote == title, "headline_required")
        _require(card.get("background_reason", reason) == reason and card.get("status") != "updated",
                 "new_development")
        _require(card["deal_status"] in {"announced", "unknown", "process"}
                 or (card["deal_status"] == "signed" and is_operating_contract(title)), "protected_stage")
        if claim := review_background_claim(title):
            _, event_type, value = claim
            _require(source.get("event_type") == event_type, "different_event_type")
            _require(all(title.startswith(name + ",") or title.startswith(name + "，")
                         for name in source.get("transaction_parties", [])), "different_parties")
            _require(all(link.get("title") == title for link in source.get("source_links", [])),
                     "new_development")
            allowed = {"status:observed"}
            if value:
                allowed.update({"status:funding-process", "price:" + value,
                                "amount:krw:" + value[:-1], "funding-target:krw:" + value[:-1]})
            _require(set(source.get("material_facts", [])) <= allowed, "distinct_terms")
            return
        _require(not any(f.startswith(("round:", "round-tranche:", "amount:", "stake-ratio:", "condition:",
                                      "control:control_transfer", "status:completed", "status:failed",
                                      "status:regulatory-approved", "status:tender-offer"))
                         for f in source.get("material_facts", [])), "distinct_terms")
        return
    _require(card["deal_status"] not in {"signed", "completed", "terminated"}, "protected_stage")
    _require(not _MILESTONE.search(title), "distinct_milestone")
    if reason == "non_transaction":
        _require(quote == title, "headline_required")
        _require(not re.search(r"본계약|우선협상|추가\s*투자|계약금|매각가|공개매수|지분율", title))
        # The quoted headline must itself identify the non-deal subject.
        _require((_CASE.search(quote) and re.search(r"기소|실형|징역|구속", quote))
                 or (_SURVEY.search(quote) and not card.get("parties"))
                 or (_SUMMARY.search(quote) and re.search(r"성과|개사|기업들|프로그램|지원사업", quote)
                     and not card.get("parties") and card.get("status") != "updated"))
        return
    if reason == "demand_only":
        _require("중단" in quote and "중단" in title and "합병" in title)
        _require(_DEMAND.search(title) or (title.startswith(('"', '“')) and
                 re.search(r"도의회|시의회|노조|반대|건의|촉구|요구", card.get("snippet", ""))))
        return
    _require(card["deal_status"] != "failed" and card.get("status") != "updated")
    if reason != "retrospective":
        _require(not {"status:contract", "status:completed", "status:failed"}.intersection(card.get("facts", [])))
    if reason == "retrospective":
        # "Reuniting after N years" dates a current merger, even if only
        # an alternate headline mentions the time elapsed since the split.
        if "합병" in title:
            _require(not re.search(r"내년|오는\s*\d|합병(?:기일|\s*예정)|\d{1,2}월\s*\d{1,2}일"
                                   r"|\d+년\s*만에\s*(?:재)?(?:통합|(?:흡수)?합병)", title), "current_merger")
        _require(not any(f.startswith("condition:regulatory-decision-by:")
                         for f in source.get("material_facts", [])), "new_development")
        # A holding period describes the return on today's disposal.
        _require(not re.search(r"매각(?:해|으로).{0,30}\d+년\s*만에.{0,12}회수", title), "current_transfer")
        # “N년 만에 매각” dates the current action. “인수 N년 만에 첫 수출”
        # describes an earlier acquisition behind a different story.
        _require(not re.search(r"\d+년\s*만에\s*(?:지분\s*(?:전량\s*)?)?(?:매각|인수|양도|양수|취득|처분)", title),
                 "current_transfer")
        # A prior relationship can end after N years as a result of today's
        # transfer. Require actual retrospective framing in the main headline.
        if (len(_names(card)) >= 2 and re.search(r"인수|매각|양도|양수|취득|처분", title)
                and any(f.startswith("stake-ratio:") for f in source.get("material_facts", []))):
            _require(quote in title and re.search(r"회고|돌아본|인수\s*효과", title), "new_stake_transfer")
        earlier = any(int(y) < int(packet["date"][:4]) for y in re.findall(r"((?:19|20)\d\d)년", quote))
        _require(_PAST.search(quote) or (earlier and re.search(r"성과|역사|회고|결산|돌아본", title)))
    elif reason == "market_only":
        _require(quote in title and _MARKET.search(quote))
    elif reason == "support_only":
        if packet.get("review_scope") == "all_cards":
            _require(not any(f.startswith(("round:", "round-tranche:", "amount:", "stake-ratio:",
                                           "condition:", "status:tender-offer", "status:regulatory-approved"))
                             for f in source.get("material_facts", [])), "distinct_terms")
        _require(quote in title and _SUPPORT.search(quote))
    elif reason == "repeated":
        _require(quote in title and any(n in quote.casefold() for n in _names(card)))
        _require(any(quote in old and set(_ACTION.findall(title)) & set(_ACTION.findall(old))
                     for day in packet.get("prior", []) if day["date"] < packet["date"]
                     for old in day["titles"]))
    else:
        raise ValueError("Unsupported morning review reason")


def parse_choices(raw: bytes, packet: dict, source_cards: list[dict]) -> dict:
    """Reject invalid envelopes and references. Uncorroborated proposals are audit-only."""
    _require(isinstance(raw, bytes) and len(raw) <= 65536)
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except RecursionError as exc:
        raise ValueError("Nested morning review") from exc
    full = packet.get("review_scope") == "all_cards"
    fields = _BINDING | {"schema", "holds", "watch"}
    _require(isinstance(data, dict) and (set(data) == fields or (full and set(data) == fields | {"flags"})))
    _require(data["schema"] == "ma-review-result-v1" and packet["schema"] == "ma-review-v1")
    for key in _BINDING:
        _require(type(data[key]) is type(packet[key]) and data[key] == packet[key])
    holds, watch = data["holds"], data["watch"]
    cards = packet["cards"]
    _require(len(cards) == len(source_cards))
    _require(len({c["event_id"] for c in cards}) == len(cards))
    limit = min(10, len(cards) // 3)
    _require(isinstance(holds, list) and len(holds) <= min(limit, packet.get("max_holds", limit)))
    flags = data.get("flags", [])
    _require(isinstance(flags, list) and len(flags) <= 10)
    for flag in flags:
        _require(isinstance(flag, dict) and set(flag) == {"id", "reason"})
        _require(type(flag["id"]) is int and 1 <= flag["id"] <= len(cards))
        _require(isinstance(flag["reason"], str) and flag["reason"] in _FLAGS)
    _require(len(set((f["id"], f["reason"]) for f in flags)) == len(flags))
    _require(isinstance(watch, list) and len(watch) <= 5)
    _require(all(type(i) is int for i in watch) and len(watch) == len(set(watch)))
    _require(set(watch) <= {c["id"] for c in packet.get("held", [])})
    seen, retained = set(), set()
    accepted, rejected, rejection_codes = [], [], []
    for hold in holds:
        _require(isinstance(hold, dict) and {"id", "reason", "quote"} <= set(hold))
        i, reason, quote = hold["id"], hold["reason"], hold["quote"]
        _require(type(i) is int and 1 <= i <= len(cards) and i not in seen)
        seen.add(i)
        card, source = cards[i-1], source_cards[i-1]
        _require(card["id"] == i and card["event_id"] == source["event_id"])
        _require(isinstance(quote, str) and 2 <= len(quote) <= 90 and quote.strip() == quote)
        _require(isinstance(reason, str) and reason in {
            "duplicate", "retrospective", "market_only", "support_only",
            "repeated", "demand_only", "non_transaction",
        })
        if reason == "duplicate":
            _require(set(hold) == {"id", "reason", "quote", "keep"})
            j = hold["keep"]
            _require(type(j) is int and 1 <= j <= len(cards))
            retained.add(j)
            kept, keeper = cards[j-1], source_cards[j-1]
            _require(kept["id"] == j and kept["event_id"] == keeper["event_id"])
        else:
            _require(set(hold) == {"id", "reason", "quote"})
        # Older, already issued packets remain bound to their original choices.
        if not full and "options" in packet:
            _require(hold in packet["options"])
        try:
            _require(not protected_card(source), "protected_card")
            _require(any(quote in s for s in _evidence(card, full=full)), "quote_not_found")
            if reason == "duplicate":
                _duplicate(card, kept, source, keeper, quote, full=full)
            else:
                _non_deal(reason, card, quote, packet, source,
                          [h.get("id") for h in holds if isinstance(h, dict)])
        except _Unverified as error:
            if not full:
                raise
            rejected.append({"id": i, "reason": reason})
            rejection_codes.append({"id": i, "code": str(error)})
        else:
            accepted.append(hold)
    _require(not seen.intersection(retained))
    result = {"holds": accepted, "watch": watch}
    if full:
        result.update(flags=flags, rejected=rejected, rejection_codes=rejection_codes)
    return result


def _short_quotes(card, packet):
    # A match only makes a decision available for review. The editor must
    # still read the source excerpt, check the subject and rule out new facts.
    title = card["title"]
    if card.get("background_reason"):
        yield card["background_reason"], title
    if "철회" in title and merger_withdrawal_demand(title):
        for text in card.get("evidence", []):
            if merger_withdrawal_demand(text):
                yield "demand_only", text
    for reason, pattern in (("market_only", _MARKET), ("support_only", _SUPPORT),
                            ("demand_only", re.compile("중단"))):
        if pattern.search(title):
            yield reason, title[:90]
    for text in _evidence(card, full=packet.get("review_scope") == "all_cards"):
        match = re.search(r"(?:19|20)\d\d년", text) or _PAST.search(text)
        if match:
            yield "retrospective", match.group(0)
    for day in packet["prior"]:
        for old in day["titles"]:
            # A shared name alone cannot establish a repeated story.
            for action in _ACTION.finditer(title[:90]):
                fragment = title[:action.end()]
                if len(fragment) >= 6 and fragment in old:
                    yield "repeated", fragment


def review_options(packet: dict, source_cards: list[dict]) -> list[dict]:
    """Offer verified options. All proposals are checked again on receipt."""
    options = []
    cards = packet["cards"]
    if len(cards) < 3:
        return []
    full = packet.get("review_scope") == "all_cards"
    keepers = sorted(zip(cards, source_cards, strict=True), key=lambda pair: not protected_card(pair[1]))
    for c, source in zip(cards, source_cards, strict=True):
        if protected_card(source):
            continue
        for k, keeper in keepers:
            if k is c or source.get("event_type") != keeper.get("event_type"):
                continue
            names = sorted(set(c["parties"] + k["parties"]), key=lambda s: (-len(s), s))
            for name in names:
                if not 2 <= len(name) <= 48 or not all(
                        any(name in t for t in _evidence(row, full=full)) for row in (c, k)):
                    continue
                try:
                    _duplicate(c, k, source, keeper, name, full=full)
                except ValueError:
                    continue
                options.append(dict(id=c["id"], reason="duplicate", keep=k["id"], quote=name))
                break
        reasons = set()
        for reason, quote in _short_quotes(c, packet):
            if reason in reasons or not 2 <= len(quote) <= 90 or quote.strip() != quote:
                continue
            try:
                _non_deal(reason, c, quote, packet, source)
            except ValueError:
                continue
            options.append(dict(id=c["id"], reason=reason, quote=quote))
            reasons.add(reason)
    return options[:60]
