from datetime import date, datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

from newsclipper.models import NewsItem
from newsclipper.official_sites import reverify_site, verified_site_evidence


DAY = date(2026, 12, 13)


def article(title, snippet="", seen=None):
    return NewsItem(title, "https://paper.example/article", "paper", seen, snippet)


class OfficialSiteTests(TestCase):
    def test_three_company_addresses_are_bound_to_the_named_business(self):
        cases = [
            ("디앤티", "이음PE, 의료용 디스플레이社 디앤티 인수", "", "Daejeon, South Korea"),
            ("디앤티", "디앤티 지분 매각", "하일랜드에쿼티파트너스(하일랜드EP)가 의료용 디스플레이 제조사 디앤티 매각을 완료했다.", "Daejeon, South Korea"),
            ("넥스플렉스", "아이텍, 넥스플렉스 인수 계약금 완납", "코스닥 상장사 아이텍은 부산에쿼티파트너스(부산EP)의 주요 출자자로 추진 중인 고기능성 연성동박적층판(FCCL) 전문기업 넥스플렉스(NexFlex) 인수 계약금을 완납했다고 9일 밝혔다.", "충청북도"),
            ("넥스플렉스", "넥스플렉스 매각 추진", "넥스플렉스는 FCCL을 제조하는 기업이다.", "본사 충청북도 증평군"),
            ("컴포트랩", "기능성 속옷 브랜드 컴포트랩 매각", "", "서울특별시 강남구"),
            ("(주)컴포트랩", "컴포트랩(언더웨어 브랜드) 매각 추진", "", "서울특별시 강남구"),
        ]
        with patch("newsclipper.official_sites.build_opener", side_effect=AssertionError("unexpected network")):
            for target, title, snippet, address in cases:
                with self.subTest(target=target):
                    proof, = verified_site_evidence(target, [article(title, snippet)], DAY)
                    self.assertEqual((proof["target"], proof["country"], proof["basis"], proof["checked_on"]),
                                     (target, "KR", "verified_company_site", DAY.isoformat()))
                    self.assertIn(address, proof["evidence_text"])
                    self.assertTrue(proof["source_url"].startswith("https://"))

    def test_name_and_industry_must_belong_to_the_same_company(self):
        for target, title, body in (
            ("디앤티", "디앤티홀딩컴퍼니 지분 처분", "의료용 디스플레이 업체 디앤티홀딩컴퍼니를 인수했다."),
            ("디앤티홀딩컴퍼니", "의료용 디스플레이 기업 디앤티를 보유한 SPC", ""),
            ("디앤티", "의료용 디스플레이 업체 새빛, 디앤티 인수", ""),
            ("디앤티", "디앤티, 의료용 디스플레이 제조사 새빛 인수", ""),
            ("디앤티", "디앤티 인수", "매도인은 의료용 디스플레이 제조사다."),
            ("디앤티", "의료용 디스플레이 제조사 디앤티의 미국 자회사 매각", ""),
            ("디앤티", "의료용 디스플레이 제조사 디앤티 매각", "디앤티의 본사는 미국 뉴욕에 있다."),
            ("디앤티", "의료용 디스플레이 기업 디앤티는 국내 기업이 아니다", ""),
            ("컴포트랩", "신발 브랜드 컴포트랩 인수", ""),
            ("넥스플렉스", "넥스플렉스홀딩스, FCCL 사업 매각", ""),
        ):
            with self.subTest(title=title):
                self.assertEqual(verified_site_evidence(target, [article(title, body)], DAY), [])

    def test_proof_has_a_date_window_and_cannot_use_future_stories(self):
        rows = [article("속옷 브랜드 컴포트랩 매각")]
        self.assertFalse(verified_site_evidence("컴포트랩", rows, DAY - timedelta(days=1)))
        self.assertTrue(verified_site_evidence("컴포트랩", rows, DAY + timedelta(days=90)))
        self.assertFalse(verified_site_evidence("컴포트랩", rows, DAY + timedelta(days=91)))
        tomorrow = datetime(2026, 12, 13, 17, tzinfo=timezone.utc)
        self.assertFalse(verified_site_evidence("컴포트랩", [article(rows[0].title, seen=tomorrow)], DAY))

    def test_explicit_opt_in_and_exact_reviewed_url_required_for_reverification(self):
        with patch("newsclipper.official_sites.build_opener") as builder:
            self.assertFalse(reverify_site("넥스플렉스"))
            self.assertFalse(reverify_site("https://www.nexflex.co.kr/other", allow_network=True))
            builder.assert_not_called()
            for address, verified in (("본사 충청북도 증평군 증평읍 미암리 1071-1A", True),
                                      ("본사 충청북도 증평군 증평읍 미암리 1071-1A는 본사 주소가 아닙니다", False),
                                      ("영업팀 충청북도 증평군 증평읍 미암리 1071-1A", False)):
                page = BytesIO(f"<p>회사명 주식회사 넥스플렉스</p><p>{address}</p>".encode())
                page.headers = Message()
                page.headers["Content-Type"] = "text/html; charset=utf-8"
                builder.return_value.open.return_value = page
                self.assertEqual(reverify_site("넥스플렉스", allow_network=True), verified)
                self.assertEqual(builder.return_value.open.call_args.args[0].full_url,
                                 "https://www.nexflex.co.kr/sub/sub_01_02.php")
