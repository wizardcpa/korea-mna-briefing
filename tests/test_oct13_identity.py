from __future__ import annotations

import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import random
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import (
    clean_company_candidate, corroborated_article_target,
    personal_stake_transaction_parties,
)
from newsclipper.config import load_queries
from newsclipper.issues import canonical_company_name, cluster_items, issue_key
from newsclipper.models import NewsItem


FIXTURE = Path(__file__).parent / "fixtures" / "oct13_identity_raw.json"
AS_OF = datetime.fromisoformat("2026-10-13T08:10:00+09:00")


class October13IdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()
        cls.raw = json.loads(FIXTURE.read_text(encoding="utf-8"))["items"]

    def rows(self, *urls):
        result = []
        for raw in self.raw:
            if urls and not any(url in raw["url"] for url in urls):
                continue
            row = copy.deepcopy(raw)
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            result.append(classify_item(NewsItem(**row), self.queries))
        return result

    def article(self, title, snippet="", *, days=0, index=0):
        return classify_item(NewsItem(title, f"https://example.test/oct13/{index}",
            "example.test", AS_OF - timedelta(days=days), snippet, "naver_news"), self.queries)

    def test_actual_five_duplicate_groups_preserve_all_fourteen_sources(self):
        rows = self.rows()
        expected = {
            "deal:김동선|한화m&s|strategic-stake": 6,
            "event:ownership-transfer:우정항공": 2,
            "deal:efforce|troops|acquisition": 2,
            "event:ownership-transfer:상상인저축은행": 2,
            "capital-market:씨앤엠:ipo": 2,
        }
        for order in (rows, list(reversed(rows)), random.Random(13).sample(rows, len(rows))):
            clusters = cluster_items(order)
            self.assertEqual({c.key: len(c.items) for c in clusters}, expected)
            self.assertEqual({r.item.url for c in clusters for r in c.items}, {r.item.url for r in rows})

    def test_personal_offer_roles_exclude_job_funding_and_predicate_fragments(self):
        rows = self.rows("3051997", "2331775", "145456", "dlt202610120017", "675412", "20261013010003442")
        self.assertEqual(len(rows), 6)
        for row in rows:
            with self.subTest(title=row.item.title):
                self.assertEqual(row.item.metadata["transaction_party_roles"], {
                    "buyer": ["김동선"], "target": ["한화M&S"],
                })
                self.assertEqual(set(row.item.metadata["companies"]), {"김동선", "한화M&S"})
                self.assertNotIn("한화생명", issue_key(row))

    def test_same_offer_does_not_absorb_other_buyers_targets_or_employer(self):
        original = self.rows("3051997")[0]
        for index, title in enumerate((
            "김영수 한화M&S 사장, 개인 자금으로 지분 19% 공개매수",
            "김동선 별빛홀딩스 사장, 개인 자금으로 지분 19% 공개매수",
            "김동선, 한화생명 1285억원 공개매수",
        )):
            other = self.article(title, "김동선 사장이 공개매수에 나선다.", index=index)
            self.assertEqual(len(cluster_items([original, other])), 2, title)
        self.assertIsNone(personal_stake_transaction_parties(
            "김동선 한화M&S 사장, 우정항공 공개매수"))
        self.assertIsNone(personal_stake_transaction_parties("네이버, 한화M&S 1000억원 공개매수"))
        self.assertIsNone(personal_stake_transaction_parties(
            "가람그룹, 2000억원 공개매수…책임경영 강화",
            "김지훈 회장은 개인 자금을 출자했다."))

    def test_full_raw_offer_cluster_retains_bilateral_identity(self):
        raw_rows = json.loads((FIXTURE.parent / "oct13_hanwha_raw.json").read_text(encoding="utf-8"))["items"]
        rows = []
        for raw in raw_rows:
            row = copy.deepcopy(raw)
            row["published_at"] = datetime.fromisoformat(row["published_at"])
            rows.append(classify_item(NewsItem(**row), self.queries))
        expected_urls = {r.item.url for r in self.rows(
            "3051997", "2331775", "145456", "dlt202610120017", "675412", "20261013010003442")}
        for order in (rows, list(reversed(rows))):
            selected = [c for c in cluster_items(order) if expected_urls & {r.item.url for r in c.items}]
            self.assertEqual(len(selected), 1)
            self.assertEqual(selected[0].key, "deal:김동선|한화m&s|strategic-stake")
            self.assertTrue(expected_urls <= {r.item.url for r in selected[0].items})

    def test_prospective_owner_requires_current_offer_by_exact_title_parties(self):
        title='김동선, 한화M&S 최대주주 눈앞…독립경영 기반 다진다'
        raw_rows=json.loads((FIXTURE.parent/'oct13_hanwha_raw.json').read_text(encoding='utf-8'))['items']
        snippet=next(row['raw_snippet'] for row in raw_rows
            if '2119609' in row['url'] and '19% 공개매수' in row['raw_snippet'])
        self.assertEqual(personal_stake_transaction_parties(title,snippet),('김동선','한화M&S'))
        row=self.article(title,snippet,index=15)
        self.assertEqual(row.item.metadata['transaction_party_roles'],
            {'buyer':['김동선'],'target':['한화M&S']})
        self.assertEqual(issue_key(row),'deal:김동선|한화m&s|strategic-stake')
        for body in (
            '',
            '김동선 사장이 한화M&S의 경영에 참여한다.',
            '김영수 사장이 한화M&S 지분 19% 공개매수에 나선다.',
            '김동선 사장이 별빛홀딩스 지분 19% 공개매수에 나선다.',
            '지난해 김동선 사장이 한화M&S 지분 19% 공개매수에 나선다는 계획을 밝혔다.',
            '2025년 김동선 사장이 한화M&S 지분 19% 공개매수에 나선다.',
            '김동선 사장이 한화M&S 지분 19% 공개매수에 나선다면 최대주주가 된다.',
            '김동선 사장이 한화M&S 지분 19% 공개매수에 나선다는 보도를 부인했다.',
        ):
            with self.subTest(body=body):
                self.assertIsNone(personal_stake_transaction_parties(title,body))

    def test_local_title_discrepancy_uses_signed_clause_without_global_alias(self):
        row = self.rows("639833")[0]
        self.assertEqual(row.item.metadata["transaction_party_roles"]["target"], ["우정항공"])
        self.assertEqual(row.item.metadata["article_target_correction"]["headline_name"], "우정화물")
        self.assertNotEqual(canonical_company_name("우정화물"), canonical_company_name("우정항공"))
        original = row.item.raw_snippet
        for snippet in (
            original.replace("12일", "지난해"),
            original.replace("삼성SDS", "네이버"),
            original.replace("우정항공", "우정물류에어"),
            original + " 우정화물은 별도 거래다.",
            original + " 우정물류 지분 100%를 인수하는 주식양수도계약을 체결했다.",
        ):
            self.assertIsNone(corroborated_article_target(row.item.title, snippet), snippet)
        unrelated = self.article("삼성SDS, 우정화물 인수 계약", index=9)
        self.assertEqual(len(cluster_items([self.rows("3822249")[0], unrelated])), 2)

    def test_bilingual_all_share_pair_requires_same_parties_signed_current_deal(self):
        english = self.rows("421525")[0]
        korean = self.rows("421523")[0]
        self.assertEqual(english.item.metadata["transaction_party_roles"], {
            "buyer": ["TROOPS"], "target": ["EFFORCE"],
        })
        self.assertEqual(len(cluster_items([english, korean])), 1)
        for index, (title, snippet, days) in enumerate((
            (korean.item.title.replace("에포스", "다른테크"), korean.item.raw_snippet.replace("에포스", "다른테크"), 0),
            (korean.item.title, korean.item.raw_snippet, 30),
            ("트룹스, 에포스와 합병 가능성 검토", "양사는 합병을 검토한다.", 0),
            ("트룹스, 에포스와 합병 계약", "양사는 합병 계약을 체결했다.", 0),
        )):
            other = self.article(title, snippet, days=days, index=index)
            self.assertEqual(len(cluster_items([english, other])), 2, title)

    def test_ipo_time_modifier_cannot_replace_explicit_issuer(self):
        rows = self.rows("3821451", "116155")
        self.assertEqual({issue_key(row) for row in rows}, {"capital-market:씨앤엠:ipo"})
        unrelated = self.article("다른모션, 청구 4주 만에 코스닥 상장예비심사 통과", index=4)
        self.assertEqual(len(cluster_items([*rows, unrelated])), 2)

    def test_short_bank_names_do_not_absorb_parent_or_sister_bank(self):
        rows = self.rows("2026101200321", "639844")
        self.assertEqual(len(cluster_items(rows)), 1)
        self.assertNotEqual(canonical_company_name("상상인"), canonical_company_name("상상인저축"))
        self.assertNotEqual(canonical_company_name("상상인플러스저축은행"), canonical_company_name("상상인저축"))
        other = self.article("상상인플러스저축은행 매각협상 연기", index=7)
        self.assertEqual(len(cluster_items([*rows, other])), 2)

    def test_predicates_are_rejected_but_company_stems_preserved(self):
        for value in ("투입해", "투입하며", "집행하고", "사재로", "조건부", "주식교환", "책임경영", "보다", "만에"):
            self.assertEqual(clean_company_candidate(value), "", value)
        for value in ("조건부테크", "만에너지", "책임경영연구소", "카카오페이"):
            self.assertEqual(clean_company_candidate(value), value)


if __name__ == "__main__":
    unittest.main()
