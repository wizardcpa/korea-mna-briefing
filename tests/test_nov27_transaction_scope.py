from datetime import datetime
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.preflight import run_daily_preflight
from newsclipper.issues import bidder_withdrawal_event_key
from newsclipper.models import NewsItem
from newsclipper.renderers import _transaction_status_label
from newsclipper.transaction_claims import amount_role_claims


class TransactionScopeTests(unittest.TestCase):
    def article(self, title, snippet=""):
        day = datetime.fromisoformat("2026-11-26T18:30:00+09:00")
        return classify_item(NewsItem(title, "https://example.kr/report", "news", day, snippet), load_queries())

    def test_withdrawal_and_contribution_to_another_target(self):
        article = self.article("[단독] 신세계, HLL중앙 인수전 발 뺐다…중앙일보 730억 투자에 무게")
        self.assertEqual(bidder_withdrawal_event_key(article), "bidder-withdrawal:신세계|hll중앙:acquisition")
        self.assertEqual(_transaction_status_label(article), "인수 참여 철회")
        self.assertNotIn("price:730억원", material_event_facts([article]))

    def test_financing_and_valuation_do_not_price_company_shares(self):
        for title, role in [
            ("호텔 개발 PF 2.1조 인수", "financing"),
            ("진우엔지니어링 500억 EB 인수", "financing"),
            ("RCPS 상환권 없애고 750억 유치…SK스토아 인수 속도", "financing"),
            ("'4조대어' SK팜테코 소수지분 매각", "enterprise_value"),
        ]:
            with self.subTest(title=title):
                self.assertEqual(amount_role_claims(title)[0]["role"], role)
                self.assertFalse(any(f.startswith("price:") for f in material_event_facts([self.article(title)])))

        news = self.article("누리금융, 가온물류 지분 51%를 750억원에 인수")
        self.assertIn("price:750억원", material_event_facts([news]))
        financing = self.article("RCPS 상환권 없애고 750억 유치…SK스토아 인수 속도")
        # Funds raised for a named pending acquisition belong to that sale,
        # not to a standalone commentary card.
        self.assertEqual(history_event_id(run_daily_preflight([financing]).clusters[0]),
                         "event:ownership-transfer:sk스토아")

    def test_debt_underwriting_personnel_and_intervention_claims(self):
        for title in [
            "대신PE, 진우엔지니어링 500억 EB 인수…국민성장펀드 첫 투자",
            "증권 3사, 힐튼 개발 PF 2.1조 인수…셀다운 관건",
            "삼성화재, 2조2647억 해외 인수 앞두고 손익·감사 전문가 중용",
            "유진그룹, 'YTN 인수 내가 도왔다' 보도는 명백한 허위",
        ]:
            with self.subTest(title=title):
                item = self.article(title)
                self.assertFalse(is_relevant(item.item, item))

    def test_tender_submitter_and_dated_property_close(self):
        tender = self.article("케이아이엔엑스 공개매수 주체, 정부승인 서류 제출",
            "최종 지분구조는 미확정. 케이아이엔엑스(093320)는 공개매수를 추진하는 "
            "한국인터넷인프라홀딩스 유한회사가 필요적 정부승인 관련 서류를 정부기관에 제출했다고 공시했다.")
        self.assertIn("한국인터넷인프라홀딩스", tender.item.metadata["companies"])
        self.assertNotIn("지분구조", tender.item.metadata["companies"])
        self.assertNotIn("status:regulatory-approved", material_event_facts([tender]))
        title = "스틱얼터너티브, 2700억원에 수서역 '로즈데일빌딩' 인수"
        closed = self.article(title, "스틱얼터너티브자산운용이 8월 우선협상대상자로 선정된 지 3개월 만에 로즈데일빌딩 인수를 완료했다고 26일 밝혔다.")
        self.assertIn("status:completed", material_event_facts([closed]))
        self.assertNotIn("status:preferred-bidder", material_event_facts([closed]))
        pending = self.article(title, "26일 발표했다. 로즈데일빌딩 인수를 완료하면 대금을 지급한다.")
        self.assertNotIn("status:completed", material_event_facts([pending]))
        for evidence in ("스틱얼터너티브는 지난 8월 26일 로즈데일빌딩 인수를 완료했다.",
                         "한빛자산운용은 26일 로즈데일빌딩 인수를 완료했다.",
                         "스틱얼터너티브는 로즈데일빌딩 인수를 완료했다는 소문이 26일 근거 없다고 설명했다."):
            with self.subTest(evidence=evidence):
                self.assertNotIn("status:completed", material_event_facts([self.article(title, evidence)]))
