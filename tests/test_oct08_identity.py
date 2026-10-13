from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import (
    clean_company_candidate, explicit_funding_recipient,
    headline_control_sale_parties,
)
from newsclipper.config import load_queries
from newsclipper.entity_identity import EntityRegistry
from newsclipper.event_history import evaluate_event_history, history_event_id
from newsclipper.issues import cluster_items, funding_headline_rounds, issue_key
from newsclipper.models import NewsItem


AS_OF = datetime(2026, 10, 8, 8, 10, tzinfo=timezone(timedelta(hours=9)))
CONTROL_TITLES = (
    "버킷스튜디오, 美금융사 NMSI와 경영권 매각 본계약 체결",
    "버킷스튜디오 최대주주, NMSI에 경영권 매각…매매가 약 1000억",
)
FUNDING_TITLES = (
    "언에이아이, 일신창업투자로부터 Pre-A 투자 유치…AI 더빙·스포츠 미디어 사업 확대",
    "언에이아이, 일신창업투자서 프리-A 투자 유치···AI 스포츠 미디어로 사업 넓힌다",
)


class October08IdentityTest(unittest.TestCase):
    """Reported headline regressions; snippets below are synthetic adversarial cases.

    The delivered receipt contains event IDs, not the original search snippets.
    These tests do not claim to replay unavailable raw collection artifacts.
    """

    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def article(self, title, snippet="", index=0, metadata=None, origin="naver_news"):
        return classify_item(NewsItem(
            title, f"https://example.test/oct08/{index}", "example.test",
            AS_OF - timedelta(hours=12), snippet, origin, metadata or {},
        ), self.queries)

    def test_reported_control_sale_titles_share_original_bilateral_identity(self):
        rows = [self.article(title, index=i) for i, title in enumerate(CONTROL_TITLES)]
        for row in rows:
            self.assertEqual(row.item.metadata["transaction_party_roles"], {
                "buyer": ["NMSI"], "target": ["버킷스튜디오"],
            })
            self.assertEqual(set(row.item.metadata["companies"]), {"NMSI", "버킷스튜디오"})
            self.assertEqual(issue_key(row), "deal:nmsi|버킷스튜디오|acquisition")
        for order in (rows, list(reversed(rows))):
            clusters = cluster_items(order)
            self.assertEqual(len(clusters), 1)
            self.assertEqual(history_event_id(clusters[0]), "event:deal:nmsi|버킷스튜디오|acquisition")

    def test_control_sale_grammar_is_not_specific_to_reported_companies(self):
        for title in (
            "한빛테크 최대주주, ABC에 경영권 매각",
            "한빛테크, 英투자사 ABC와 경영권 매각 본계약 체결",
            "한빛테크, 미국 금융사 ABC에게 경영권 매각",
        ):
            self.assertEqual(headline_control_sale_parties(title), ("ABC", "한빛테크"))
        for title in (
            "한빛테크, ABC에 반도체 사업부 매각",
            "한빛테크, ABC와 경영권 매각 자문 계약",
            "한빛테크 최대주주, ABC 경영권 인수 검토",
        ):
            self.assertIsNone(headline_control_sale_parties(title))

    def test_distinct_targets_buyers_and_minority_stakes_are_preserved(self):
        original = self.article(CONTROL_TITLES[0])
        for index, title in enumerate((
            "다른스튜디오, NMSI와 경영권 매각 본계약 체결",
            "버킷스튜디오, ABC와 경영권 매각 본계약 체결",
            "NMSI, 버킷스튜디오 소수지분 5% 투자",
            "버킷스튜디오, NMSI에 콘텐츠 사업부 매각",
        ), 1):
            with self.subTest(title=title):
                self.assertEqual(len(cluster_items([original, self.article(title, index=index)])), 2)

    def test_repaired_identity_suppresses_sent_contract_but_allows_completion(self):
        event_id = "event:deal:nmsi|버킷스튜디오|acquisition"
        prior_date = (AS_OF - timedelta(days=1)).isoformat()
        prior = {"version": 1, "events": {event_id: {
            "first_seen": prior_date, "last_seen": prior_date, "last_sent": prior_date,
            "facts_schema_version": 4,
            "facts": ["stage:confirmed", "status:contract", "control:control_transfer",
                      "price:1000억원", "party:nmsi", "party:버킷스튜디오"],
        }}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(prior, ensure_ascii=False), encoding="utf-8")
            original_bytes = path.read_bytes()
            rows = [self.article(title, index=i) for i, title in enumerate(CONTROL_TITLES)]
            display, statuses, _facts = evaluate_event_history(rows, path, as_of=AS_OF)
            self.assertFalse(display)
            self.assertEqual(statuses[event_id], "unchanged")
            completed = self.article("버킷스튜디오, NMSI에 경영권 매각 완료…잔금 납입", index=2)
            display, statuses, _facts = evaluate_event_history([completed], path, as_of=AS_OF)
            self.assertIn(event_id, display)
            self.assertEqual(statuses[event_id], "updated")
            self.assertEqual(path.read_bytes(), original_bytes)

    def test_recipient_headline_outweighs_snippet_particle_ambiguity(self):
        snippets = (
            "AI 스타트업 언에이아이 투자 유치에 성공했다.",
            "AI 스타트업 언에이아이가 투자를 유치했다.",
        )
        rows = [self.article(title, snippets[i], i) for i, title in enumerate(FUNDING_TITLES)]
        for row in rows:
            self.assertEqual(explicit_funding_recipient(row.item.title, row.item.raw_snippet), "언에이아이")
            self.assertEqual(issue_key(row), "funding:언에이아이")
            self.assertIn("언에이아이", row.item.metadata["companies"])
            self.assertTrue({"언에이아", "더빙", "유치", "일신창업투자로부터"}.isdisjoint(row.item.metadata["companies"]))
        clusters = cluster_items(rows)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(history_event_id(clusters[0]), "event:funding:언ai:round:pre-a")

    def test_real_company_name_ending_like_particle_remains_intact(self):
        for name in ("언에이아이", "카카오페이", "메가", "하와이"):
            title = f"{name}, ABC로부터 시리즈 A 투자 유치"
            self.assertEqual(explicit_funding_recipient(title), name)
            self.assertEqual(clean_company_candidate(name), name)
        # Similar names are not linked simply by removing a final 이.
        rows = [self.article("언에이아이, ABC로부터 시리즈 A 투자 유치"),
                self.article("언에이아, ABC로부터 시리즈 A 투자 유치", index=1)]
        self.assertEqual(len(cluster_items(rows)), 2)

    def test_round_or_recipient_changes_do_not_merge(self):
        original = self.article(FUNDING_TITLES[0])
        for index, title in enumerate((
            FUNDING_TITLES[0].replace("언에이아이", "별빛에이아이"),
            FUNDING_TITLES[0].replace("Pre-A", "시리즈 B"),
        ), 1):
            self.assertEqual(len(cluster_items([original, self.article(title, index=index)])), 2)

    def test_amount_before_acquisition_target_does_not_displace_buyer(self):
        row = self.article(
            "파라마운트, 1100억달러 규모 워너 인수 완료⋯‘스카이댄스’ 출범",
            "워너브라더스 인수가 완료됐다.",
        )
        self.assertEqual(row.item.metadata["transaction_party_roles"], {
            "buyer": ["파라마운트"], "target": ["워너"],
        })
        self.assertIn("파라마운트", issue_key(row))
        # Do not register a broad Warner shorthand alias: it also names a
        # different music business, so translation requires specific evidence.
        other = self.article("소니, 워너뮤직 인수 완료", index=1)
        self.assertEqual(len(cluster_items([row, other])), 2)

    def test_common_roles_and_predicates_cannot_become_entity_names(self):
        for name in ("외부주주", "외부 주주", "일반주주", "많은", "높은", "투자유치", "투자 유치", "유치"):
            self.assertEqual(clean_company_candidate(name), "", name)
        self.assertEqual(clean_company_candidate("금융사 NMSI"), "NMSI")
        self.assertEqual(clean_company_candidate("금융사랑"), "금융사랑")

    def test_named_series_subject_survives_without_inventing_unnamed_target(self):
        row = self.article("[알테오젠 자회사 흡수합병 셈법] 외부 주주 37% 변수…주매청 30...",
                           "외부주주 지분 확보가 필요하다.")
        self.assertEqual(row.item.metadata["companies"], ["알테오젠"])
        self.assertNotIn("외부주주", issue_key(row))
        self.assertNotIn("transaction_party_roles", row.item.metadata)

    def test_legal_bilingual_acronym_requires_exact_pronunciation(self):
        for legal in ("케이엔더블유 (KNW CO., LTD.)", "케이엔더블유KNWCoLtd"):
            registry = EntityRegistry({}).with_observed_names(["케이엔더블유", legal])
            self.assertEqual(registry.entity_id(legal), registry.entity_id("케이엔더블유"))
            self.assertEqual(registry.canonical_name(legal), "케이엔더블유")
        for legal in ("케이엔더블유 (ABC CO., LTD.)", "케이엔더블유 (KNW Holdings)",
                      "케이엔더블유코리아 (KNW CO., LTD.)", "미래산업 (MIRAE CO., LTD.)"):
            registry = EntityRegistry({}).with_observed_names(["케이엔더블유", legal])
            self.assertIsNone(registry.resolve(legal), legal)

    def test_conflicting_official_entities_block_legal_alias_link(self):
        legal = "케이엔더블유 (KNW CO., LTD.)"
        registry = EntityRegistry({}).with_entity_references([
            {"name": "케이엔더블유", "entity_id": "dart:11111111"},
            {"name": legal, "entity_id": "dart:22222222"},
        ]).with_observed_names(["케이엔더블유", legal])
        self.assertNotEqual(registry.entity_id(legal), registry.entity_id("케이엔더블유"))

    def test_reciprocal_filings_merge_bilingual_parties_but_not_other_targets(self):
        # Synthetic structured fields reproducing the observed compact names;
        # the original Oct 8 DART response is not available in the repository.
        target = self.article(
            "케이엔더블유 - 최대주주변경을수반하는주식양수도계약체결", origin="dart",
            metadata={"transaction_type": "acquisition",
                      "transaction_parties": ["케이엔더블유", "비지에프", "비지에프에코머티리얼즈"],
                      "transaction_party_roles": {"buyer": ["비지에프"], "target": ["케이엔더블유"],
                                                  "seller": ["비지에프에코머티리얼즈"]}},
        )
        def filing(name, index):
            return self.article("BGF - 타법인주식및출자증권취득결정", index=index, origin="dart",
                metadata={"transaction_type": "acquisition", "transaction_parties": ["BGF", name],
                          "transaction_party_roles": {"target": [name]}})
        buyer = filing("케이엔더블유 (KNW CO., LTD.)", 1)
        for order in ([target, buyer], [buyer, target]):
            clusters = cluster_items(order)
            self.assertEqual(len(clusters), 1)
            self.assertEqual(history_event_id(clusters[0]), "event:deal:비지에프|케이엔더블유|acquisition")
        self.assertEqual(len(cluster_items([target, buyer, filing("케이엔더블유코리아", 2)])), 2)

    def test_bridge_is_current_round_and_investor_name_is_not_a_round(self):
        for word in ("브릿지", "브리지", "bridge"):
            row = self.article(f"빅크, {word} 투자 유치", "빅크는 지난해 시리즈 A 투자를 유치했다.")
            self.assertEqual(funding_headline_rounds(row), {"bridge"})
        row = self.article("빅크, 스톤브릿지벤처스로부터 투자 유치")
        self.assertNotIn("bridge", funding_headline_rounds(row))
        for title in ("루미노랩, 브리지 50억원 투자 유치", "루미노랩, bridge funding 유치"):
            self.assertEqual(funding_headline_rounds(self.article(title)), {"bridge"})


if __name__ == "__main__":
    unittest.main()
