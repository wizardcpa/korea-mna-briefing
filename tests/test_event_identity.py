from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.issues import cluster_event_id, cluster_items
from newsclipper.models import ClassifiedItem, NewsItem


class EventIdentityTest(unittest.TestCase):
    def setUp(self) -> None:
        published_at = datetime(2026, 7, 20, 7, tzinfo=timezone.utc)
        self.news = [
            NewsItem(
                title='맥쿼리운용, 가비아 주식 공개매수 추진…"인수 후 자진상폐"',
                url="https://example.com/gabia-tender",
                source="yna.co.kr",
                raw_snippet="맥쿼리운용이 가비아 주식 공개매수와 최대주주 변경을 추진한다.",
                origin="naver_news",
                published_at=published_at,
            ),
            NewsItem(
                title='얼라인, 가비아 공개매수에 주주서한 예고…"폐쇄기업화 거래"',
                url="https://example.com/gabia-reaction",
                source="bloter.net",
                raw_snippet="얼라인파트너스가 맥쿼리의 가비아 공개매수 절차와 주주가치에 우려를 제기했다.",
                origin="naver_news",
                published_at=published_at,
            ),
            NewsItem(
                title="얼라인에 시달리던 가비아…백기사 맥쿼리가 공개매수",
                url="https://example.com/gabia-ellipsis",
                source="mk.co.kr",
                raw_snippet="가비아 경영권 거래를 위해 맥쿼리가 공개매수에 나섰다.",
                origin="naver_news",
                published_at=published_at,
            ),
            NewsItem(
                title="가비아, 맥쿼리와 손잡고 자진 상장폐지 추진…공개매수 착수",
                url="https://example.com/gabia-target-led",
                source="epnc.co.kr",
                raw_snippet="가비아가 맥쿼리와 공개매수 및 자진 상장폐지를 추진한다.",
                origin="naver_news",
                published_at=published_at,
            ),
            NewsItem(
                title="맥쿼리, 가비아 품는다…공개매수 등에 최대 6276억 투입",
                url="https://example.com/gabia-acquisition-phrase",
                source="sedaily.com",
                raw_snippet="맥쿼리가 가비아 인수를 위한 공개매수를 추진한다.",
                origin="naver_news",
                published_at=published_at,
            ),
            NewsItem(
                title="[가비아 M&A] 지배구조 개선 요구 속 내놓은 답은 '본체 상폐'",
                url="https://example.com/gabia-governance",
                source="bloter.net",
                raw_snippet="가비아 공개매수와 상장폐지 거래의 지배구조 쟁점을 분석했다.",
                origin="naver_news",
                published_at=published_at,
            ),
            NewsItem(
                title="가비아, 맥쿼리 공개매수 소식에 상한가…상장폐지 수순?",
                url="https://example.com/gabia-market-reaction",
                source="example.com",
                raw_snippet="가비아 주가가 맥쿼리의 공개매수 소식에 올랐다.",
                origin="naver_news",
                published_at=published_at,
            ),
            NewsItem(
                title="가비아, 최대주주 변경 수반 주식양수도 계약 체결",
                url="https://example.com/gabia-contract",
                source="edaily.co.kr",
                raw_snippet="가비아가 최대주주 변경을 수반하는 주식양수도 계약을 체결했다.",
                origin="naver_news",
                published_at=published_at,
            ),
            NewsItem(
                title="가비아 - 공개매수신고서",
                url="https://dart.fss.or.kr/gabia-tender",
                source="OpenDART",
                raw_snippet="공개매수신고서",
                origin="dart",
                published_at=published_at,
            ),
            NewsItem(
                title="가비아 - 최대주주변경을수반하는주식양수도계약체결",
                url="https://dart.fss.or.kr/gabia-contract",
                source="OpenDART",
                raw_snippet="최대주주변경을수반하는주식양수도계약체결",
                origin="dart",
                published_at=published_at,
            ),
            NewsItem(
                title="스모트로닉, 최대주주 변경 수반 주식양수도 계약 체결",
                url="https://example.com/smotronic-contract",
                source="edaily.co.kr",
                raw_snippet="스모트로닉의 최대주주 변경 수반 주식양수도 계약이다.",
                origin="naver_news",
                published_at=published_at,
            ),
            NewsItem(
                title="스모트로닉 - 최대주주변경을수반하는주식양수도계약체결",
                url="https://dart.fss.or.kr/smotronic-contract",
                source="OpenDART",
                raw_snippet="최대주주변경을수반하는주식양수도계약체결",
                origin="dart",
                published_at=published_at,
            ),
        ]
        self.gabia_count = len(self.news) - 2
        queries = load_queries()
        self.classified = [classify_item(item, queries) for item in self.news]

    def test_take_private_updates_cluster_by_transaction_subject(self) -> None:
        clusters = cluster_items(self.classified)
        url_sets = [{item.item.url for item in cluster.items} for cluster in clusters]
        gabia_urls = {item.url for item in self.news[: self.gabia_count]}
        smotronic_urls = {item.url for item in self.news[self.gabia_count :]}

        self.assertIn(gabia_urls, url_sets)
        self.assertIn(smotronic_urls, url_sets)
        self.assertFalse(any(gabia_urls.intersection(urls) and smotronic_urls.intersection(urls) for urls in url_sets))

    def test_cluster_membership_and_representative_are_input_order_invariant(self) -> None:
        orders = [
            self.classified,
            list(reversed(self.classified)),
            self.classified[2:] + self.classified[:2],
            self.classified[::2] + self.classified[1::2],
        ]

        def signature(items: list[ClassifiedItem]) -> list[tuple[str, str, tuple[str, ...]]]:
            return sorted(
                (
                    cluster.key,
                    cluster.representative.item.url,
                    tuple(sorted(item.item.url for item in cluster.items)),
                )
                for cluster in cluster_items(items)
            )

        expected = signature(orders[0])
        for order in orders[1:]:
            self.assertEqual(signature(order), expected)

    def test_event_id_is_stable_across_transaction_stages(self) -> None:
        gabia_ids = {cluster_event_id([item]) for item in self.classified[: self.gabia_count]}
        smotronic_ids = {cluster_event_id([item]) for item in self.classified[self.gabia_count :]}

        self.assertEqual(gabia_ids, {"event:ownership-transfer:가비아"})
        self.assertEqual(smotronic_ids, {"event:ownership-transfer:스모트로닉"})
        self.assertTrue(gabia_ids.isdisjoint(smotronic_ids))

        gabia_cluster = next(
            cluster
            for cluster in cluster_items(self.classified)
            if "https://example.com/gabia-tender" in {item.item.url for item in cluster.items}
        )
        self.assertEqual(cluster_event_id(gabia_cluster), "event:ownership-transfer:가비아")

    def test_same_rules_apply_to_an_unlisted_company_name(self) -> None:
        queries = load_queries()
        generic_news = [
            NewsItem(
                title="새움PE, 한빛테크 주식 공개매수 추진",
                url="https://example.com/hanbit-tender",
                source="example.com",
                raw_snippet="한빛테크 공개매수 후 자진상장폐지를 추진한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="한빛테크 - 최대주주변경을수반하는주식양수도계약체결",
                url="https://dart.fss.or.kr/hanbit-contract",
                source="OpenDART",
                raw_snippet="최대주주변경을수반하는주식양수도계약체결",
                origin="dart",
            ),
        ]
        classified = [classify_item(item, queries) for item in generic_news]

        clusters = cluster_items(classified)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(cluster_event_id(clusters[0]), "event:ownership-transfer:한빛테크")

    def test_purchase_price_is_not_mistaken_for_the_target(self) -> None:
        queries = load_queries()
        news = [
            NewsItem(
                title="맥쿼리, 가비아 6276억원에 인수 추진…공개매수 후 상장폐지",
                url="https://example.com/gabia-valued-acquisition",
                source="example.com",
                raw_snippet="맥쿼리가 가비아를 인수하고 공개매수를 추진한다.",
                origin="naver_news",
            ),
            NewsItem(
                title="가비아 주식 공개매수 추진",
                url="https://example.com/gabia-tender-2",
                source="example.com",
                raw_snippet="가비아 공개매수 후 자진상장폐지를 추진한다.",
                origin="naver_news",
            ),
        ]
        classified = [classify_item(item, queries) for item in news]

        clusters = cluster_items(classified)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(cluster_event_id(clusters[0]), "event:ownership-transfer:가비아")


if __name__ == "__main__":
    unittest.main()
