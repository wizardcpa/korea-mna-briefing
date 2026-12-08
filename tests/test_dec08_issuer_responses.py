"""An optional public tender and a reported price are separate from the signed stake deal."""
import unittest
from datetime import datetime, timedelta

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.company_extractor import disclosed_holder_sale
from newsclipper.event_history import _receipt_identity_comparison_facts, event_url_hash, history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _cluster_transaction_parties, _cluster_primary_item, _telegram_delivered_facts, _telegram_material_update_extra, public_cluster_section
from newsclipper.tender_responses import partition_tender_responses

DAY = datetime.fromisoformat("2026-12-07T17:00:00+09:00")


class IssuerResponseTest(unittest.TestCase):
    def news(self, title, snippet="", day=DAY):
        return classify_item(NewsItem(title, "https://example.org/" + str(len(title)), "보도", day, snippet, "naver_news"), load_queries())

    def test_issuer_response_joins_short_names_and_separates_legislation(self):
        lead = self.news('유진투자증권 "다올 인수, 주주 권익 보호…공개매수는 미정"',
                         "유진투자증권은 앞서 다올투자증권 최대주주 등과 지분 매매계약을 체결했다.")
        critic = self.news('자대위, 유진-다올 인수 우려…유진證 "공개매수 결정된 바 없어"')
        committee = self.news('자대위, 다올 인수 방식에 우려…유진투자증권 "공개매수 미정"',
                              "자대위는 유진투자증권의 다올투자증권 거래를 예로 들었다.")
        law = self.news("자본시장대전환위, 의무공개매수 50%+1주 제동…입법 변수")
        introduced = self.news("국회, 자본시장법 의무공개매수 법안 본회의 통과")
        result = run_daily_preflight([lead, critic, committee, law, introduced])
        cluster = next(c for c in result.clusters if critic in c.items)
        self.assertEqual(set(r.item.title for r in cluster.items), {lead.item.title, critic.item.title, committee.item.title})
        self.assertEqual(history_event_id(cluster), "event:deal:다올투자증권|유진투자증권|acquisition")
        self.assertEqual(_cluster_primary_item(cluster).item.url, lead.item.url)
        self.assertEqual(material_event_facts(cluster), {"condition:tender-decision-pending"})
        self.assertNotIn("status:tender-offer", _telegram_delivered_facts(cluster))
        policy = next(c for c in result.clusters if law in c.items)
        self.assertEqual(public_cluster_section(policy), "법·제도")
        self.assertIn("policy-status:passed", material_event_facts(policy))
        self.assertNotIn("status:tender-offer", _telegram_delivered_facts(policy))

    def test_other_bidders_and_real_tenders_are_independent(self):
        lead = self.news('유진투자증권 "다올 인수, 공개매수 미정"', "다올투자증권의 지배주주 지분을 인수했다.")
        competing = self.news("누리증권, 다올투자증권 인수 추진…소액주주 보호 약속", "유진투자증권과 경쟁한다.")
        launched = self.news("유진투자증권, 다올투자증권 지분 공개매수 개시")
        old = self.news("유진투자증권 다올투자증권 인수 우려", day=DAY-timedelta(days=14))
        remainder, clusters = partition_tender_responses([lead, competing, old])
        self.assertEqual(remainder, [competing, old])
        self.assertEqual(clusters[0].items, [lead])
        untouched, responses = partition_tender_responses([lead, launched])
        self.assertEqual(untouched, [lead, launched])
        self.assertFalse(responses)
        self.assertIn("status:tender-offer", material_event_facts([launched]))

    def test_estimate_does_not_override_an_unconfirmed_response(self):
        reply = self.news('삼성전자, 美 냉각업체 모덱서스 인수설에 "확정된 사항 없어"')
        estimate = self.news("삼성전자, 20조 규모 美 데이터센터 냉각업체 모덱서스 인수 추진",
                             "성사될 경우 역대 최대. 보도는 익명 소식통을 인용했다.")
        rows = [reply, estimate]
        cluster = IssueCluster("candidate", reply, rows)
        facts = material_event_facts(cluster)
        self.assertIn("status:unconfirmed", facts)
        self.assertFalse(any(f.startswith("price:") for f in facts),facts)
        self.assertIsNone(_telegram_material_update_extra(reply, [estimate], facts))
        signed = self.news("삼성전자, 모덱서스 18조원에 인수계약 체결", day=DAY+timedelta(hours=1))
        self.assertIn("price:18조원", material_event_facts([*rows,signed]))

    def test_joining_another_contest_is_not_a_failed_or_won_bid(self):
        background = self.news("중앙일보 인수 실패한 OK금융, JTBC 인수전 뛰어들었다",
                               "이후 본입찰에서 우선협상대상자로 선정된 이후에도 승인을 받아야 한다.")
        direct = self.news("OK금융그룹, JTBC 인수전에 참여…본입찰은 1월 15일 마감")
        self.assertEqual(background.deal_status, "process")
        cluster = IssueCluster("one", background, [background, direct])
        self.assertEqual(_cluster_primary_item(cluster), direct)
        facts = material_event_facts(cluster)
        self.assertIn("status:bidder-entry", facts)
        self.assertFalse({"status:failed","status:preferred-bidder","status:binding-bid"} & facts, facts)
        self.assertFalse({"status:failed","status:preferred-bidder","status:binding-bid"} & _telegram_delivered_facts(cluster))
        winning = self.news("OK금융그룹, JTBC 인수전 우선협상대상자 선정")
        self.assertIn("status:preferred-bidder", material_event_facts([background, direct, winning]))

    def test_signed_holder_sale_binds_declared_buyer_and_control_effect(self):
        title = "[종목 브리핑] 이석환, 한익스프레스 지분 39.77% 매각 계약"
        body = ("한익스프레스(014130) 최대주주 이석환 부회장이 보유한 보통주 470만주를 주식회사 산뜻에 "
                "매각하는 계약을 체결했다. 한익스프레스는 7일 최대주주 변경을 수반하는 주식매매계약을 "
                "공시했으며, 거래 종결일은 오는...")
        row = self.news(title, body)
        cluster, = run_daily_preflight([row]).clusters
        self.assertEqual((row.event_type, row.deal_status, row.control_effect), ("mna", "signed", "control_transfer"))
        self.assertEqual(row.item.metadata["transaction_party_roles"],
                         {"seller": ["이석환"], "target": ["한익스프레스"], "buyer": ["산뜻"]})
        self.assertEqual(set(_cluster_transaction_parties(cluster)), {"이석환", "산뜻", "한익스프레스"})
        self.assertIn("status:contract", material_event_facts(cluster))
        self.assertNotIn("status:completed", material_event_facts(cluster))
        for alternate in (
            body.replace("최대주주 변경을 수반하는", "최대주주 변경 가능성이 있는"),
            body.replace("한익스프레스는 7일", "다른회사는 7일"),
            body + " 경영권은 그대로 유지된다.",
        ):
            with self.subTest(body=alternate):
                self.assertIsNone(disclosed_holder_sale(title, alternate))
                self.assertNotEqual(self.news(title, alternate).control_effect, "control_transfer")

    def test_unconfirmed_reply_links_only_its_verified_unpriced_talks(self):
        pair_id = "event:deal:모덱서스|삼성전자|acquisition"
        title = '삼성전자, 美 냉각업체 모덱서스 인수설에 "확정된 사항 없어"'
        delivered = "삼성전자, 美 데이터센터 냉각업체 모덱서스와 인수 협상"
        url = "https://www.busan.com/view/busan/view.php?code=2026120612362674277"
        previous = DAY - timedelta(days=1)

        def prior(sent_title, *, matched=True, facts=(), issuer_title=title, event_id=pair_id):
            row = self.news(issuer_title)
            entry = {"last_sent": previous.isoformat(), "facts": list(facts)}
            _receipt_identity_comparison_facts(
                [(sent_title, url, previous)], {event_id: [row]}, {event_id: entry},
                {event_url_hash(url): {event_id}} if matched else {}, as_of=DAY,
            )
            return row.item.metadata.get("_prior_inquiry_report")

        self.assertEqual(prior(delivered)["url"], url)
        self.assertIsNone(prior(delivered, matched=False))
        self.assertIsNone(prior(delivered, facts=["status:unconfirmed"]))
        for wrong in (title, delivered.replace("삼성전자", "누리전자"), delivered.replace("모덱서스", "모덱서스홀딩스"),
                      delivered + " 결렬", delivered.replace("인수 협상", "20조원 인수 협상")):
            self.assertIsNone(prior(wrong), wrong)
        self.assertIsNone(prior("삼성전자, 냉각기업과 인수 협상", issuer_title=title.replace("모덱서스", "냉각기업"),
                                event_id=pair_id.replace("모덱서스", "냉각기업")))

    def test_repeat_of_issuers_own_sale_response_survives_legacy_ledger_name(self):
        current = self.news('다올투자증권 경영권 매각설…회사는 “결정된 사항 없다”')
        prior = '다올증권, 경영권 매각 추진…회사측은 "구체적 결정사항 없어"'
        current_id = "event:ownership-transfer:다올투자증권"
        previous, url = DAY - timedelta(days=1), "https://example.org/previous-dispatch"
        key = "event:ownership-transfer:다올증권"

        def already_sent(title, owner):
            facts = _receipt_identity_comparison_facts(
                [(title, url, previous)], {current_id: [current]}, {owner: {"last_sent": previous.isoformat()}},
                {event_url_hash(url): {owner}}, as_of=DAY,
            )
            return facts.get(current_id, set())

        self.assertIn("status:unconfirmed", already_sent(prior, key))
        self.assertNotIn("status:unconfirmed", already_sent(prior, "event:ownership-transfer:다올저축은행"))
        self.assertNotIn("status:unconfirmed", already_sent(prior.replace("다올증권", "누리증권"), key))
        self.assertNotIn("status:unconfirmed", already_sent(prior.replace("회사측은", "전문가는"), key))
