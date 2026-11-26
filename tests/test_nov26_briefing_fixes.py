"""November 26 briefing fixes, replayed from the production collection input."""
import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.company_extractor import clean_company_candidate
from newsclipper.dart_details import is_dart_schema_label_value
from newsclipper.event_history import (
    _delivered_completion_filing_covers, _headline_bridge_candidate, _headline_bridge_matches, history_event_id,
    material_event_facts,
)
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import _CORPORATE_TRANSACTION_RE, _SINGLE_PROPERTY_RE, run_pre_send_quality_gate, strip_legal_form
from newsclipper.renderers import _is_low_value_dart_cluster, public_cluster_section
from newsclipper.sources.title_recovery import strip_publisher_suffix
from newsclipper.event_history import _deal_disclaimer_status_fact
from newsclipper.target_market import foreign_target_signal, prepare_target_markets, recheck_publication_target_markets
from newsclipper.taxonomy import is_evaluative_deal_commentary

NOW = datetime.fromisoformat("2026-11-26T08:12:00+09:00")
ROWS = json.loads((Path(__file__).parent / "fixtures/nov26_briefing_items.json").read_text(encoding="utf-8"))["groups"]


class November26BriefingFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_queries()
        cls.saved = {}

    def clusters(self, group):
        if group not in self.saved:
            raw = [NewsItem(**{**copy.deepcopy(row), "published_at": datetime.fromisoformat(row["published_at"])})
                   for row in ROWS[group]]
            canonical, _ = _coalesce_recent_canonical_items(raw)
            rows = [classify_item(item, self.config) for item in canonical]
            self.saved[group] = run_daily_preflight([row for row in rows if is_relevant(row.item, row)]).clusters
        return copy.deepcopy(self.saved[group])

    def gate(self, clusters):
        return run_pre_send_quality_gate(clusters, selected_event_ids=[history_event_id(c) for c in clusters], as_of=NOW)

    def held(self, result, event_id):
        return [entry.reason_codes for entry in result.review_entries if entry.event_id == event_id]

    def test_filing_parties_in_legal_presentation_are_valid(self):
        self.assertEqual(strip_legal_form("재단법인 아산사회복지재단"), "아산사회복지재단")
        self.assertEqual(strip_legal_form("SK이노베이션(주) (SK Innovation Co., Ltd.)"), "SK이노베이션")
        self.assertEqual(strip_legal_form("SK아이이테크놀로지(주)(SK ie technology Co., Ltd.)"), "SK아이이테크놀로지")
        # A filing's seller written as a foundation does not hold the deal.
        clusters = self.clusters("greenfood")
        filing = next(c for c in clusters if any(item.item.origin == "dart" for item in c.items))
        result = self.gate(clusters)
        self.assertNotIn(["dart_schema_party"], self.held(result, history_event_id(filing)))
        self.assertIn(history_event_id(filing), result.public_event_ids)
        # Nor does a merger party written with its English name.
        clusters = self.clusters("skiet")
        merger = next(c for c in clusters if any(item.item.origin == "dart" and "합병" in item.item.title
                                                 for item in c.items))
        result = self.gate(clusters)
        self.assertFalse(any("dart_schema_party" in codes for codes in self.held(result, history_event_id(merger))))


    def test_short_forms_of_one_securities_firm_are_one_deal(self):
        ids = {history_event_id(cluster) for cluster in self.clusters("daol")
               if any(item.story_role in {"transaction", "status_update"} for item in cluster.items)
               and history_event_id(cluster).startswith("event:ownership-transfer:")}
        # 다올증권, 다올투자證 and 다올투자증권 all name the listed issuer.
        self.assertEqual(ids, {"event:ownership-transfer:다올투자증권"})

    def test_times_scopes_categories_and_predicates_are_not_parties(self):
        for word in ("내달", "외국", "공급사", "간납사", "도약"):
            self.assertEqual(clean_company_candidate(word), "", word)
        self.assertEqual(clean_company_candidate("한덕철광"), "한덕철광")
        # Relationship-table rows of a merger filing are not its sellers.
        self.assertTrue(is_dart_schema_label_value("매출거래"))
        self.assertTrue(is_dart_schema_label_value("채권"))
        ids = {history_event_id(cluster) for cluster in self.clusters("smgukil")}
        self.assertFalse(any("도약" in value for value in ids), ids)

    def test_a_sent_completion_filing_covers_the_next_reports_of_that_completion(self):
        filing = "에스엠국일 - 합병등종료보고서(합병)"
        groups = [{"에스엠국일"}, {"한덕철광"}]
        self.assertTrue(_delivered_completion_filing_covers(
            filing, groups, ["SM그룹 에스엠국일, 한덕철광 합병 완료…제지 넘어 종합 제조기업 도약"]))
        # A report that is not about the completion is not covered.
        self.assertFalse(_delivered_completion_filing_covers(filing, groups, ["에스엠국일, 한덕철광 합병 추진"]))
        # A decision filing is not a completion.
        self.assertFalse(_delivered_completion_filing_covers(
            "에스엠국일 - 주요사항보고서(회사합병결정)", groups, ["에스엠국일, 한덕철광 합병 완료"]))


    def test_a_lost_ship_order_is_not_a_deal(self):
        rows = [NewsItem(**{**copy.deepcopy(row), "published_at": datetime.fromisoformat(row["published_at"])})
                for row in ROWS["hanwha_thai"]]
        relevant = [row for row in (classify_item(item, self.config) for item in rows) if is_relevant(row.item, row)]
        self.assertEqual(relevant, [])

    def test_a_staff_dormitory_sale_is_a_property_sale(self):
        title = "신한은행 성수동 합숙소 매각 '난항'...1100억대 딜 무산 기로"
        self.assertTrue(_SINGLE_PROPERTY_RE.search(title))
        self.assertFalse(_CORPORATE_TRANSACTION_RE.search(title))
        result = self.gate(self.clusters("dormitory"))
        self.assertEqual(result.public_event_ids, [])

    def test_evaluative_frames_without_a_milestone_are_commentary(self):
        for title in ("SK스퀘어 '국민내비' 티맵 외국 매각 … 안이한 보안의식 '도마'",
                      "“OP모빌리티 매각·로봇 액추에이터…현대모비스, A/S 다음 먹거리 통할까”",
                      "다올투증 매물에 원매자 '두 갈래 셈법'…DB손보 지분 우위 속 금융지주 '30% 룰' 변수"):
            self.assertTrue(is_evaluative_deal_commentary(title), title)
        for title in ("다올증권, 경영권 매각 추진…회사측은 \"구체적 결정사항 없어\"",
                      "KISCO홀딩스, 한국철강 공개매수에 853억 투입…지분 80% 육박",
                      "한화, 아워홈 인수 확정…'셈법' 끝났다"):
            self.assertFalse(is_evaluative_deal_commentary(title), title)
        # The same-day analysis of the 다올투자증권 sale joins its deal card.
        clusters = self.clusters("daol")
        card = next(c for c in clusters if history_event_id(c) == "event:ownership-transfer:다올투자증권")
        analyses = [c for c in clusters if any("셈법" in item.item.title for item in c.items)]
        self.assertTrue(analyses and all(c is card for c in analyses), [history_event_id(c) for c in analyses])


    def test_a_changed_deal_term_in_the_headline_is_a_visible_update(self):
        clusters = self.clusters("skiet")
        merger = next(c for c in clusters if any("30% 인상" in item.item.title for item in c.items))
        self.assertIn("status:terms-revised", material_event_facts(merger))

    def test_the_completion_bridge_reads_a_group_prefixed_lead(self):
        cluster = self.clusters("smgukil")[0]
        candidate = _headline_bridge_candidate(history_event_id(cluster), cluster.items, {}, {})
        self.assertIsNotNone(candidate)
        filing = "에스엠국일 - 합병등종료보고서(합병)"
        projected = classify_item(NewsItem(filing, "https://dart.fss.or.kr/x", "dart.fss.or.kr",
                                           datetime.fromisoformat("2026-11-25T08:11:00+09:00"), "", "news_search"),
                                  self.config)
        self.assertTrue(_headline_bridge_matches(candidate[0], candidate[1], candidate[3], filing, projected))


    def placed(self, group):
        clusters = self.clusters(group)
        prepare_target_markets(clusters, NOW.date())
        recheck_publication_target_markets(clusters, [item for c in clusters for item in c.items], as_of=NOW)
        return clusters

    def test_named_unregistered_korean_targets_are_domestic(self):
        # A won price tied to the deal, Korean parties and no foreign place.
        for group, name in (("greenfood", "메디굿파트너스"), ("lbpe", "유정시스템")):
            cluster = next(c for c in self.placed(group) if any(name in item.item.title for item in c.items))
            self.assertEqual(public_cluster_section(cluster), "국내 M&A", group)

    def test_english_country_exchange_and_legal_form_locate_a_target_abroad(self):
        cluster = self.clusters("austral")[0]
        self.assertTrue(foreign_target_signal(cluster))
        self.assertNotEqual(public_cluster_section(self.placed("austral")[0]), "국내 M&A")


    def test_a_signed_agreement_in_the_lead_beneath_a_plan_headline_is_a_contract(self):
        cluster = self.clusters("lbpe")[0]
        self.assertIn("status:contract", material_event_facts(cluster))

    def test_a_company_saying_nothing_is_decided_is_a_status(self):
        self.assertEqual(_deal_disclaimer_status_fact("다올투자증권, 경영권 매각설에 “구체적으로 결정된 사항 없어”"),
                         "status:unconfirmed")
        self.assertEqual(_deal_disclaimer_status_fact("A사, B사 인수 결정"), "")

    def test_procedural_small_merger_result_reports_are_not_cards(self):
        clusters = self.clusters("procedural")
        procedural = [c for c in clusters if "소규모합병" in c.representative.item.title]
        self.assertTrue(procedural)
        self.assertTrue(all(_is_low_value_dart_cluster(c) for c in procedural))
        # A correction of a share disposal is still a filing card.
        correction = [c for c in clusters if "기재정정" in c.representative.item.title]
        self.assertTrue(correction and not any(_is_low_value_dart_cluster(c) for c in correction))

    def test_reports_of_one_sanction_are_one_card(self):
        clusters = self.clusters("sanction")
        journalist = [c for c in clusters if any("기자" in item.item.title and "50억" in item.item.title for item in c.items)]
        self.assertEqual(len(journalist), 1, [history_event_id(c) for c in journalist])
        insiders = [c for c in clusters if any("임직원" in item.item.title for item in c.items)]
        self.assertTrue(insiders and insiders[0] is not journalist[0])


    def test_a_site_label_right_after_the_truncated_headline_is_removed(self):
        self.assertEqual(
            strip_publisher_suffix("모바일어플라이언스 상폐 위기…경영권 사고팔았던 이재신·대광 '맞손' - 딜사이트",
                                   "모바일어플라이언스 상폐 위기…경영권 사고팔았던 이재신·대광 '맞손..."),
            "모바일어플라이언스 상폐 위기…경영권 사고팔았던 이재신·대광 '맞손'")
        # A dash that belongs to an untruncated headline stays.
        self.assertEqual(strip_publisher_suffix("A사, B사 인수 - 2보", "A사, B사 인수 - 2보"), "A사, B사 인수 - 2보")


    def test_standalone_evaluative_commentary_is_not_delivered(self):
        # No same-day 티맵 deal card exists, so the critique stands alone.
        self.assertFalse(any("도마" in item.item.title for c in self.clusters("tmap") for item in c.items))


if __name__ == "__main__":
    unittest.main()
