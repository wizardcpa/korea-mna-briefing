"""Shared evidence for candidate selection and editorial hold validation."""
from newsclipper import regex as re
from newsclipper.amounts import canonical_korean_won_amount, iter_korean_won_amounts
from newsclipper.event_semantics import compact_event_text, is_operating_contract


def funding_background_reason(title: str, snippet: str = "") -> str:
    """Return a hold reason only if the news is about a programme or an award."""
    if "유치" not in title:
        return ""
    head = compact_event_text(title)
    # A separately announced round, acquisition, or listing is still news.
    if re.search(r"인수|지분|매각|합병|상장|증자|시리즈[a-f]|시드|브릿지|브리지|프리[a-f]"
                 r"|(?:추가|신규|이번|로부터|에서).{0,18}투자(?:를)?유치", head):
        return ""
    aggregate = re.search(
        r"(?:지역|비수도권|참여|보육|육성|지원|입주)(?:스타트업|창업기업|벤처기업)(?:들)?(?:의)?"
        r"(?:누적투자유치액?|투자유치액?누적)[\d,.]+(?:억|조)", head)
    award = re.search(r"투자유치(?:활성화|지원|촉진|확대)?(?:에기여한)?(?:공로|유공).{0,20}"
                      r"(?:포상|표창|수상|장관상)", head)
    # The amount is one of several reported outcomes, with no named recipient.
    showcase = re.search(r"^[\d,.]+(?:억|조)원?투자유치부터.{1,18}까지.{0,20}"
                         r"(?:r&d|연구개발|지원사업).{0,16}(?:성과|혁신기업|참여기업)", head)
    if not (aggregate or award or showcase):
        return ""
    # An award may be reported alongside an independently dated new round.
    if (len(re.findall(r"투자(?:를)?유치", head)) > 1
            or re.search(r"(?:오늘|이날|금일|이번에|추가로)[^.!?…|]{0,54}투자(?:를)?\s*유치"
                         r"(?:했|한 |(?:에|를)?\s*(?:완료|성공))", snippet)):
        return ""
    return "support_only" if showcase else "non_transaction"


def review_background_claim(title: str) -> tuple[str, str, str] | None:
    """Review-only. Bind a reason to the subject and the *role* of any figure."""
    head = compact_event_text(title)
    if re.search(r"경영권|승계|최대주주|오너|지배구조|지분|주식|인수|매각|합병|분할|계약|"
                 r"상장|증자|시리즈|시드|브릿지|브리지|프리[a-f]|로부터|추가투자|신규투자", head):
        return None
    # A management succession, board change or stand-alone appointment is
    # not established to be routine merely by the presence of an officer title.
    if re.fullmatch(r"[^,，]{2,24}[,，][가-힣]{2,5}(?:부회장|부사장|부행장|전무|상무)선임"
                    r"[·ㆍ,…⋯]+(?:[가-힣]{2,5}등)?\d+명(?:부행장|전무|상무|임원)승진", head):
        return "non_transaction", "governance", ""
    if "투자유치" not in head or head.count("투자유치") != 1:
        return None
    amounts = list(iter_korean_won_amounts(head, include_small_amounts=True))
    if len(amounts) != 1:
        return None
    amount, = amounts
    before, after = head[:amount.start], head[amount.end:]
    value = canonical_korean_won_amount(amount.eok)
    if (re.search(r"\s(?:산업|업계|생태계)\s*[,，]", title)
            and re.fullmatch(r"[^,，]{2,20}(?:산업|업계|생태계)[,，][^…⋯]{0,24}(?:사업화|상용화)(?:로|까지)?"
                             r"[…⋯]+투자유치", before) and after == "성과"):
        return "non_transaction", "startup_funding", value
    # The headline couples the only figure to the fund itself. A recipient
    # raising that sum from the fund is a different, protected transaction.
    if (re.fullmatch(r"[가-힣]{1,20}(?:시|도|군|구|원|센터|재단|협회|청)[,，]", before)
            and re.fullmatch(r"(?:규모)?[가-힣a-z-]{0,18}펀드(?:를)?(?:앞세워|연계|활용해)[…⋯,·]*"
                             r"(?:지역|관내)?(?:기업|스타트업)?투자유치(?:판키웠다|나선다|지원|돕는다)", after)):
        return "support_only", "startup_funding", value
    return None


def non_transaction_reason(title: str, snippet: str = "") -> str:
    if is_operating_contract(title, snippet):
        return "non_transaction"
    if claim := review_background_claim(title):
        # Only the local packet builder sees the complete excerpt. A live
        # deal or a succession in it vetoes a hold without publishing the text.
        if re.search(r"경영권|승계|최대주주|지분|매각|공개매수|인수(?!합병)|합병(?:계약|승인|결정)|증자|계약체결|"
                     r"투자(?:를)?유치(?:에성공|를완료|했|한[다후]|하고)|"
                     r"\d(?:억|만|조)원?(?:규모(?:의)?|을|를)?(?:투자(?:를)?유치|유치했|투자(?:를)?받)|"
                     r"(?:로부터|시리즈[a-f]|시드|프리[a-f]|브릿지|브리지).{0,20}투자유치|"
                     r"(?:투자|출자)(?:를)?(?:받았|유치했|확정했|집행했)", compact_event_text(snippet)):
            return ""
        return claim[0]
    return funding_background_reason(title, snippet)
