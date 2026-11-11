from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import unittest
import tempfile
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties, current_cross_market_tender_connection
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem, Briefing
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight, _reconcile_internal_merger_filings, _attach_current_tender_filings
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.event_history import history_event_id, material_event_facts, evaluate_event_history, record_sent_events
from newsclipper.renderers import public_cluster_section, filter_telegram_delivery_clusters, _telegram_cluster_lines, _telegram_delivered_facts, _updated_cluster_exposes_material_delta
from newsclipper.company_extractor import paid_new_share_owner_evidence, clean_company_candidate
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

    def test_paid_issuer_roles_make_a_public_typed_event_without_global_name_exception(self):
        row = self.actual("298216")
        cluster = cluster_items([row])[0]
        event_id = history_event_id(cluster)
        self.assertEqual(event_id, "event:deal:노을|지구홀딩스|strategic-stake")
        self.assertEqual(row.item.metadata["transaction_party_roles"], {"investor": ["지구홀딩스"], "target": ["노을"]})
        self.assertEqual(clean_company_candidate("노을"), "")
        self.assertEqual(filter_telegram_delivery_clusters([cluster]), [cluster])
        gate = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id], as_of=NOW)
        self.assertEqual(gate.public_event_ids, [event_id])
        self.assertEqual(gate.review_entries, [])
        self.assertIn("신주 대금 납입 완료 2026-11-09", "\n".join(_telegram_cluster_lines(cluster, 1, True)))
        self.assertEqual(_telegram_delivered_facts(cluster), {"price:27.5억원", "deal-field:capital-payment-date:2026-11-09"})

    def test_paid_issuer_source_binding_rejects_future_history_and_other_company(self):
        title = "노을, 지구홀딩스서 27억5000만원 투자 유치…최대주주 바뀐다"
        for snippet in (
            "지구홀딩스는 노을의 신주를 인수하고, 9일 대금 납입을 완료할 예정이다.",
            "지난해 지구홀딩스는 노을의 신주를 인수했고, 9일 대금 납입을 마쳤다.",
            "지구홀딩스는 새빛의 신주를 인수했고, 9일 대금 납입을 마쳤다.",
            "다른투자사는 노을의 신주를 인수했고, 9일 대금 납입을 마쳤다.",
            "지구홀딩스는 노을의 신주를 인수했다. 대금 납입을 아직 완료하지 못했다.",
            "납입이 완료되면 노을의 최대주주가 바뀐다.",
        ):
            with self.subTest(snippet=snippet):
                self.assertEqual(paid_new_share_owner_evidence(title, snippet), {})

    def test_paid_owner_repeat_is_suppressed_but_real_new_payment_is_visible(self):
        row = self.actual("298216")
        cluster = cluster_items([row])[0]
        event_id = history_event_id(cluster)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            display, statuses, facts = evaluate_event_history([row], ledger, as_of=NOW)
            briefing = Briefing(generated_at=NOW, items=[row], top_items=[], display_event_ids=display,
                                event_statuses=statuses, event_facts=facts,
                                delivered_event_facts={event_id: sorted(_telegram_delivered_facts(cluster))})
            record_sent_events(briefing, ledger, recorded_at=NOW)
            repeated = deepcopy(row)
            repeated.item.url = "https://another.example/repeated-paid-owner"
            repeated.item.published_at += timedelta(days=1)
            shown, statuses, _ = evaluate_event_history([repeated], ledger, as_of=NOW + timedelta(days=1))
            self.assertEqual(shown, [])
            self.assertEqual(statuses[event_id], "unchanged")
            later = deepcopy(repeated)
            later.item.title = later.item.title.replace("27억5000만원", "30억원")
            later.item.raw_snippet = "지구홀딩스는 노을의 신주 120만 주를 주당 2500원에 인수했고, 11일 대금 납입을 마쳤다."
            later = classify_item(later.item, QUERIES)
            deltas = {}
            shown, statuses, facts = evaluate_event_history([later], ledger, as_of=NOW + timedelta(days=1), fact_deltas=deltas)
            self.assertEqual(shown, [event_id])
            self.assertEqual(statuses[event_id], "updated")
            self.assertIn("deal-field:capital-payment-date:2026-11-11", deltas[event_id])
            next_briefing = Briefing(generated_at=NOW + timedelta(days=1), items=[later], top_items=[],
                                    display_event_ids=shown, event_statuses=statuses, event_facts=facts,
                                    event_fact_deltas=deltas)
            self.assertTrue(_updated_cluster_exposes_material_delta(next_briefing, cluster_items([later])[0]))
            same_price_payment = deepcopy(later)
            same_price_payment.item.title = row.item.title
            same_price_payment.item.raw_snippet = later.item.raw_snippet.replace("120만", "110만")
            same_price_payment = classify_item(same_price_payment.item, QUERIES)
            deltas = {}
            shown, statuses, facts = evaluate_event_history([same_price_payment], ledger, as_of=NOW + timedelta(days=1), fact_deltas=deltas)
            self.assertEqual(shown, [event_id])
            next_briefing.event_fact_deltas = deltas
            self.assertTrue(_updated_cluster_exposes_material_delta(next_briefing, cluster_items([same_price_payment])[0]))

    def test_paid_owner_payment_day_resolves_rollover_without_accepting_invalid_date(self):
        for day, expected in (("31일", "2026-10-31"), ("11월 31일", "")):
            row = classify("노을, 지구홀딩스서 30억원 투자 유치…최대주주 바뀐다",
                           f"지구홀딩스는 노을의 신주를 인수했고, {day} 대금 납입을 마쳤다.")
            row.item.published_at = datetime.fromisoformat("2026-11-01T08:00:00+09:00")
            dates = {fact for fact in material_event_facts([row]) if fact.startswith("deal-field:capital-payment-date:")}
            self.assertEqual(dates, {"deal-field:capital-payment-date:" + expected} if expected else set())

    def test_paid_date_schema_addition_alone_does_not_resend_old_observation(self):
        row = self.actual("298216")
        event_id = history_event_id(cluster_items([row])[0])
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            prior = Briefing(generated_at=NOW, items=[row], top_items=[], display_event_ids=[event_id],
                             event_statuses={event_id: "new"}, event_facts={event_id: ["price:27.5억원"]},
                             delivered_event_facts={event_id: ["price:27.5억원"]})
            record_sent_events(prior, ledger, recorded_at=NOW)
            shown, statuses, _ = evaluate_event_history([row], ledger, as_of=NOW + timedelta(days=1))
            self.assertEqual(shown, [])
            self.assertEqual(statuses[event_id], "unchanged")

    def test_actual_nov11_delivered_article_survives_paid_owner_identity_correction(self):
        snapshot = json.loads((ROOT / "tests/fixtures/nov11_noeul_sent_history.json").read_text(encoding="utf-8"))
        old_id = "event:article:959233aaea279d7933e31c76"
        self.assertEqual(snapshot["receipt_delivered_facts"][old_id], ["price:27.5억원"])
        row = self.actual("298216")
        event_id = history_event_id(cluster_items([row])[0])
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            ledger.write_text(json.dumps(snapshot["ledger"], ensure_ascii=False), encoding="utf-8")
            before = ledger.read_bytes()
            deltas = {}
            shown, statuses, _ = evaluate_event_history([row], ledger, as_of=NOW + timedelta(days=1), fact_deltas=deltas)
            self.assertEqual((shown, statuses[event_id], deltas[event_id]), ([], "unchanged", []))
            self.assertEqual(ledger.read_bytes(), before)

    def test_cross_market_current_tender_connection_is_not_company_nationality(self):
        fixture = json.loads((ROOT / "tests/fixtures/nov11_ddi_all_observations.json").read_text(encoding="utf-8"))["items"]
        raw = [NewsItem(**{**row, "published_at": datetime.fromisoformat(row["published_at"])})
               for row in fixture if row["published_at"].startswith("2026-11-10")]
        raw, _ = _coalesce_recent_canonical_items(raw)
        result = run_daily_preflight([classify_item(row, QUERIES) for row in raw])
        self.assertEqual(len(result.clusters), 1)
        self.assertEqual(public_cluster_section(result.clusters[0]), "한국 연계 M&A")
        proof = current_cross_market_tender_connection(raw)
        self.assertEqual((proof["buyer"], proof["target"]), ("더블유게임즈", "더블다운인터액티브"))
        self.assertFalse(any(p["country"] == "US" for row in raw for p in validated_geography_parties(row)))
        for mode in ("no-filing", "wrong-buyer", "wrong-target", "old-filing", "no-listing"):
            candidate = deepcopy(raw)
            filing = next(row for row in candidate if row.origin == "dart")
            if mode == "no-filing":
                candidate.remove(filing)
            elif mode == "wrong-buyer":
                filing.metadata["transaction_party_roles"]["buyer"] = ["다른게임즈"]
            elif mode == "wrong-target":
                filing.metadata["transaction_party_roles"]["target"] = ["다른인터액티브"]
            elif mode == "old-filing":
                filing.published_at -= timedelta(days=3)
            elif mode == "no-listing":
                for row in candidate:
                    row.title = row.title.replace("나스닥", "해외")
                    row.raw_snippet = row.raw_snippet.replace("나스닥", "해외")
            with self.subTest(mode=mode):
                self.assertEqual(current_cross_market_tender_connection(candidate), {})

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
