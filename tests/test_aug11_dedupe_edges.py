from __future__ import annotations

import unittest
from datetime import datetime, timezone

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem


AS_OF = datetime(2026, 8, 11, 8, tzinfo=timezone.utc)


class August11DedupeEdgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _classified(
        self,
        title: str,
        *,
        suffix: str,
        origin: str = "naver_news",
        metadata: dict | None = None,
        snippet: str | None = None,
    ):
        item = NewsItem(
            title=title,
            url=f"https://example.com/{suffix}",
            source="OpenDART" if origin == "dart" else "example.com",
            published_at=AS_OF,
            raw_snippet=title if snippet is None else snippet,
            origin=origin,
            metadata=dict(metadata or {}),
        )
        return classify_item(item, self.queries)

    def test_chongqing_factory_alias_requires_sk_hynix_owner(self) -> None:
        items = [
            self._classified(
                "SK하이닉스, 충칭 공장 매각 추진",
                suffix="sk-chongqing-explicit",
            ),
            self._classified(
                'SK하닉 "中공장 매각 등 다각도 검토"…AI 패키징 전략 강화',
                suffix="sk-china-factory",
            ),
            self._classified(
                "삼성전자, 충칭 공장 매각 추진",
                suffix="samsung-chongqing",
            ),
        ]

        clusters = cluster_items(items)
        sk_cluster = next(
            cluster
            for cluster in clusters
            if any("SK하이닉스" in member.item.title for member in cluster.items)
        )
        samsung_cluster = next(
            cluster
            for cluster in clusters
            if any("삼성전자" in member.item.title for member in cluster.items)
        )

        self.assertEqual(len(clusters), 2)
        self.assertEqual(len(sk_cluster.items), 2)
        self.assertEqual(
            history_event_id(sk_cluster),
            "event:ownership-transfer:충칭공장",
        )
        self.assertNotEqual(
            history_event_id(samsung_cluster),
            "event:ownership-transfer:충칭공장",
        )

    def test_generic_lamp_business_is_owner_qualified(self) -> None:
        seller = self._classified(
            "현대모비스, 램프사업 매각 본계약 또 연기…노사갈등 변수",
            suffix="mobis-lamp-seller",
            snippet="현대모비스는 프랑스 OPmobility와 램프사업 매각을 협상 중이다.",
        )
        buyer = self._classified(
            "OPmobility, 현대모비스 램프사업 인수 본계약 체결",
            suffix="mobis-lamp-buyer",
            snippet="프랑스 OPmobility가 현대모비스의 램프사업을 인수한다.",
        )
        unrelated = self._classified(
            "LG전자, 램프사업 매각 추진",
            suffix="lg-lamp-sale",
        )

        clusters = cluster_items([seller, buyer, unrelated])
        mobis_cluster = next(
            cluster
            for cluster in clusters
            if any(member is seller for member in cluster.items)
        )
        lg_cluster = next(
            cluster
            for cluster in clusters
            if any(member is unrelated for member in cluster.items)
        )

        self.assertEqual(len(clusters), 2)
        self.assertEqual(len(mobis_cluster.items), 2)
        self.assertEqual(
            history_event_id(mobis_cluster),
            "event:ownership-transfer:현대모비스램프사업",
        )
        self.assertNotEqual(
            history_event_id(lg_cluster),
            history_event_id(mobis_cluster),
        )

    def test_kai_stake_exception_requires_hanwha_to_kai_direction(self) -> None:
        intended = [
            self._classified(
                "한화, KAI 지분 15.9%로 확대",
                suffix="hanwha-kai-leading",
            ),
            self._classified(
                "KAI 지분 15.89% 확보한 한화…우주·항공 시너지",
                suffix="hanwha-kai-target-first",
            ),
        ]
        reverse = self._classified(
            "KAI, 한화에어로 지분 15% 인수",
            suffix="kai-hanwha-reverse",
        )

        clusters = cluster_items([*intended, reverse])
        intended_cluster = next(
            cluster for cluster in clusters if len(cluster.items) == 2
        )
        reverse_cluster = next(
            cluster
            for cluster in clusters
            if any(member is reverse for member in cluster.items)
        )

        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            history_event_id(intended_cluster),
            "event:deal:kai|한화그룹|strategic-stake",
        )
        self.assertNotEqual(
            history_event_id(reverse_cluster),
            "event:deal:kai|한화그룹|strategic-stake",
        )

    def test_graphy_issuer_only_dart_bridge_uses_real_sanitized_detail(self) -> None:
        report_name = "주요사항보고서(타법인주식및출자증권양수결정)"
        detail = extract_dart_transaction_detail(
            """
            <TABLE>
              <TR><TD>발행회사</TD><TD>회사명</TD><TD>양도주식수</TD></TR>
            </TABLE>
            """,
            corp_name="그래피",
            report_name=report_name,
        )
        self.assertEqual(detail["transaction_parties"], ["그래피"])

        metadata = {
            **detail,
            "companies": detail["transaction_parties"],
            "corp_code": "01565054",
            "receipt_no": "20260810000702",
            "dart_report_family": "주요사항보고서타법인주식및출자증권양수결정",
            "dart_event_family_keys": [
                "dart:receipt:01565054:20260810000702",
                "dart:family:01565054:주요사항보고서타법인주식및출자증권양수결정",
            ],
        }
        items = [
            self._classified(
                "그래피, 레이 최대주주 오른다…492억원에 지분 26%·경영권 인수",
                suffix="graphy-ray-buyer-first",
            ),
            self._classified(
                "[속보] 레이, 최대주주 그래피로 변경 예정…491억원 규모 주식양수도",
                suffix="graphy-ray-target-first",
            ),
            self._classified(
                f"그래피 - {report_name}",
                suffix="graphy-ray-dart",
                origin="dart",
                metadata=metadata,
                snippet=report_name,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].items), 3)
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:deal:그래피|레이|acquisition",
        )

    def test_graphy_issuer_only_bridge_fails_closed_without_each_anchor(self) -> None:
        report_name = "주요사항보고서(타법인주식및출자증권양수결정)"
        base_metadata = {
            "transaction_type": "acquisition",
            "transaction_parties": ["그래피"],
            "companies": ["그래피"],
            "corp_code": "01565054",
            "receipt_no": "20260810000702",
            "dart_report_family": "주요사항보고서타법인주식및출자증권양수결정",
            "dart_event_family_keys": [
                "dart:receipt:01565054:20260810000702",
            ],
        }
        cases = (
            (
                "wrong-receipt",
                {
                    "receipt_no": "20260810000999",
                    "dart_event_family_keys": [
                        "dart:receipt:01565054:20260810000999",
                    ],
                },
                "그래피",
            ),
            ("wrong-corp", {"corp_code": "00000001"}, "그래피"),
            (
                "wrong-report",
                {"dart_report_family": "주요사항보고서영업양수결정"},
                "그래피",
            ),
            ("wrong-issuer", {}, "다른회사"),
        )

        for suffix, changes, issuer in cases:
            with self.subTest(case=suffix):
                metadata = {**base_metadata, **changes}
                news = self._classified(
                    "그래피, 레이 최대주주 오른다…경영권 인수",
                    suffix=f"news-{suffix}",
                )
                filing = self._classified(
                    f"{issuer} - {report_name}",
                    suffix=f"dart-{suffix}",
                    origin="dart",
                    metadata=metadata,
                    snippet=report_name,
                )

                clusters = cluster_items([news, filing])

                self.assertEqual(len(clusters), 2)

    def test_kai_mixed_regulatory_cluster_keeps_directional_deal_id(self) -> None:
        forward = self._classified(
            "한화, KAI 지분 15.9%로 확대",
            suffix="hanwha-kai-forward-regulatory",
        )
        regulatory = self._classified(
            "공정위, 한화의 KAI 지분 취득 기업결합 심사 착수",
            suffix="hanwha-kai-regulatory",
        )
        reverse = self._classified(
            "KAI, 한화에어로 지분 15% 인수",
            suffix="kai-hanwha-reverse-regulatory",
        )

        clusters = cluster_items([forward, regulatory, reverse])
        forward_cluster = next(
            cluster
            for cluster in clusters
            if any(member is forward for member in cluster.items)
        )
        reverse_cluster = next(
            cluster
            for cluster in clusters
            if any(member is reverse for member in cluster.items)
        )

        self.assertEqual(len(clusters), 2)
        self.assertEqual(len(forward_cluster.items), 2)
        self.assertEqual(
            history_event_id(forward_cluster),
            "event:deal:kai|한화그룹|strategic-stake",
        )
        self.assertNotEqual(
            history_event_id(reverse_cluster),
            "event:deal:kai|한화그룹|strategic-stake",
        )

    def test_sk_hynix_china_packaging_factory_uses_chongqing_alias_only(self) -> None:
        explicit = self._classified(
            "SK하이닉스, 충칭 공장 매각 추진",
            suffix="sk-hynix-chongqing-explicit-packaging",
        )
        packaging = self._classified(
            "SK하이닉스, 중국 패키징 공장 매각 검토",
            suffix="sk-hynix-china-packaging",
        )
        other_owner = self._classified(
            "삼성전자, 중국 패키징 공장 매각 검토",
            suffix="samsung-china-packaging",
        )

        clusters = cluster_items([explicit, packaging, other_owner])
        sk_cluster = next(
            cluster
            for cluster in clusters
            if any(member is explicit for member in cluster.items)
        )
        other_cluster = next(
            cluster
            for cluster in clusters
            if any(member is other_owner for member in cluster.items)
        )

        self.assertEqual(len(clusters), 2)
        self.assertEqual(len(sk_cluster.items), 2)
        self.assertEqual(
            history_event_id(sk_cluster),
            "event:ownership-transfer:충칭공장",
        )
        self.assertNotEqual(
            history_event_id(other_cluster),
            "event:ownership-transfer:충칭공장",
        )

    def test_generic_business_unit_is_owner_qualified(self) -> None:
        samsung_seller = self._classified(
            "삼성전자, 반도체 사업부 매각 추진",
            suffix="samsung-semiconductor-unit-seller",
        )
        samsung_buyer = self._classified(
            "LX세미콘, 삼성전자 반도체 사업부 인수 검토",
            suffix="samsung-semiconductor-unit-buyer",
        )
        skc_seller = self._classified(
            "SKC, 반도체 사업부 매각 추진",
            suffix="skc-semiconductor-unit-seller",
        )

        clusters = cluster_items([samsung_seller, samsung_buyer, skc_seller])
        samsung_cluster = next(
            cluster
            for cluster in clusters
            if any(member is samsung_seller for member in cluster.items)
        )
        skc_cluster = next(
            cluster
            for cluster in clusters
            if any(member is skc_seller for member in cluster.items)
        )

        self.assertEqual(len(clusters), 2)
        self.assertEqual(len(samsung_cluster.items), 2)
        self.assertEqual(
            history_event_id(samsung_cluster),
            "event:ownership-transfer:삼성전자반도체사업부",
        )
        self.assertEqual(
            history_event_id(skc_cluster),
            "event:ownership-transfer:skc반도체사업부",
        )

    def test_kai_stake_does_not_bridge_to_named_third_party_acquirer(self) -> None:
        hanwha = self._classified(
            "한화, KAI 지분 15.9%로 확대",
            suffix="hanwha-kai-third-party-guard",
        )
        lig = self._classified(
            "공정위, LIG넥스원의 KAI 지분 취득 기업결합 심사 착수",
            suffix="lig-kai-regulatory",
            snippet=(
                "LIG넥스원의 한국항공우주산업 지분 취득 심사다. "
                "한화도 KAI 지분을 보유하고 있다."
            ),
        )

        clusters = cluster_items([hanwha, lig])
        hanwha_cluster = next(
            cluster for cluster in clusters if any(member is hanwha for member in cluster.items)
        )
        lig_cluster = next(
            cluster for cluster in clusters if any(member is lig for member in cluster.items)
        )

        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            history_event_id(hanwha_cluster),
            "event:deal:kai|한화그룹|strategic-stake",
        )
        self.assertNotEqual(
            history_event_id(lig_cluster),
            "event:deal:kai|한화그룹|strategic-stake",
        )

    def test_factory_location_qualifier_separates_same_owner_assets(self) -> None:
        us_seller = self._classified(
            "삼성전자, 미국 반도체 공장 매각 추진",
            suffix="samsung-us-factory-seller",
        )
        us_buyer = self._classified(
            "LX세미콘, 삼성전자 미국 반도체 공장 인수 검토",
            suffix="samsung-us-factory-buyer",
        )
        china_seller = self._classified(
            "삼성전자, 중국 반도체 공장 매각 추진",
            suffix="samsung-china-factory-seller",
        )

        clusters = cluster_items([us_seller, us_buyer, china_seller])
        us_cluster = next(
            cluster for cluster in clusters if any(member is us_seller for member in cluster.items)
        )
        china_cluster = next(
            cluster
            for cluster in clusters
            if any(member is china_seller for member in cluster.items)
        )

        self.assertEqual(len(clusters), 2)
        self.assertEqual(len(us_cluster.items), 2)
        self.assertEqual(
            history_event_id(us_cluster),
            "event:ownership-transfer:삼성전자미국반도체공장",
        )
        self.assertEqual(
            history_event_id(china_cluster),
            "event:ownership-transfer:삼성전자중국반도체공장",
        )

    def test_english_country_qualifier_is_preserved_in_factory_id(self) -> None:
        us_factory = self._classified(
            "SKC, US 반도체 공장 매각 추진",
            suffix="skc-us-factory",
        )
        china_factory = self._classified(
            "SKC, China 반도체 공장 매각 추진",
            suffix="skc-china-factory",
        )

        clusters = cluster_items([us_factory, china_factory])
        ids = {history_event_id(cluster) for cluster in clusters}

        self.assertEqual(len(clusters), 2)
        self.assertEqual(
            ids,
            {
                "event:ownership-transfer:skcus반도체공장",
                "event:ownership-transfer:skcchina반도체공장",
            },
        )


if __name__ == "__main__":
    unittest.main()
