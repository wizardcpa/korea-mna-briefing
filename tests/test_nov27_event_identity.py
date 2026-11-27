import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import _material_additions, _receipt_transaction_signature, history_event_id
from newsclipper.event_semantics import minority_sale_proposal_adviser
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.issues import IssueCluster
from newsclipper.renderers import _paired_share_purchase_terms, render_telegram


DAY = datetime(2026, 11, 26, 16, tzinfo=timezone(timedelta(hours=9)))


def article(title, snippet="", *, code="one", origin="direct", metadata=None):
    return classify_item(NewsItem(
        title, "https://news.example/" + code, "test", DAY, snippet, origin, metadata or {},
    ), load_queries())


class November27IdentityTest(unittest.TestCase):
    def test_brand_headline_can_join_its_operator_contract(self):
        operator = article("에이피알, '닥터멜락신' 운영사 브랜드501의 지분 87.3% 인수 계약",
            "에이피알은 닥터멜락신 운영사 브랜드501의 지분 87.3%를 인수하는 계약을 체결했다.")
        abbreviated = article("에이피알, 더마 브랜드 '닥터멜락신' 품는다…3900억 투자해 경영권 확보",
            "인수가 완료되면 에이피알은 브랜드501의 최대주주가 된다.", code="two")
        self.assertEqual(len(run_daily_preflight([abbreviated, operator]).clusters), 1)
        separate = article("에이피알, 닥터멜락신 상표권 인수", "브랜드501 보유 상표권만 별도로 양도한다.", code="three")
        self.assertEqual(len(run_daily_preflight([separate, operator]).clusters), 2)

    def test_spac_vote_without_spac_name_can_join_identified_vote(self):
        named = article("솔리스-한화플러스제5호스팩, 합병 승인…내년 1월 상장",
            "양사 주주총회에서 합병안이 가결됐다.")
        abbreviated = article("솔리스, 스팩합병 주총 통과…내년 1월 코스닥 입성", code="vote")
        clusters = run_daily_preflight([named, abbreviated]).clusters
        self.assertEqual(len(clusters), 1)
        self.assertIn("한화플러스제5호스팩|솔리스", history_event_id(clusters[0]))
        for second_title, second_snippet in [
            ("솔리스, 스팩합병 주총 통과…내년 1월 코스닥 입성", "솔리스와 미래에셋제12호스팩은 합병 안건을 가결했다."),
            ("솔리스, 미래에셋스팩12호와 합병 주총 통과…내년 1월 입성", ""),
        ]:
            with self.subTest(second_title=second_title):
                second = article(second_title, second_snippet, code="other")
                self.assertEqual(len(run_daily_preflight([named, second]).clusters), 2)

    def test_transliterated_minority_purchase_reuses_only_matching_stake(self):
        old = article("삼성D, 'ams 오스람' 지분 9.1% 인수…최대 주주 등극")
        new = article("삼성디스플레이, ams OSRAM 지분 9.1% 인수…차세대 마이크로LED 협력")
        later = article("삼성디스플레이, ams OSRAM 지분 15.1% 인수")
        self.assertEqual(_receipt_transaction_signature(new), ("삼성디스플레이", "amsosram", "stake:9.1"))
        self.assertEqual(_receipt_transaction_signature(new), _receipt_transaction_signature(old))
        self.assertNotEqual(_receipt_transaction_signature(new), _receipt_transaction_signature(later))

    def test_named_minority_purchase_supports_largest_shareholder_republication(self):
        purchase = article("삼성디스플레이, ams오스람 지분 9.1% 매입···최대주주 된다",
            "ams 오스람 지분 9.1%를 매입하는 투자계약을 맺었다.")
        shorter = article("삼성D, ams오스람 최대주주 등극", "양사는 지분 투자와 별도로 공동개발한다.", code="two")
        clusters = run_daily_preflight([purchase, shorter]).clusters
        self.assertEqual(len(clusters), 1)
        self.assertEqual({r.event_type for r in clusters[0].items}, {"minority_equity"})

    def test_minority_sale_receipt_of_proposals_requires_current_named_target(self):
        title = "'4조대어' SK팜테코, 소수지분 매각 본격화"
        detail = "SK는 UBS를 매각 주관사로 두고 잠재 투자자들에게서 SK팜테코 지분거래 방안을 받아 보고 있다."
        self.assertEqual(minority_sale_proposal_adviser(title, detail), "UBS")
        self.assertFalse(minority_sale_proposal_adviser(title, detail.replace("SK팜테코", "다른회사")))
        self.assertFalse(minority_sale_proposal_adviser(title, "지난해 " + detail))
        primary = article(title, detail)
        supporting = article("SK 팜테코 소수지분 매각…맥쿼리 등 관심", "맥쿼리자산운용이 원매자로 거론된다.", code="interest")
        cluster = IssueCluster("event:ownership-transfer:sk팜테코", primary, [primary, supporting])
        brief = Briefing(DAY, cluster.items, [], delivery_clusters=[cluster])
        public = render_telegram(brief)
        self.assertIn("매각 주관사 UBS", public)
        self.assertNotIn("관련 회사: 맥쿼리", public)

    def test_share_legs_require_same_issuer_target_date_ratio_and_source_amounts(self):
        news = article("에이피알, 닥터멜락신 인수 계약…약 3900억원",
            "에이피알은 닥터멜락신 운영사 브랜드501의 지분 87.3%를 취득하기로 했다. "
            "구주 74.35%를 약 3200억원에 사들이고 신주 12.95%를 700억원에 취득한다.")
        filings = []
        for form, amount in [("주요사항보고서(타법인주식및출자증권양수결정)", "320,024,092,268"),
                             ("타법인주식및출자증권취득결정", "70,000,000,000")]:
            roles = {"target": ["브랜드501 (BRAND501 Corp.)"]}
            if "양수" in form:
                roles["seller"] = ["기존 주주"]
            metadata = {"dart_detail_status": "ok", "transaction_type": "acquisition", "transaction_party_roles": roles,
                        "transaction_material_fields": {"target": roles["target"][0], "transaction_amount": amount,
                                                       "closing_date": "2026-12-31", "holding_ratio": "87.30"}}
            filings.append(article("에이피알 - " + form, form, origin="dart", code=form, metadata=metadata))
        cluster = IssueCluster("event:deal:브랜드501|에이피알|acquisition", news, [news, *filings])
        self.assertEqual(_paired_share_purchase_terms(cluster),
                         ("브랜드501 지분 87.3% 취득 예정 · 구주 약 3,200억 원 / 신주 700억 원", "stake-ratio:87.3"))
        for key, replacement in [("target", "다른회사"), ("holding_ratio", "88"), ("closing_date", "2027-01-01"),
                                 ("transaction_amount", "72,000,000,000")]:
            fields = filings[1].item.metadata["transaction_material_fields"]
            previous = fields[key]
            fields[key] = replacement
            with self.subTest(key=key):
                self.assertIsNone(_paired_share_purchase_terms(cluster))
            fields[key] = previous
        news.item.raw_snippet = "에이피알은 브랜드501을 인수한다. 총 대금은 약 3900억원이다."
        self.assertIsNone(_paired_share_purchase_terms(cluster))

    def test_refined_headline_price_preserves_a_reported_revision(self):
        prior = {"price:2.3조원"}
        self.assertFalse(_material_additions({"price:2.2647조원"}, prior))
        self.assertTrue(_material_additions({"price:2.2647조원"}, prior, explicit_price_change=True))
        self.assertTrue(_material_additions({"price:2.2447조원"}, prior))

    def test_parallel_absorptions_keep_one_link_and_one_id_per_target(self):
        items = []
        for target in ("커넥터스", "파인드폼"):
            metadata = {"transaction_type": "merger", "dart_detail_status": "ok", "corp_code": "01743856",
                "transaction_parties": ["하고하우스", target], "transaction_party_roles": {"merger_party": [target]},
                "transaction_material_fields": {"ownership_relationship": "계열회사", "effective_date": "2026년 12월 30일",
                    "merger_ratio": f"(주)하고하우스 : (주){target} = 1 : 0.0000000", "target": target}}
            items.append(article("하고하우스 - 회사합병결정", "회사합병결정", code=target, origin="dart", metadata=metadata))
        clusters = run_daily_preflight(items).clusters
        ids = {history_event_id(cluster) for cluster in clusters}
        self.assertEqual(ids, {"event:deal:커넥터스|하고하우스|merger", "event:deal:파인드폼|하고하우스|merger"})
        briefing = Briefing(DAY, items, items, delivery_clusters=clusters)
        text = render_telegram(briefing)
        self.assertIn("계열 2사 합병 결정", text)
        for item in items:
            target = item.item.metadata["transaction_party_roles"]["merger_party"][0]
            self.assertIn(target + " 합병 결정", text)
            self.assertEqual(text.count(item.item.url), 1)
