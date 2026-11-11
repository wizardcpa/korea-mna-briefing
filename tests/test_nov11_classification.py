from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight, _reconcile_internal_merger_filings, _attach_current_tender_filings
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.event_history import history_event_id
from newsclipper.renderers import public_cluster_section
from newsclipper.taxonomy import is_acquisition_investment_participation


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat("2026-11-11T08:12:00+09:00")
QUERIES = json.loads((ROOT / "config/queries.json").read_text(encoding="utf-8"))


def classify(title, snippet="", suffix="current"):
    return classify_item(NewsItem(title, f"https://example.com/{suffix}", "fixture", NOW, snippet, "naver_news"), QUERIES)


class November11ClassificationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows = json.loads((ROOT / "tests/fixtures/nov11_classification_observations.json").read_text(encoding="utf-8"))["items"]
        raw = [NewsItem(**{**row, "published_at": datetime.fromisoformat(row["published_at"])}) for row in rows]
        cls.observations, _ = _coalesce_recent_canonical_items(raw)

    def actual(self, url_piece):
        raw = next(item for item in self.observations if url_piece in item.url)
        return classify_item(deepcopy(raw), QUERIES)

    def test_actual_public_premises_is_not_company_sale(self):
        row = self.actual("135001228")
        self.assertEqual(row.event_type, "non_deal")
        self.assertFalse(is_relevant(row.item, row))
        for title in ("경기도청 매각 반발", "서울시청 매각 검토", "지자체 공유재산 양도 논란"):
            with self.subTest(title=title):
                item = classify(title, "주민들은 공공 청사 매각 검토의 철회를 요구했다.")
                self.assertEqual(item.event_type, "non_deal")
        for title, snippet in (
            ("공공기관 새빛, 한빛 사업부 매각 계약 체결", "지역 청사 매각 논의와 별개로 영업권과 인력을 이전한다."),
            ("한빛, 새빛 지분 100% 인수 계약 체결", "시청 건물 옆에 본사를 둔 기업의 경영권 인수다."),
        ):
            self.assertEqual(classify(title, snippet).event_type, "mna")

    def test_actual_funding_advice_and_institution_cooperation_are_services(self):
        for url_piece in ("NISX20261110_0003862632", "1160284173451709"):
            row = self.actual(url_piece)
            self.assertEqual((row.event_type, row.story_role), ("non_deal", "service"))
            self.assertFalse(is_relevant(row.item, row))
        for title in (
            "한빛진흥원, 벤처협회와 스타트업 투자유치 협력",
            "한빛회계법인, 로봇 스타트업 투자유치 자문 제공",
            "한빛센터, 기업 투자유치 성장 로드맵 공개",
        ):
            row = classify(title, "기업의 투자 유치와 사업 확장을 위한 자문을 제공했다. 기업별 상담을 진행했다.")
            self.assertFalse(is_relevant(row.item, row))

    def test_actual_receipt_survives_advice_background_without_disclosed_amount(self):
        for title, snippet in (
            ("새빛, 시드 투자 유치…AI 자문 서비스 확대", "새빛은 투자사로부터 시드 투자를 유치했다. 투자금액은 비공개다."),
            ("새빛, 한빛벤처스로부터 투자 유치", "스타트업 새빛은 한빛벤처스로부터 투자를 유치했다. 후속 성장 자문을 제공받는다."),
            ("새빛, 시리즈 A 투자 유치…지원 프로그램 결실", "새빛은 신규 투자를 유치했다. 기업 성장 자문을 제공하는 지원 프로그램에 참가했다."),
        ):
            with self.subTest(title=title):
                row = classify(title, snippet)
                self.assertEqual(row.event_type, "startup_funding")
                self.assertTrue(is_relevant(row.item, row))

    def test_actual_internal_merger_industry_modifier_is_not_another_owner(self):
        row = self.actual("2024610")
        self.assertEqual(row.control_effect, "internal_reorganization")
        self.assertTrue(is_relevant(row.item, row))
        self.assertEqual(public_cluster_section(cluster_items([row])[0]), "기업재편")
        for modifier in ("산업용가스", "정밀화학", "소프트웨어"):
            self.assertEqual(classify(f"한빛, {modifier} 자회사 흡수합병 완료").control_effect, "internal_reorganization")
        for title in ("한빛, 다빛의 자회사 새빛 흡수합병", "한빛, 다빛 자회사 새빛 흡수합병", "한빛, 경쟁사 자회사 흡수합병"):
            self.assertNotEqual(classify(title).control_effect, "internal_reorganization")

    def test_association_appointment_does_not_borrow_candidates_old_deals(self):
        row = self.actual("285954")
        self.assertEqual(row.event_type, "non_deal")
        self.assertFalse(is_relevant(row.item, row))
        for title in ("보험협회, 차기 회장 선출 절차 착수", "상공회의소 회장 인선 본격화"):
            self.assertFalse(is_relevant((row := classify(title, "후보는 과거 M&A로 그룹을 키웠다.")).item, row))
        self.assertEqual(classify("한빛, 이사회에서 새 대표이사 선임").event_type, "governance")

    def test_product_announcement_needs_a_current_ownership_fact(self):
        row = self.actual("502668")
        self.assertEqual(row.event_type, "non_deal")
        self.assertFalse(is_relevant(row.item, row))
        title = "새빛, 최대주주 변경 앞두고 신약 공개"
        for snippet in ("납입이 완료되면 새빛 최대주주가 변경될 예정이다.", "지난해 새빛 최대주주가 변경됐다."):
            self.assertEqual(classify(title, snippet).event_type, "non_deal")
        actual_change = classify(title, "새빛의 신주 대금 납입이 완료됐고 최대주주가 변경됐다.")
        self.assertNotEqual(actual_change.event_type, "non_deal")

    def test_actual_paid_new_shares_and_holder_change_do_not_prove_control(self):
        row = self.actual("298216")
        self.assertEqual(row.event_type, "governance")
        self.assertEqual(row.control_effect, "unknown")
        self.assertTrue(is_relevant(row.item, row))
        normal = classify("새빛, 한빛벤처스서 30억원 투자 유치", "스타트업 새빛은 시리즈 A 투자를 유치했다.")
        self.assertEqual(normal.event_type, "startup_funding")
        explicit = classify("새빛, 한빛서 30억원 투자 유치…경영권 이전·최대주주 바뀐다", "한빛은 새빛의 신주 100만주를 인수하고 대금 납입을 완료했다.")
        self.assertEqual(explicit.event_type, "mna")

    def test_actual_joint_acquisition_headline_keeps_investor_seven_percent_role(self):
        for fragment in ("362227", "2026111013293735763"):
            row = self.actual(fragment)
            self.assertEqual((row.event_type, row.control_effect), ("minority_equity", "non_control"))
            self.assertTrue(is_relevant(row.item, row))
        self.assertFalse(is_acquisition_investment_participation("한빛·새빛, 다빛 공동인수", "양사가 공동경영한다."))

    def test_actual_current_indonesian_buyer_has_literal_country_evidence(self):
        row = self.actual("VZV346")
        with patch("newsclipper.geography_evidence._fetch_article", side_effect=AssertionError("network forbidden")):
            enrich_unknown_geographies([row], as_of=NOW, allow_network=False)
        parties = validated_geography_parties(row.item)
        self.assertTrue(any(p["name"] == "시나르마스그룹" and p["role"] == "buyer" and p["country"] == "ID" for p in parties))
        self.assertEqual(classify_item(row.item, QUERIES).geography, "korea_related")

    def test_prior_or_incidental_foreign_buyer_is_not_current_party_country(self):
        for snippet in (
            "지난해 인수자인 인도네시아 새빛은 거래 종결을 추진했으나 철회했다.",
            "이에 따라 고객사인 인도네시아 새빛은 후속 절차를 진행한다.",
            "이에 따라 인수자인 인도네시아 새빛은 거래 종결을 진행한다는 보도를 부인했다.",
        ):
            row = classify("한빛 매각 추진", snippet)
            enrich_unknown_geographies([row], as_of=NOW, allow_network=False)
            self.assertFalse(any(p["role"] == "buyer" for p in validated_geography_parties(row.item)))

    def test_actual_no_share_merger_binds_pair_and_its_quoted_prior_day_filing(self):
        news, filing = self.actual("403296"), self.actual("20261110000178")
        self.assertEqual(news.item.metadata["transaction_party_roles"], {
            "surviving_company": ["그리드위즈"], "dissolving_company": ["아이디알서비스"],
        })
        result = run_daily_preflight([news, filing])
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(len(result.clusters[0].items), 2)
        self.assertEqual(public_cluster_section(result.clusters[0]), "기업재편")
        self.assertTrue(news.item.metadata["reconciled_internal_merger"]["anchor_url"].endswith("20261110000178"))

    def test_no_share_merger_alone_does_not_prove_existing_parent_control(self):
        row = classify("새빛, 한빛 무증자 흡수합병 결정", "합병 조건을 협의했다.")
        self.assertEqual(row.item.metadata["transaction_party_roles"]["dissolving_company"], ["한빛"])
        self.assertNotEqual(row.control_effect, "internal_reorganization")

    def test_prior_day_filing_requires_exact_issuer_date_and_report_type(self):
        for snippet in (
            "그리드위즈가 9일 전자공시시스템(DART)에 제출한 주요사항보고서(회사합병결정)",
            "그리드위즈가 10월 10일 전자공시시스템(DART)에 제출한 주요사항보고서(회사합병결정)",
            "다른회사가 10일 전자공시시스템(DART)에 제출한 주요사항보고서(회사합병결정)",
            "그리드위즈가 10일 전자공시시스템(DART)에 제출한 주요사항보고서(유상증자결정)",
            "회사는 완전자회사 합병을 결정했다.",
        ):
            news, filing = self.actual("403296"), self.actual("20261110000178")
            news.item.raw_snippet = snippet
            self.assertEqual(_reconcile_internal_merger_filings([news, filing]), [])
        news, filing = self.actual("403296"), self.actual("20261110000178")
        news.item.published_at = datetime.fromisoformat("2026-11-01T01:14:00+09:00")
        filing.item.published_at = datetime.fromisoformat("2026-10-31T23:59:59+09:00")
        news.item.raw_snippet = "그리드위즈가 31일 전자공시시스템(DART)에 제출한 주요사항보고서(회사합병결정)에 따르면"
        self.assertEqual(len(_reconcile_internal_merger_filings([news, filing])), 1)
        news.control_effect = "unknown"
        news.item.raw_snippet = news.item.raw_snippet.replace("31일", "11월 31일")
        self.assertEqual(_reconcile_internal_merger_filings([news, filing]), [])

    def test_actual_japanese_bidder_and_korean_listing_establish_connection(self):
        row = self.actual("678272")
        self.assertEqual(row.item.metadata["transaction_party_roles"], {"buyer": ["포스타전기"], "target": ["에스텍"]})
        enrich_unknown_geographies([row], as_of=NOW, allow_network=False)
        self.assertEqual(classify_item(row.item, QUERIES).geography, "korea_related")
        parties = validated_geography_parties(row.item)
        self.assertTrue(any(p["name"] == "포스타전기" and p["country"] == "JP" for p in parties))
        # A Korean exchange listing alone is not proof of KR incorporation.
        self.assertFalse(any(p["name"] == "에스텍" and p["country"] == "KR" for p in parties))
        other = classify("한빛, 나스닥 상장사 새빛 공개매수 추진")
        self.assertNotEqual(other.geography, "korea_related")

    def test_actual_tender_news_and_offer_forms_deliver_one_safe_card(self):
        news = self.actual("678272")
        enrich_unknown_geographies([news], as_of=NOW, allow_network=False)
        news = classify_item(news.item, QUERIES)
        rows = [news, self.actual("20261111000001"), self.actual("20261111000002")]
        result = run_daily_preflight(rows)
        self.assertEqual(len(result.clusters), 1)
        cluster = result.clusters[0]
        self.assertEqual(len(cluster.items), 3)
        self.assertEqual(public_cluster_section(cluster), "한국 연계 M&A")
        gate = run_pre_send_quality_gate(result.clusters, selected_event_ids=[history_event_id(cluster)], as_of=NOW)
        self.assertEqual(gate.public_event_ids, [history_event_id(cluster)])
        self.assertEqual(gate.review_entries, [])
        self.assertFalse(any("buyer" in r.item.metadata["transaction_party_roles"] for r in rows[1:]))

    def test_tender_filing_bridge_requires_one_current_counterparty_and_offer_form(self):
        base_news, base_filing = self.actual("678272"), self.actual("20261111000001")
        for mode in ("old-news", "different-buyer", "different-target", "different-form", "competing-bidder"):
            news, filing = deepcopy(base_news), deepcopy(base_filing)
            if mode == "old-news":
                news.item.published_at = datetime.fromisoformat("2026-11-09T23:04:00+09:00")
            elif mode == "different-buyer":
                filing.item.metadata["transaction_party_roles"]["buyer"] = ["다른전기"]
            elif mode == "different-target":
                filing.item.metadata["transaction_party_roles"]["target"] = ["다른회사"]
            elif mode == "different-form":
                filing.item.title = "에스텍 - 타법인주식및출자증권취득결정"
            clusters = [cluster_items([news])[0], cluster_items([filing])[0]]
            if mode == "competing-bidder":
                other = classify("日 다른전기, 코스닥 상장사 에스텍 공개매수 추진", suffix="competing-bidder")
                clusters.append(cluster_items([other])[0])
            attached, changes = _attach_current_tender_filings(clusters)
            with self.subTest(mode=mode):
                self.assertEqual(changes, [])
                self.assertEqual(len(attached), len(clusters))


if __name__ == "__main__":
    unittest.main()
