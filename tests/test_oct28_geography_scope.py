from __future__ import annotations

import copy
import unittest
from datetime import datetime
from unittest.mock import patch

from newsclipper.geography_evidence import (
    _bindings, all_headline_subjects_verified_foreign,
    enrich_unknown_geographies, validated_geography_parties, validated_geography_subjects,
)
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.renderers import (
    _item_to_dict, _select_telegram_clusters, filter_telegram_delivery_clusters, public_cluster_geography,
)
from newsclipper.taxonomy import infer_geography, verified_transaction_geography

NOW = datetime.fromisoformat("2026-10-28T08:10:00+09:00")
PUBLISHED = datetime.fromisoformat("2026-10-27T17:00:00+09:00")


def article(title, *, snippet="", names=(), roles=None, url="https://a.example.com/deal", origin="naver_news"):
    md = {"companies": list(names)}
    if roles is not None:
        md["transaction_party_roles"] = roles
    item = NewsItem(title, url, "fixture", PUBLISHED, snippet, origin, md)
    return ClassifiedItem(item, "진행 중 딜/매각설", "기타", "보통", 50, title,
                          event_type="mna", deal_status="process", geography="unknown", story_role="transaction")


def cluster(*items):
    return IssueCluster("company:" + items[0].item.title, items[0], list(items))


class October28GeographyScopeTests(unittest.TestCase):
    def test_sale_notices_without_buyer_bind_target_and_explicit_seller(self):
        cases = [
            ("새빛소재, 공개경쟁입찰 방식 매각 추진", ["새빛소재"], {("target", "새빛소재")}),
            ("하늘PE, 정밀부품 생산 '새빛소재' 매각 추진", ["하늘PE", "새빛소재"], {("seller", "하늘PE"), ("target", "새빛소재")}),
            ("하늘홀딩스, 흑자 새빛소재까지 매각 검토", ["하늘홀딩스", "새빛소재까지", "새빛소재"], {("seller", "하늘홀딩스"), ("target", "새빛소재")}),
            ("새빛소재 인수하겠다는데…일방적 발표에 당국 경고", ["새빛소재"], {("target", "새빛소재")}),
            ("하늘산업, 새빛소재 인수 검토", ["하늘산업", "새빛소재"], {("buyer", "하늘산업"), ("target", "새빛소재")}),
        ]
        for title, names, expected in cases:
            with self.subTest(title=title):
                row = article(title, names=names)
                before = copy.deepcopy(row.item.metadata)
                self.assertEqual(set(_bindings(row.item)), expected)
                self.assertEqual(row.item.metadata, before)

    def test_generic_binding_unlocks_body_lookup_without_inventing_buyer(self):
        row = article("새빛소재, 공개경쟁입찰 방식 매각 추진", names=["새빛소재"])
        markup = "<article>새빛소재는 서울에 본사를 두고 있다.</article>"
        with patch("newsclipper.geography_evidence._fetch_article", return_value=(markup, row.item.url)) as fetch:
            stats = enrich_unknown_geographies([row], as_of=NOW, allow_network=True)
        fetch.assert_called_once()
        self.assertEqual(stats["unbound_items"], 0)
        self.assertEqual([(p["role"], p["name"], p["country"]) for p in validated_geography_parties(row.item)],
                         [("target", "새빛소재", "KR")])
        self.assertEqual(verified_transaction_geography(row.item), "korea_related")
        self.assertNotIn("transaction_party_roles", row.item.metadata)
        self.assertNotIn("buyer_country", row.item.metadata)

    def test_assets_subsidiaries_history_and_education_do_not_become_parent_targets(self):
        for title in (
            "새빛소재, 미국 자회사 매각 추진", "새빛소재, 본사 사옥 매각 검토",
            "새빛소재, 사업부 매각 추진", "새빛소재 매각 전략 공유 세미나",
            "과거 새빛소재 매각 사례 재조명", "새빛소재 인수했던 경험 소개",
            "새빛소재, 사업 철수…다른회사 매각설은 별개",
        ):
            with self.subTest(title=title):
                row = article(title, names=["새빛소재", "다른회사"])
                self.assertEqual(_bindings(row.item), [])

    def test_target_only_same_day_observation_can_share_literal_country(self):
        target = article("새빛소재, 공개경쟁입찰 방식 매각 추진", names=["새빛소재"])
        source = article("새빛소재 매각 본격화", names=["새빛소재"],
                         snippet="서울에 본사를 둔 새빛소재는 매각에 나섰다.", url="https://b.example.org/news")
        stats = enrich_unknown_geographies([target], evidence_items=[source], as_of=NOW)
        self.assertEqual(stats["shared_evidence_items"], 1)
        self.assertEqual(verified_transaction_geography(target.item), "korea_related")
        rows = validated_geography_parties(target.item)
        self.assertEqual(rows[0]["source_url"], source.item.url)
        self.assertEqual(rows[0]["source_party_roles"], {"target": ["새빛소재"]})

    def test_other_scope_or_previous_day_does_not_supply_target_only_country(self):
        for variant in ("another_target", "another_buyer", "previous_day", "subsidiary", "historical"):
            with self.subTest(variant=variant):
                target = article("새빛소재 매각 추진", names=["새빛소재"])
                source = article("새빛소재 매각 본격화", names=["새빛소재"],
                                 snippet="서울에 본사를 둔 새빛소재는 매각에 나섰다.", url="https://b.example.org/news")
                if variant == "another_target":
                    source.item.title = "다른소재 매각 본격화"
                    source.item.metadata["companies"] = ["다른소재"]
                elif variant == "another_buyer":
                    source.item.title = "하늘산업, 새빛소재 인수"
                    source.item.metadata["transaction_party_roles"] = {"buyer": ["하늘산업"], "target": ["새빛소재"]}
                elif variant == "previous_day":
                    source.item.published_at = PUBLISHED.replace(day=26)
                elif variant == "subsidiary":
                    source.item.title = "새빛소재 미국 자회사 매각 추진"
                else:
                    source.item.title = "과거 새빛소재 매각 사례 재조명"
                enrich_unknown_geographies([target], evidence_items=[source], as_of=NOW)
                self.assertEqual(validated_geography_parties(target.item), [])

    def test_foreign_target_without_buyer_keeps_unknown_but_must_pass_overseas_policy(self):
        row = article("새빛소재 매각 추진", snippet="새빛소재는 미국에 본사를 두고 있다.",
                      names=["새빛소재"], roles={"target": ["새빛소재"]})
        enrich_unknown_geographies([row], as_of=NOW)
        grouped = cluster(row)
        self.assertEqual(verified_transaction_geography(row.item), "unknown")
        self.assertEqual(public_cluster_geography(grouped), "unknown")
        self.assertEqual(filter_telegram_delivery_clusters([grouped]), [])

    def test_unproved_local_candidate_and_proved_korean_target_remain_eligible(self):
        for snippet in ("", "새빛소재는 서울에 본사를 두고 있다."):
            with self.subTest(snippet=snippet):
                row = article("새빛소재 매각 추진", snippet=snippet, names=["새빛소재"])
                enrich_unknown_geographies([row], as_of=NOW)
                grouped = cluster(row)
                self.assertEqual(filter_telegram_delivery_clusters([grouped]), [grouped])
                self.assertNotEqual(infer_geography(row.item), "domestic")

    def test_registered_foreign_subjects_do_not_claim_roles_or_use_old_deal_amount(self):
        row = article("인스타카트, AI 쇼핑카트 사업 접는다…도어대시 매각설 속 사업 재편",
                      names=["인스타카트", "도어대시"], snippet="2021년 케이퍼를 20억달러에 인수했다.")
        enrich_unknown_geographies([row], as_of=NOW)
        self.assertEqual(_bindings(row.item), [])
        self.assertEqual(validated_geography_parties(row.item), [])
        self.assertEqual(len(validated_geography_subjects(row.item)), 2)
        self.assertTrue(all_headline_subjects_verified_foreign(row.item))
        self.assertEqual(filter_telegram_delivery_clusters([cluster(row)]), [])
        audit = _item_to_dict(row)["geography_evidence"]
        self.assertEqual(audit["parties"], [])
        self.assertEqual(len(audit["subjects"]), 2)
        # The new evidence registry must not rewrite an earlier replay.
        old = article(row.item.title, names=["인스타카트", "도어대시"])
        enrich_unknown_geographies([old], as_of=NOW.replace(day=27))
        self.assertFalse(all_headline_subjects_verified_foreign(old.item))

    def test_partial_foreign_major_deal_requires_coverage_and_shares_three_card_cap(self):
        groups = []
        for index in range(4):
            name = f"새빛소재{index}"
            row = article(f"{name} 2조원에 매각 추진", names=[name], roles={"target": [name]},
                          snippet=f"{name}는 미국에 본사를 두고 있다.",
                          url=f"https://official.example.com/{index}", origin="company_release")
            enrich_unknown_geographies([row], as_of=NOW)
            groups.append(cluster(row))
        self.assertEqual(filter_telegram_delivery_clusters(groups), groups)
        selected, _, omitted = _select_telegram_clusters(Briefing(NOW, [g.representative for g in groups], []), groups)
        self.assertEqual(len(selected), 3)
        self.assertEqual(sum(omitted.values()), 1)
        uncorroborated = copy.deepcopy(groups[0])
        uncorroborated.representative.item.origin = "naver_news"
        self.assertEqual(filter_telegram_delivery_clusters([uncorroborated]), [])

    def test_official_korean_target_or_seller_proves_link_without_inventing_direction(self):
        for title, names, role, name in (
            ("JYP 인수하겠다는데…수상한 공개매수 발표", ["JYP"], "target", "JYP"),
            ("LG화학, BPA 매각 결정", ["LG화학", "BPA"], "seller", "LG화학"),
            ("SG PE, 액상소석회 생산 '상우기업' 매각 추진", ["SG PE", "상우기업"], "seller", "SG PE"),
            ("콘텐트리중앙, 흑자 HLL중앙까지 매각 검토", ["콘텐트리중앙", "HLL중앙까지", "HLL중앙"], "target", "HLL중앙"),
        ):
            with self.subTest(title=title):
                row = article(title, names=names)
                enrich_unknown_geographies([row], as_of=NOW)
                self.assertEqual(verified_transaction_geography(row.item), "korea_related")
                self.assertIn((role, name, "KR"), {(p["role"], p["name"], p["country"]) for p in validated_geography_parties(row.item)})
                self.assertNotIn("buyer_country", row.item.metadata)
                self.assertNotEqual(infer_geography(row.item), "domestic")

    def test_registry_parent_country_cannot_fill_an_overseas_subsidiary(self):
        row = article("새매수인, LG화학 미국 자회사 인수 추진", names=["LG화학"], roles={"target": ["LG화학"]})
        enrich_unknown_geographies([row], as_of=NOW)
        self.assertEqual(validated_geography_parties(row.item), [])
        self.assertEqual(validated_geography_subjects(row.item), [])

    def test_one_foreign_background_subject_cannot_make_other_unknown_company_foreign(self):
        row = article("새빛소재, 사업 재편…인스타카트 제휴 검토", names=["새빛소재", "인스타카트"])
        enrich_unknown_geographies([row], as_of=NOW)
        self.assertEqual(len(validated_geography_subjects(row.item)), 1)
        self.assertFalse(all_headline_subjects_verified_foreign(row.item))
        self.assertEqual(filter_telegram_delivery_clusters([cluster(row)]), [cluster(row)])

    def test_forged_subject_country_or_changed_headline_does_not_survive_validation(self):
        row = article("인스타카트, 사업 재편…도어대시 매각설", names=["인스타카트", "도어대시"])
        enrich_unknown_geographies([row], as_of=NOW)
        before = copy.deepcopy(row.item.metadata)
        row.item.metadata["geography_evidence"]["subjects"][0]["country"] = "KR"
        self.assertEqual(len(validated_geography_subjects(row.item)), 1)
        self.assertFalse(all_headline_subjects_verified_foreign(row.item))
        row.item.metadata = before
        row.item.title = "새빛소재, 사업 재편 검토"
        self.assertEqual(validated_geography_subjects(row.item), [])


if __name__ == "__main__":
    unittest.main()
