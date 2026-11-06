from datetime import datetime, timedelta
import json
from pathlib import Path
import unittest
import tempfile
from unittest.mock import patch

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.models import NewsItem, ClassifiedItem, Briefing
from newsclipper.issues import cluster_items
from newsclipper.renderers import filter_telegram_delivery_clusters, select_telegram_delivery_event_ids, render_telegram, display_cluster_section
from newsclipper.event_history import evaluate_event_history, history_event_id, material_event_facts
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.taxonomy import infer_geography
from newsclipper.preflight import _reconcile_internal_merger_filings
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.preflight import run_daily_preflight


NOW = datetime.fromisoformat("2026-11-06T08:10:00+09:00")
QUERIES = json.loads((Path(__file__).resolve().parents[1] / "config/queries.json").read_text(encoding="utf-8"))


def classified(title, snippet=""):
    return classify_item(NewsItem(title, "https://news.example.com/current", "fixture", NOW, snippet, "naver_news"), QUERIES)


class NovemberClassificationTest(unittest.TestCase):
    def test_past_sale_and_personnel_background_are_not_current_deals(self):
        for title in (
            "‘노현정 남편’ 정대선, 150억 회사 매각 후 상조업 진출",
            "[롯데손해보험 인사 전망] 신한 인수계약 후 첫 연말… 통제책임자 3명 임기 만료",
        ):
            with self.subTest(title=title):
                row = classified(title)
                self.assertEqual(row.event_type, "non_deal")
                self.assertFalse(is_relevant(row.item, row))
        row = classified("정대선, 회사 매각 후 새 회사 인수 계약 체결")
        self.assertNotEqual(row.event_type, "non_deal")

    def test_current_deal_on_either_side_of_history_is_preserved(self):
        for title in (
            "한빛, 새빛 인수 계약 체결…회사 매각 후 신사업 진출",
            "한빛, 새빛 인수 완료…이전 회사 매각 후 경영 복귀",
            "한빛, 회사 매각 후 새빛 품었다…신사업 진출",
        ):
            with self.subTest(title=title):
                row = classified(title, "한빛은 새빛 지분 100% 인수계약을 체결했다.")
                self.assertEqual(row.event_type, "mna")
                self.assertTrue(is_relevant(row.item, row))

    def test_city_investment_goals_and_expo_are_not_company_rounds(self):
        for title in (
            "하남시, 기업 투자유치 본격화…2030년 투자유치 10조원 도전",
            "화성특례시, AI 엑스포 ‘MARS 2026’ 3일차 돌입…투자유치·공공혁신 성과 주목",
        ):
            with self.subTest(title=title):
                row = classified(title, "기업 지원과 투자자 교류 프로그램을 진행했다.")
                self.assertEqual(row.event_type, "non_deal")
                self.assertFalse(is_relevant(row.item, row))
        row = classified("성남시, 에이아이랩 시리즈 A 30억원 투자 유치 소식", "에이아이랩이 30억원 시리즈 A 투자를 유치했다.")
        self.assertNotEqual(row.event_type, "non_deal")

    def test_municipal_actual_named_funding_is_preserved_but_goals_are_not(self):
        title = "하남시, 에이아이랩 100억원 투자유치…설명회 결실"
        row = classified(title, "에이아이랩은 투자사로부터 100억원의 신규 자금을 유치했다고 밝혔다.")
        self.assertEqual(row.event_type, "startup_funding")
        self.assertTrue(is_relevant(row.item, row))
        for snippet in (
            "에이아이랩은 투자사로부터 100억원의 신규 자금을 유치할 계획이다.",
            "다른기업은 투자사로부터 100억원의 신규 자금을 유치했다고 밝혔다.",
            "에이아이랩은 지난해 투자사로부터 100억원의 신규 자금을 유치했다고 밝혔다.",
        ):
            with self.subTest(snippet=snippet):
                row = classified(title, snippet)
                self.assertEqual(row.event_type, "non_deal")
                self.assertFalse(is_relevant(row.item, row))

    def test_ipo_withdrawal_does_not_cancel_current_buyout(self):
        row = classified("SK㈜, SK에코플랜트 지분 100% 품는다… IPO 전격 철회", "SK㈜는 공개매수 종료 후 현금교부형 포괄적 주식교환 절차 등을 거쳐 지분 100%를 최종 확보할 방침이다.")
        self.assertNotEqual(row.deal_status, "failed")
        self.assertNotEqual(row.deal_status, "completed")
        self.assertNotEqual(row.stage, "딜 무산/후속")
        failure = classified("SK, SK에코플랜트 지분 인수 철회… IPO 추진")
        self.assertEqual(failure.deal_status, "failed")

    def test_owner_liquidity_sale_is_governance(self):
        row = classified("최태원, SK주식 9440억원 매각 완료…재산분할금 마련", "이번 매각 이후에도 최대주주 지위를 유지한다.")
        self.assertEqual(row.event_type, "governance")
        self.assertTrue(is_relevant(row.item, row))
        control_sale = classified("상속세 마련 위해 대원회사 경영권 매각 계약 체결")
        self.assertEqual(control_sale.event_type, "mna")

    def test_actual_owner_sale_survives_history_quality_and_rendering(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/nov06_owner_sale_observations.json").read_text(encoding="utf-8"))
        raw = [NewsItem(value["title"], value["url"], value["source"], datetime.fromisoformat(value["published_at"]), value["raw_snippet"], value["origin"], dict(value.get("metadata", {}))) for value in fixture["items"]]
        items, _ = _coalesce_recent_canonical_items(raw)
        self.assertEqual(len(items), 32)
        rows = [classify_item(item, QUERIES) for item in items]
        result = run_daily_preflight([row for row in rows if is_relevant(row.item, row)])
        self.assertFalse(result.diagnostics["taxonomy_conflict_clusters_withheld"])
        self.assertEqual(len(result.clusters), 1)
        cluster = result.clusters[0]
        event_id = "event:deal:sk|최태원|strategic-stake"
        self.assertEqual(history_event_id(cluster), event_id)
        self.assertEqual(len(cluster.items), 32)
        self.assertEqual(cluster.representative.event_type, "governance")
        self.assertIn("매각 완료", cluster.representative.item.title)
        facts = material_event_facts(cluster)
        self.assertTrue({"price:9440억원", "status:completed"}.issubset(facts))
        self.assertTrue({"price:5440억원", "price:4000억원"}.isdisjoint(facts))
        deltas = {}
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            ledger.write_text(json.dumps(fixture["prior_ledger"], ensure_ascii=False), encoding="utf-8")
            ids, statuses, history_facts = evaluate_event_history(rows, ledger, as_of=NOW, clusters=result.clusters, fact_deltas=deltas)
        self.assertEqual(ids, [event_id])
        self.assertEqual(statuses[event_id], "updated")
        self.assertIn("status:completed", deltas[event_id])
        delivery = filter_telegram_delivery_clusters(result.clusters)
        gate = run_pre_send_quality_gate(delivery, selected_event_ids=ids, event_facts=history_facts, as_of=NOW)
        self.assertEqual(gate.public_event_ids, [event_id])
        self.assertEqual(gate.review_entries, [])
        selected = select_telegram_delivery_event_ids(delivery, display_event_ids=gate.public_event_ids, event_statuses=statuses, event_fact_deltas=deltas)
        self.assertEqual(selected, [event_id])
        text = render_telegram(Briefing(NOW, rows, [], delivery_clusters=delivery, display_event_ids=selected, event_statuses=statuses, event_facts=history_facts, event_fact_deltas=deltas))
        self.assertIn("지배구조", text)
        self.assertIn("매각 완료", text)
        self.assertEqual(text.count("원문 열기"), 1)

    def test_personal_role_corroboration_requires_same_holder_issuer_and_day(self):
        from newsclipper.preflight import _reconcile_personal_share_disposals
        anchor = classified("김민수 회장, 새빛 지분 100억원 매각 완료")
        candidate = classified("김민수 100억 규모 새빛 주식 매각 완료")
        self.assertEqual(len(_reconcile_personal_share_disposals([anchor, candidate])), 1)
        self.assertEqual(candidate.event_type, "governance")
        for title in ("이민수 100억 규모 새빛 주식 매각 완료", "김민수 100억 규모 한빛 주식 매각 완료"):
            self.assertEqual(_reconcile_personal_share_disposals([anchor, classified(title)]), [])
        candidate = classified("김민수 100억 규모 새빛 주식 매각 완료")
        candidate.item.published_at -= timedelta(days=1)
        self.assertEqual(_reconcile_personal_share_disposals([anchor, candidate]), [])

    def test_full_pipeline_context_keeps_personal_disposal_apart_from_issuer_buyout(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/nov06_full_preflight_context.json").read_text(encoding="utf-8"))
        rows = []
        for record in fixture["items"]:
            fields = dict(record)
            source = dict(fields.pop("item"))
            source["published_at"] = datetime.fromisoformat(source["published_at"]) if source.get("published_at") else None
            rows.append(ClassifiedItem(item=NewsItem(**source), **fields))
        self.assertEqual(len(rows), 188)
        result = run_daily_preflight(rows)
        owner_id = "event:deal:sk|최태원|strategic-stake"
        owners = [cluster for cluster in result.clusters if history_event_id(cluster) == owner_id]
        self.assertEqual(len(owners), 1)
        owner = owners[0]
        owner_fixture = json.loads((Path(__file__).parent / "fixtures/nov06_owner_sale_observations.json").read_text(encoding="utf-8"))
        anonymous_url = "https://www.kyeonggi.com/article/20261105580552"
        expected_urls = {row["url"] for row in owner_fixture["items"]} | {anonymous_url}
        self.assertEqual(len(expected_urls), 33)
        self.assertEqual({row.item.url for row in owner.items}, expected_urls)
        self.assertEqual(len(owner.items), 33)
        self.assertEqual({row.event_type for row in owner.items}, {"governance"})
        anonymous = next(row for row in owner.items if row.item.url == anonymous_url)
        self.assertNotIn("최태원", anonymous.item.title)
        self.assertIn("최 회장의 SK", anonymous.item.raw_snippet)
        evidence = anonymous.item.metadata["personal_share_disposal_evidence"]
        self.assertEqual((evidence["holder"], evidence["issuer"]), ("최태원", "SK"))
        self.assertTrue(evidence["corroborated_by"])
        # Count every known source, including an anonymous headline. Merely
        # asserting one named-holder cluster would miss a second URL-fallback
        # card carrying the same disposition under an issuer-only headline.
        source_clusters = [cluster for cluster in result.clusters if any(row.item.url in expected_urls for row in cluster.items)]
        self.assertEqual([history_event_id(cluster) for cluster in source_clusters], [owner_id])
        self.assertIn("매각 완료", owner.representative.item.title)
        self.assertFalse(any("최태원" in row["title"] for row in result.diagnostics["taxonomy_conflict_clusters_withheld"]))
        buyouts = [cluster for cluster in result.clusters if any("에코플랜트" in row.item.title and "공개매수" in row.item.title for row in cluster.items)]
        self.assertTrue(buyouts)
        self.assertTrue(all(owner_id != history_event_id(cluster) for cluster in buyouts))
        prior = owner_fixture["prior_ledger"]
        deltas = {}
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            ledger.write_text(json.dumps(prior, ensure_ascii=False), encoding="utf-8")
            ids, statuses, facts = evaluate_event_history(rows, ledger, as_of=NOW, clusters=result.clusters, fact_deltas=deltas)
        self.assertEqual(statuses[owner_id], "updated")
        self.assertIn("status:completed", facts[owner_id])
        self.assertIn("price:9440억원", facts[owner_id])
        self.assertTrue({"price:5440억원", "price:4000억원"}.isdisjoint(facts[owner_id]))
        delivery = filter_telegram_delivery_clusters(result.clusters, retain_unresolved_for_review=True)
        gate = run_pre_send_quality_gate(delivery, selected_event_ids=ids, event_facts=facts, as_of=NOW)
        self.assertIn(owner_id, gate.public_event_ids)
        selected = select_telegram_delivery_event_ids(delivery, display_event_ids=gate.public_event_ids, event_statuses=statuses, event_fact_deltas=deltas)
        self.assertIn(owner_id, selected)
        selected_source_clusters = [cluster for cluster in delivery if history_event_id(cluster) in selected and any(row.item.url in expected_urls for row in cluster.items)]
        self.assertEqual([history_event_id(cluster) for cluster in selected_source_clusters], [owner_id])
        self.assertEqual({row.item.url for cluster in selected_source_clusters for row in cluster.items}, expected_urls)

    def test_actual_sigetronics_buyer_country_requires_exact_current_role(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/nov06_sigetronics_observations.json").read_text(encoding="utf-8"))
        raw = [NewsItem(value["title"], value["url"], value["source"], datetime.fromisoformat(value["published_at"]), value["raw_snippet"], value["origin"], dict(value.get("metadata", {}))) for value in fixture["items"]]
        items, _ = _coalesce_recent_canonical_items(raw)
        rows = [classify_item(item, QUERIES) for item in items]
        enrich_unknown_geographies(rows, as_of=NOW)
        sale = next(row for row in rows if "172069" in row.item.url)
        sale = classify_item(sale.item, QUERIES)
        self.assertEqual(sale.geography, "domestic")
        parties = validated_geography_parties(sale.item)
        self.assertEqual({(p["role"], p["country"]) for p in parties}, {("buyer", "KR"), ("target", "KR")})
        self.assertTrue(any("20261105000297" in p["source_url"] for p in parties if p["role"] == "buyer"))
        for snippet in (
            "케이앤인터내셔널은 지난해 시지트로닉스가 발행하는 신주를 인수했다.",
            "케이앤인터내셔널은 다른회사가 발행하는 신주를 인수한다.",
            "시지트로닉스 고객사 케이앤인터내셔널은 인수를 검토한다.",
        ):
            row = classified("시지트로닉스, 화장품사에 매각", snippet)
            enrich_unknown_geographies([row], as_of=NOW)
            self.assertNotEqual(classify_item(row.item, QUERIES).geography, "domestic")
            self.assertFalse(any(p["role"] == "buyer" for p in validated_geography_parties(row.item)))

    def test_largest_holder_result_does_not_claim_control(self):
        for title in (
            "김동선, 한화M&S 최대주주 등극…지분율 24.8%",
            "한진칼 최대주주 호반그룹으로 변경…지분율 20.68%",
        ):
            row = classified(title)
            self.assertEqual(row.event_type, "governance")
            self.assertEqual(row.control_effect, "non_control")
        control = classified("새투자자, 대상기업 최대주주 등극…경영권 확보")
        self.assertEqual(control.event_type, "mna")
        self.assertEqual(control.control_effect, "control_transfer")

    def test_self_tender_seller_is_not_a_takeover_bidder(self):
        row = classified("삼성생명, 에스원 지분 공개매수 참여…금산법 리스크 해소", "삼성생명이 계열사 에스원의 자기주식 공개매수에 참여해 보유 지분 일부를 매각한다.")
        self.assertEqual(row.event_type, "governance")
        self.assertEqual(row.control_effect, "non_control")
        self.assertTrue(is_relevant(row.item, row))
        external = classified("새투자자, 대상기업 지분 공개매수 참여…경영권 인수 추진", "대상기업은 과거 자기주식 공개매수에 참여해 보유 지분 일부를 매각했다.")
        self.assertEqual(external.event_type, "mna")
        unrelated = classified("한빛, 새빛 지분 공개매수 참여", "한빛은 지난해 다온의 자기주식 공개매수에 참여해 보유 지분 일부를 매각했다.")
        self.assertNotEqual(unrelated.event_type, "governance")

    def test_actual_canonical_observations_and_recovered_titles(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/nov06_classification_observations.json").read_text(encoding="utf-8"))
        for recovered in (False, True):
            with self.subTest(recovered_titles=recovered):
                raw = [NewsItem(value["title"], value["url"], value["source"], datetime.fromisoformat(value["published_at"]), value["raw_snippet"], value["origin"], dict(value.get("metadata", {}))) for value in fixture["items"]]
                items, _ = _coalesce_recent_canonical_items(raw)
                self.assertEqual(len(items), 5)
                if recovered:
                    for item in items:
                        item.title = fixture["recovered_titles"].get(item.url, item.title)
                classified_items = [classify_item(item, QUERIES) for item in items]
                relevant = [row for row in classified_items if is_relevant(row.item, row)]
                enrich_unknown_geographies(relevant, as_of=NOW, evidence_items=classified_items)
                classified_items = [classify_item(item, QUERIES) for item in items]
                by_marker = {marker: next(row for row in classified_items if marker in row.item.url) for marker in ("A0003282197", "433215", "148323", "304351", "677807")}
                self.assertEqual(by_marker["A0003282197"].event_type, "non_deal")
                self.assertFalse(is_relevant(by_marker["A0003282197"].item, by_marker["A0003282197"]))
                self.assertFalse(is_relevant(by_marker["433215"].item, by_marker["433215"]))
                self.assertEqual(by_marker["304351"].event_type, "market_insight")
                self.assertEqual(by_marker["677807"].event_type, "market_insight")
                self.assertEqual(by_marker["677807"].deal_status, "unknown")
                self.assertTrue(is_relevant(by_marker["304351"].item, by_marker["304351"]))
                self.assertTrue(is_relevant(by_marker["677807"].item, by_marker["677807"]))
                relevant = [row for row in classified_items if is_relevant(row.item, row)]
                delivery = filter_telegram_delivery_clusters(run_daily_preflight(relevant).clusters)
                delivered = {row.item.url for cluster in delivery for row in cluster.items}
                for marker in ("A0003282197", "433215", "148323"):
                    self.assertFalse(any(marker in url for url in delivered))
                for marker in ("304351", "677807"):
                    self.assertTrue(any(marker in url for url in delivered))

    def test_mna_surveys_and_industry_essay_are_market_insight(self):
        for title in (
            '韓 기업 CEO 절반이상 "1년내 M&A나 사업 매각 추진"',
            "韓 CEO, 인수보다 매각에 눈독…카브아웃 검토 8배 급증 [fn마켓워치]",
            "M&A를 하면 한국 바이오헬스 산업은 강해지는가",
        ):
            with self.subTest(title=title):
                row = classified(title, "한국 기업 최고경영자 대상 설문조사 결과다.")
                self.assertEqual(row.event_type, "market_insight")
                self.assertTrue(is_relevant(row.item, row))

    def test_network_budget_starts_after_preparing_provenance(self):
        row = classified("새매수자, 새대상 인수 추진")
        row.geography = "unknown"
        row.item.metadata["transaction_party_roles"] = {"buyer": ["새매수자"], "target": ["새대상"]}
        page = '<article>미국에 본사를 둔 새대상은 보안 기업이다.</article>'
        with patch("newsclipper.geography_evidence.time.monotonic", side_effect=[0, 35, 35, 36, 36, 37, 37, 37]), patch("newsclipper.geography_evidence._fetch_article", return_value=(page, row.item.url)) as fetch:
            stats = enrich_unknown_geographies([row], as_of=NOW, allow_network=True)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(stats["preparation_seconds"], 35)
        self.assertEqual(stats["enriched"], 1)
        self.assertEqual(validated_geography_parties(row.item)[0]["country"], "US")

    def test_exact_foreign_parties_do_not_bypass_overseas_policy(self):
        for title, snippet in (
            ("팔로알토 네트웍스, 클러치 시큐리티 인수 추진…AI 에이전트 인증 관리", "팔로알토 네트웍스가 이스라엘 보안 스타트업 클러치 시큐리티를 약 5억달러에 인수하는 협상을 벌이고 있다고 보도했다."),
            ("넷앱, PEAK:AIO 인수 완료…AI 스토리지 기술 확보", "넷앱이 PEAK:AIO 인수를 완료했다."),
        ):
            row = classified(title, snippet)
            enrich_unknown_geographies([row], as_of=NOW)
            self.assertTrue(validated_geography_parties(row.item))
            self.assertNotIn(infer_geography(row.item), {"domestic", "inbound", "outbound", "korea_related"})
            self.assertEqual(filter_telegram_delivery_clusters(cluster_items([row])), [])

    def test_customer_impact_does_not_make_foreign_deal_domestic(self):
        row = classified("베바스토, 배터리 부문 매각 추진…현대차·기아 공급망 변수", "독일 베바스토가 배터리 사업을 매각할 계획이다.")
        self.assertNotEqual(row.geography, "domestic")
        enrich_unknown_geographies([row], as_of=NOW)
        self.assertEqual(filter_telegram_delivery_clusters(cluster_items([row])), [])
        actual_buyer = classified("외국회사, 배터리 부문 매각 추진…현대차가 인수 검토", "현대차가 외국회사 배터리 부문 인수를 검토하고 있다.")
        from newsclipper.geography_evidence import transaction_geography_headline
        self.assertEqual(transaction_geography_headline(actual_buyer.item.title), actual_buyer.item.title)

    def test_same_day_filing_required_for_internal_merger(self):
        def news(title="SK가스, SK어드밴스드와 무증자 합병 완료"):
            return classified(title)
        xml = (Path(__file__).parent / "fixtures/nov06_dart/skgas_merger.xml").read_text(encoding="utf-8")
        metadata = extract_dart_transaction_detail(xml, corp_name="SK가스", report_name="합병등종료보고서(합병)")
        filing = classify_item(NewsItem(
            "SK가스 - 합병등종료보고서(합병)",
            "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261105000217",
            "dart", NOW, "", "dart", metadata), QUERIES)
        row = news()
        self.assertEqual(len(_reconcile_internal_merger_filings([row, filing])), 1)
        self.assertEqual(row.control_effect, "internal_reorganization")
        self.assertEqual(row.item.metadata["reconciled_internal_merger"]["anchor_url"], filing.item.url)
        for row in (news("SK가스, 다른회사와 무증자 합병 완료"), news("SK가스, SK어드밴스드와 합병 철회")):
            self.assertEqual(_reconcile_internal_merger_filings([row, filing]), [])
        filing.item.published_at -= timedelta(days=1)
        self.assertEqual(_reconcile_internal_merger_filings([news(), filing]), [])
        filing.item.published_at = NOW
        filing.item.metadata["internal_reorganization"] = False
        self.assertEqual(_reconcile_internal_merger_filings([news(), filing]), [])


if __name__ == "__main__":
    unittest.main()
