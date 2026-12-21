"""Shared evidence for candidate selection and editorial hold validation."""
from newsclipper import regex as re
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


def non_transaction_reason(title: str, snippet: str = "") -> str:
    if is_operating_contract(title, snippet):
        return "non_transaction"
    return funding_background_reason(title, snippet)
