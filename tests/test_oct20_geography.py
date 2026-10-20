from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.geography_evidence import enrich_unknown_geographies, validated_geography_parties
from newsclipper.issues import IssueCluster
from newsclipper.models import ClassifiedItem, NewsItem
from newsclipper.renderers import public_cluster_geography, public_cluster_section
from newsclipper.taxonomy import infer_editorial_taxonomy, verified_transaction_geography


AS_OF = datetime(2026, 10, 20, 8, 10, tzinfo=timezone.utc)


def article(name, url, *, snippet="", geography="unknown", role="transaction", target=None):
    return ClassifiedItem(
        item=NewsItem(
            title=f"매수회사, {name} 인수 추진", url=url, source="fixture",
            raw_snippet=snippet,
            metadata={"transaction_party_roles": {"target": [target or name]}},
        ),
        stage="진행 중 딜/매각설", sector="기타", confidence="medium", score=50,
        summary="", event_type="mna", geography=geography, story_role=role,
    )


class October20GeographyTests(unittest.TestCase):
    def test_foreign_reaction_does_not_reclassify_domestic_transaction(self):
        deal = article("중앙일보", "https://news.example/deal", geography="domestic")
        observer = article("중앙일보", "https://news.example/reaction", geography="foreign", role="reaction")
        observer.item.title = '"오리온, 중앙일보 인수 중단하라" 행동주의펀드 FCP·美 터톤 동시 공세'
        cluster = IssueCluster(key="deal:중앙일보", representative=deal, items=[deal, observer])
        self.assertEqual(public_cluster_geography(cluster), "domestic")
        self.assertEqual(public_cluster_section(cluster), "국내 M&A")

    def test_actual_transaction_country_conflicts_are_preserved(self):
        domestic = article("거래회사", "https://news.example/kr", geography="domestic")
        foreign = article("거래회사", "https://news.example/us", geography="foreign")
        cluster = IssueCluster(key="deal:거래회사", representative=domestic, items=[domestic, foreign])
        self.assertEqual(public_cluster_geography(cluster), "unknown")
        korean_observer = article("거래회사", "https://news.example/reaction", geography="domestic", role="reaction")
        cluster = IssueCluster(key="deal:거래회사", representative=foreign, items=[foreign, korean_observer])
        self.assertEqual(public_cluster_geography(cluster), "foreign")

    def test_nationality_phrase_is_reused_for_exact_target_before_fetch(self):
        first = article("문학동네", "https://news.example/first")
        second = article("문학동네", "https://news.example/second",
                         snippet="문학동네는 한국 최대 단행본 출판사로, 지난해 매출 1위를 기록했다.")
        with patch("newsclipper.geography_evidence._fetch_article") as fetch:
            stats = enrich_unknown_geographies([first, second], as_of=AS_OF, allow_network=True)
        fetch.assert_not_called()
        self.assertEqual(stats["enriched"], 2)
        self.assertEqual(verified_transaction_geography(first.item), "korea_related")
        evidence = validated_geography_parties(first.item)
        self.assertEqual(evidence[0]["source_url"], second.item.url)
        self.assertEqual(evidence[0]["name"], "문학동네")
        self.assertEqual(evidence[0]["verification_method"], "shared_article_snippet")
        # An unknown buyer must not be silently turned into a domestic buyer.
        self.assertNotEqual(verified_transaction_geography(first.item), "domestic")

    def test_market_leadership_and_parent_do_not_supply_company_country(self):
        market = article("새회사", "https://news.example/market",
                         snippet="새회사는 한국 시장 점유율 1위 기업이다.")
        parent = article("모회사", "https://news.example/parent",
                         snippet="모회사는 한국 기업이다.")
        subsidiary = article("모회사 베트남법인", "https://news.example/sub")
        other = article("다른회사", "https://news.example/other")
        enrich_unknown_geographies([market, parent, subsidiary, other], as_of=AS_OF)
        for row in (market, subsidiary, other):
            self.assertEqual(validated_geography_parties(row.item), [])
        self.assertEqual(verified_transaction_geography(parent.item), "korea_related")

    def test_page_budget_reaches_other_entities_before_duplicate_publishers(self):
        repeated = [article("반복회사", f"https://news.example/repeat{i}") for i in range(10)]
        distinct = article("다른회사", "https://news.example/distinct")
        seen = []

        def fetch(url, **kwargs):
            seen.append(url)
            return "<article>국가 설명이 없는 기사다.</article>", url

        with patch("newsclipper.geography_evidence._fetch_article", side_effect=fetch):
            stats = enrich_unknown_geographies(repeated + [distinct], as_of=AS_OF, allow_network=True)
        self.assertEqual(seen[:2], [repeated[0].item.url, distinct.item.url])
        self.assertEqual(stats["requests"], 8)
        self.assertEqual(stats["budget_skipped"], 3)

    def test_successful_body_read_is_shared_and_reused_by_later_article_url(self):
        first = article("새회사", "https://news.example/first")
        same = article("새회사", "https://news.example/second")
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "geography.json"
            with patch("newsclipper.geography_evidence._fetch_article",
                       return_value=("<article>미국에 본사를 둔 새회사는 매각을 추진한다.</article>", first.item.url)) as fetch:
                stats = enrich_unknown_geographies([first, same], as_of=AS_OF, allow_network=True, cache_path=cache)
            fetch.assert_called_once()
            self.assertEqual(stats["enriched"], 2)
            later = article("새회사", "https://news.example/later")
            enrich_unknown_geographies([later], as_of=AS_OF, cache_path=cache)
            self.assertEqual(validated_geography_parties(later.item)[0]["country"], "US")
            expired = article("새회사", "https://news.example/expired")
            enrich_unknown_geographies([expired], as_of=datetime(2026, 11, 21, tzinfo=timezone.utc), cache_path=cache)
            self.assertEqual(validated_geography_parties(expired.item), [])
            self.assertEqual(json.loads(cache.read_text(encoding="utf-8"))["schema_version"], 1)

    def test_shared_conflict_and_current_role_validation(self):
        one = article("새회사", "https://news.example/one", snippet="새회사는 한국 기업이다.")
        two = article("새회사", "https://news.example/two", snippet="미국에 본사를 둔 새회사는 매각을 추진한다.")
        target = article("새회사", "https://news.example/third")
        enrich_unknown_geographies([one, two, target], as_of=AS_OF)
        self.assertEqual(verified_transaction_geography(target.item), "unknown")
        changed = copy.deepcopy(target.item)
        changed.metadata["transaction_party_roles"] = {"seller": ["새회사"]}
        self.assertEqual(validated_geography_parties(changed), [])

    def test_personnel_change_is_governance_and_actual_acquisition_stays_mna(self):
        titles = [
            "문학동네 김소영 공동대표 돌연 사임... 지분 매각 추진 때문?",
            '문학동네 김소영 대표 사임…"대주주 매각 항의 차원일 것"',
            "정우성 사임·이정재 지분 매각…아티스트스튜디오, 2년 만에 사명 변경",
        ]
        for title in titles:
            item = NewsItem(title=title, url="https://news.example/personnel", source="fixture",
                            raw_snippet="최대주주가 보유 지분 전량 매각을 추진 중이다.")
            axes = infer_editorial_taxonomy(item, "진행 중 딜/매각설")
            self.assertEqual((axes.event_type, axes.story_role), ("governance", "reaction"), title)
        item = NewsItem(title="매수회사, 문학동네 경영권 인수 계약…김소영 대표 사임",
                        url="https://news.example/deal", source="fixture")
        self.assertEqual(infer_editorial_taxonomy(item, "확정 딜/공시").event_type, "mna")

    def test_current_affiliate_business_transfer_requires_explicit_relationship(self):
        title = "현대로템, K2 전차 주포까지 생산…현대위아 방산사업 인수"
        item = NewsItem(title=title, url="https://news.example/transfer", source="fixture",
                        raw_snippet="현대차그룹 계열사 간 영업양수도 방식으로, 양사는 이날 각각 이사회 승인을 거쳐 계약을 체결했다. 인수 대상은 현대위아 특수사업부문의 영업자산과 부채 등 사업 전체다.")
        self.assertEqual(infer_editorial_taxonomy(item, "확정 딜/공시").control_effect, "internal_reorganization")
        explicit = article("현대위아 방산사업", item.url, geography="domestic")
        explicit.item = copy.deepcopy(item)
        explicit.control_effect = "internal_reorganization"
        abbreviated = article("현대위아 방산사업", "https://news.example/brief", geography="domestic")
        abbreviated.item.title = "현대로템, 현대위아 방산사업 3584억원에 인수"
        abbreviated.control_effect = "business_transfer"
        cluster = IssueCluster(key="deal:현대로템|현대위아", representative=abbreviated, items=[abbreviated, explicit])
        self.assertEqual(public_cluster_section(cluster), "기업재편")
        for snippet in ("현대차그룹은 방산 수직계열화를 추진한다.",
                        "지난해 계열사 간 영업양수도 방식으로 계약을 체결했다. 이번에는 외부 매각이다."):
            item.raw_snippet = snippet
            self.assertNotEqual(infer_editorial_taxonomy(item, "확정 딜/공시").control_effect, "internal_reorganization")

    def test_share_issuance_connective_is_not_a_separate_subsidiary_owner(self):
        item = NewsItem(
            title="알테오젠, 신주 발행해 자회사 흡수합병…기술수출 넘어 직접 상업화",
            url="https://www.biotimes.co.kr/news/articleView.html?idxno=35351",
            source="biotimes.co.kr",
            raw_snippet="알테오젠은 종속회사인 알테오젠바이오로직스를 소규모합병 형태로 흡수합병한다고 공시했다.",
        )
        self.assertEqual(infer_editorial_taxonomy(item, "확정 딜/공시").control_effect, "internal_reorganization")
        for title in ("매수회사, 매도회사 자회사 흡수합병", "매수회사, 경쟁사 자회사 흡수합병"):
            item.title, item.raw_snippet = title, ""
            self.assertNotEqual(infer_editorial_taxonomy(item, "확정 딜/공시").control_effect, "internal_reorganization")

    def test_halted_target_operations_are_not_a_failed_acquisition(self):
        queries = load_queries()
        item = NewsItem(
            title="핀다, 대원저축은행 인수 '9부 능선' 넘었다",
            url="https://www.fntoday.co.kr/news/articleView.html?idxno=395581",
            source="fntoday.co.kr",
            raw_snippet="한편, 인수 대상인 대원저축은행은 2015년 대아저축은행이 매각을 추진한 이후 사실상 영업이 중단된 소형 저축은행이다.",
        )
        result = classify_item(item, queries)
        self.assertNotEqual(result.stage, "딜 무산/후속")
        self.assertNotEqual(result.deal_status, "failed")
        item = copy.deepcopy(item)
        item.title = "핀다, 대원저축은행 인수 협상 결렬"
        result = classify_item(item, queries)
        self.assertEqual(result.deal_status, "failed")

    def test_internal_unit_transfer_cannot_borrow_another_deals_group_relationship(self):
        title = "세림전자, 미래소재 반도체사업부 인수"
        main = "세림전자는 미래소재와 반도체사업부 인수 계약을 맺었다."
        unrelated = (
            "계열사 간 영업양수도 방식으로, 양사는 이날 각각 이사회 승인을 거쳐 계약을 체결했다.",
            main + " 이와 별개로, 누리그룹 계열사 간 영업양수도 방식으로, 양사는 이날 각각 이사회 승인을 거쳐 계약을 체결했다.",
            main + " 한편 누리그룹 계열사 간 영업양수도 방식으로, 양사는 이날 각각 이사회 승인을 거쳐 계약을 체결했다.",
            main + " 다온물류와 가람운송은 계열사 간 영업양수도 방식으로 이날 계약을 체결했다. 양사는 사업을 재편한다.",
            main + " 다온물류와 가람운송은 계열사 간 영업양수도 방식으로, 양사는 이날 각각 이사회 승인을 거쳐 계약을 체결했다.",
        )
        for snippet in unrelated:
            item = NewsItem(title, "https://news.example/other-deal", "fixture", raw_snippet=snippet)
            self.assertEqual(infer_editorial_taxonomy(item, "확정 딜/공시").control_effect, "business_transfer", snippet)
        for snippet in (
            "이번 세림전자와 미래소재 거래는 계열사 간 영업양수도 방식으로, 양사는 이날 이사회 승인을 거쳐 계약을 체결했다.",
            main + " 이번 거래는 계열사 간 영업양수도 방식으로, 양사는 이날 각각 이사회 승인을 거쳐 계약을 체결했다.",
        ):
            item = NewsItem(title, "https://news.example/same-deal", "fixture", raw_snippet=snippet)
            self.assertEqual(infer_editorial_taxonomy(item, "확정 딜/공시").control_effect, "internal_reorganization", snippet)

    def test_actual_rotem_relationship_keeps_seller_only_report_in_reorganization(self):
        from newsclipper.preflight import run_daily_preflight

        rows = json.loads((Path(__file__).parent / "fixtures/oct20_business_unit_observations.json").read_text(encoding="utf-8"))
        selected = [
            row for row in rows
            if "idxno=1728319" in row["url"] or "202610191644369710ea14faf6f5" in row["url"]
        ]
        self.assertEqual(len(selected), 2)
        classified = []
        for row in selected:
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            classified.append(classify_item(NewsItem(**row), load_queries()))
        explicit = next(item for item in classified if "g-enews.com" in item.item.url)
        self.assertEqual(explicit.control_effect, "internal_reorganization")
        clusters = run_daily_preflight(classified).clusters
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 2)
        self.assertEqual(public_cluster_section(clusters[0]), "기업재편")


if __name__ == "__main__":
    unittest.main()
