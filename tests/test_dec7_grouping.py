import json
import unittest
from datetime import datetime, timedelta

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.corroborated_sales import fold_corroborated_sales
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import _merge_introduces_price_conflict, run_daily_preflight
from newsclipper.renderers import (
    _cluster_primary_item, _cluster_transaction_parties, _telegram_cluster_related_companies, _telegram_supplement_entries, render_json,
)

DAY = datetime.fromisoformat("2026-12-06T12:00:00+09:00")
QUERIES = load_queries()


class CorroboratedSalesTest(unittest.TestCase):
    def row(self, title, snippet="", day=0):
        return classify_item(NewsItem(title, f"https://source.example/{title}", "source.example",
                                      DAY + timedelta(days=day), snippet, "naver_news"), QUERIES)

    def fold(self, groups):
        parts = [IssueCluster(f"part-{i}", rows[0], rows) for i, rows in enumerate(groups)]
        return fold_corroborated_sales(parts, _merge_introduces_price_conflict)[0]

    def test_numeric_brand_sale_and_response(self):
        report = self.row("SK플래닛, 11번가 재매각 시동", "SK플래닛이 11번가 매각에 다시 나서고 있다.")
        reply = self.row("SK스퀘어, 11번가 재매각설에 확정된 사안 없다고 공시",
                         "자회사 에스케이플래닛의 11번가 재매각 추진 보도와 관련해 확정된 사안이 없다.")
        recap = self.row("11번가, SK플래닛 완전자회사 편입 1년 만에 재매각설")
        result = run_daily_preflight([report, reply, recap]).clusters
        self.assertEqual(len(result), 1)
        self.assertEqual(history_event_id(result[0]), "event:ownership-transfer:11번가")
        self.assertIs(_cluster_primary_item(result[0]), reply)
        self.assertEqual(_cluster_transaction_parties(result[0]), ["sk플래닛", "11번가"])
        self.assertIn("status:unconfirmed", material_event_facts(result[0]))

    def test_delivery_json_keeps_sale_parties_when_later_headline_is_selected(self):
        sale = self.row("SK플래닛, 11번가 재매각 시동", "SK플래닛이 11번가 매각에 다시 나서고 있다.")
        reply = self.row("SK스퀘어, 11번가 재매각설에 확정된 사안 없다고 공시",
                         "자회사 에스케이플래닛의 11번가 재매각 추진 보도와 관련해 확정된 사안이 없다.")
        recap = self.row("11번가, SK플래닛 완전자회사 편입 1년 만에 재매각설")
        bound, = run_daily_preflight([sale, reply, recap]).clusters
        followup = self.row("적자 늪 11번가 재매각설 '솔솔'…SK스퀘어 \"확정된 바 없다\"",
                            "SK스퀘어가 11번가 재매각설에 아직 확정된 바 없다고 밝혔다.", day=1)
        # A supplementary source is attached after the role-evidence pass.
        # The delivery filter picks its newer title while the observed cluster
        # still has the original representative.
        followup.item.metadata["_coalesced_event_id"] = bound.key
        bound.items.append(followup)
        payload = json.loads(render_json(Briefing(DAY, bound.items, [], delivery_clusters=[bound],
                                                  display_event_ids=[bound.key])))
        for field in ("events", "delivery_cards"):
            card, = payload[field]
            self.assertEqual(card["event_id"], "event:ownership-transfer:11번가")
            self.assertEqual(card["transaction_parties"], ["sk플래닛", "11번가"])
            self.assertEqual(len(card["source_links"]), 4)

    def test_old_bidder_is_not_the_new_bidder(self):
        old = self.row("기업은행, KDB생명 인수 검토 착수…비은행 경쟁력 강화 모색",
                       "앞서 산업은행은 한국투자금융지주를 우선협상대상자로 선정했으나 지난달 매각 협상을 종료했다.")
        new = self.row("산업은행, KDB생명 인수 우선협상대상자로 기업은행 선정",
                       "산업은행은 오늘 기업은행을 KDB생명 우선협상대상자로 선정했다.")
        self.assertNotIn("status:preferred-bidder", material_event_facts([old]))
        self.assertIn("status:preferred-bidder", material_event_facts([new]))

    def test_competing_bidder_is_not_folded_into_current_review(self):
        anchor = self.row("기업은행, KDB생명 인수 검토…확정된 바 없어")
        rival = self.row("KDB생명, 새 매각 도전…한빛캐피탈 인수 검토")
        parts = [IssueCluster("alias:kdb생명|acquisition", anchor, [anchor]),
                 IssueCluster("other-bidder", rival, [rival])]
        self.assertEqual(len(fold_corroborated_sales(parts, _merge_introduces_price_conflict)[0]), 2)

    def test_named_and_unnamed_company_need_one_buyer_country_and_business(self):
        named = self.row("삼성전자, 美 냉각업체 모덱서스와 인수 협상")
        same = self.row("삼성전자, 美 데이터센터 냉각기업 인수 추진")
        other_country = self.row("삼성전자, 中 데이터센터 냉각기업 인수 추진")
        failed = self.row("삼성전자, 미국 냉각업체 모덱서스 인수 무산")
        clusters = self.fold([[named], [same], [other_country], [failed]])
        self.assertEqual([len(c.items) for c in clusters], [2, 1, 1])
        self.assertEqual(history_event_id(clusters[0]), "event:deal:모덱서스|삼성전자|acquisition")
        self.assertEqual(_cluster_transaction_parties(clusters[0]), ["삼성전자", "모덱서스"])
        self.assertEqual(_telegram_cluster_related_companies(clusters[0]), [])

        other_target = self.row("삼성전자, 미국 냉각업체 온누리와 인수 협상")
        ambiguous = self.fold([[named], [other_target], [same]])
        self.assertEqual(len(ambiguous), 3)
        # A cluster with two incompatible targets is never absorbed as a whole.
        self.assertEqual(len(self.fold([[named], [same, other_country]])), 2)

    def test_prior_acquisition_amount_is_only_the_comparator(self):
        row = self.row("삼성전자, 모덱서스 인수 협상…성사되면 하만 80억 달러 넘는 역대 최대",
                       "거래가 성사되면 2017년 하만 인수(80억 달러)를 넘어선다.")
        self.assertNotIn("price:80억달러", material_event_facts([row]))

    def test_full_jv_sale_binds_the_named_plant_and_its_old_signing(self):
        first = self.row("SK온, 중국 창저우 법인 지분 매각",
                         "SK온은 8월 베이징BESK테크놀로지(BESK)의 보유 지분 49%를 매각하는 계약을 체결했다.")
        second = self.row("SK온, 中 창저우 합작법인 지분 매각…옌청에 생산 집중")
        different = self.row("SK온, 中 후이저우 합작법인 지분 매각")
        groups = self.fold([[first], [second], [different]])
        self.assertEqual([len(c.items) for c in groups], [2, 1])
        result = groups[0]
        self.assertEqual(history_event_id(result), "event:deal:besk|sk온|acquisition")
        self.assertEqual(_cluster_transaction_parties(result), ["sk온", "besk"])
        self.assertFalse({"status:completed", "status:contract"} & material_event_facts(result))
        self.assertIn(("8월 계약 체결", set()), _telegram_supplement_entries(_cluster_primary_item(result)))


if __name__ == "__main__":
    unittest.main()
