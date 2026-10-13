import json
from html import escape
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import (
    evaluate_event_history,
    history_event_id,
    material_event_facts,
)
from newsclipper.issues import cluster_items, issue_key
from newsclipper.models import Briefing, NewsItem
from newsclipper.renderers import _telegram_title_tag, render_telegram
from newsclipper.taxonomy import (
    EVENT_MNA,
    GEO_CROSS_BORDER,
    GEO_OUTBOUND,
    STATUS_RUMOR,
)


KST = timezone(timedelta(hours=9))


def _classified(title: str, index: int):
    item = NewsItem(
        title=title,
        url=f"https://example.com/rumor-policy-{index}",
        source="example.com",
        published_at=datetime(2026, 7, 30, 7, tzinfo=KST)
        + timedelta(minutes=index),
        raw_snippet=title,
        origin="naver_news",
    )
    return classify_item(item, load_queries())


def _briefing(items):
    return Briefing(
        generated_at=datetime(2026, 7, 29, 23, tzinfo=timezone.utc),
        items=list(items),
        top_items=[],
    )


class RumorInformationPolicyTest(unittest.TestCase):
    def test_kioxia_choice_analysis_is_kept_as_cross_border_observation(self) -> None:
        item = _classified(
            "SK하이닉스 '일본 키옥시아 지분' 매각이냐 유지냐, "
            "경영권 인수는 일본...",
            1,
        )

        self.assertTrue(is_relevant(item.item, item))
        self.assertEqual(item.event_type, EVENT_MNA)
        self.assertEqual(item.deal_status, STATUS_RUMOR)
        self.assertEqual(item.confidence, "낮음")
        self.assertEqual(item.geography, GEO_CROSS_BORDER)

        text = render_telegram(_briefing([item]))

        self.assertIn("<b>[한국 연계 M&amp;A]</b>", text)
        self.assertNotIn("<b>[국내 M&amp;A]</b>", text)
        self.assertIn(escape(item.item.title, quote=False), text)
        self.assertIn("SK하이닉스", text)
        self.assertIn("매각이냐 유지냐", text)
        self.assertNotIn("경영권 거래", text)

    def test_named_control_rumor_is_kept_but_generic_market_rumor_is_not(self) -> None:
        named = _classified(
            "SK하이닉스, 키옥시아 경영권 인수 가능성 관측",
            2,
        )
        generic = _classified(
            "반도체 업계 M&A 가능성 관측",
            3,
        )

        self.assertTrue(is_relevant(named.item, named))
        self.assertEqual(named.deal_status, STATUS_RUMOR)
        self.assertEqual(named.geography, GEO_OUTBOUND)
        self.assertFalse(is_relevant(generic.item, generic))

        text = render_telegram(_briefing([named]))
        self.assertIn(escape(named.item.title, quote=False), text)
        self.assertIn("SK하이닉스", text)
        self.assertIn("경영권 인수 가능성", text)

    def test_tentative_tender_offer_is_not_presented_as_confirmed(self) -> None:
        tentative = _classified(
            "SK, SK시그넷 공개매수 추진 가능성",
            4,
        )
        confirmed = _classified(
            "SK, SK시그넷 공개매수 결정",
            5,
        )

        self.assertTrue(is_relevant(tentative.item, tentative))
        self.assertEqual(tentative.deal_status, STATUS_RUMOR)
        self.assertNotEqual(confirmed.deal_status, STATUS_RUMOR)

        tentative_text = render_telegram(_briefing([tentative]))
        confirmed_text = render_telegram(_briefing([confirmed]))
        self.assertIn(escape(tentative.item.title, quote=False), tentative_text)
        self.assertIn("SK, SK시그넷", tentative_text)
        self.assertIn("공개매수 추진 가능성", tentative_text)
        self.assertNotIn("\n- 공개매수", tentative_text)
        self.assertIn(escape(confirmed.item.title, quote=False), confirmed_text)
        self.assertIn("SK, SK시그넷", confirmed_text)

    def test_real_process_milestone_wins_over_outlook_words(self) -> None:
        binding_bid = _classified(
            "골프존카운티 매각 본입찰…성사 여부 주목",
            7,
        )
        sale_process = _classified(
            "CJ제일제당, 전분당 사업 매각 추진…실적 전망 상향",
            8,
        )

        for item in (binding_bid, sale_process):
            with self.subTest(title=item.item.title):
                self.assertNotEqual(item.deal_status, STATUS_RUMOR)
                self.assertNotIn(
                    "\n- 관측",
                    render_telegram(_briefing([item])),
                )
        self.assertIn(escape(binding_bid.item.title, quote=False), render_telegram(_briefing([binding_bid])))
        self.assertIn(escape(sale_process.item.title, quote=False), render_telegram(_briefing([sale_process])))

    def test_tentative_process_milestones_are_observations(self) -> None:
        cases = [
            ("골프존카운티 매각 본입찰 가능성", "본입찰 가능성"),
            (
                "A사, 골프존카운티 매각 본입찰 참여 여부",
                "본입찰 참여 여부",
            ),
            ("골프존카운티 매각 우협 선정 가능성", "우협 선정 가능성"),
            ("골프존카운티 매각 실사 착수 가능성", "실사 착수 가능성"),
        ]
        for offset, (title, context) in enumerate(cases, 70):
            item = _classified(title, offset)
            with self.subTest(title=title):
                self.assertEqual(item.deal_status, STATUS_RUMOR)
                text = render_telegram(_briefing([item]))
                self.assertIn(escape(title, quote=False), text)
                self.assertIn(context, text)

    def test_conditional_merger_review_is_regulatory_observation(self) -> None:
        item = _classified(
            "한국앤컴퍼니, 롯데렌탈 인수시 공정위 통과 무난?"
            "...'부품 내부화' 변수",
            6,
        )

        self.assertTrue(is_relevant(item.item, item))
        text = render_telegram(_briefing([item]))
        self.assertIn(escape(item.item.title, quote=False), text)
        self.assertIn("한국앤컴퍼니", text)
        self.assertNotIn("\n- 기업결합 승인", text)

    def test_regulatory_outcome_and_observation_wording_are_scoped(self) -> None:
        confirmed_cases = [
            (
                "공정위, 한국앤컴퍼니-롯데렌탈 기업결합 조건부 승인"
                "…연내 통합 전망",
                "조건부 승인",
            ),
            (
                "공정위, 한국앤컴퍼니-롯데렌탈 기업결합 불허"
                "…재심 여부는?",
                "기업결합 불허",
            ),
            (
                "공정위, 한국앤컴퍼니-롯데렌탈 기업결합 심사 제동",
                "규제 제동",
            ),
            (
                "공정위, 한국앤컴퍼니의 롯데렌탈 인수 승인",
                "기업결합 승인",
            ),
            (
                "한국앤컴퍼니-롯데렌탈 기업결합 승인 가능성 커져"
                "…공정위 승인 결정",
                "기업결합 승인",
            ),
        ]
        for offset, (title, label) in enumerate(confirmed_cases, 20):
            item = _classified(title, offset)
            with self.subTest(title=title):
                text = render_telegram(_briefing([item]))
                self.assertEqual(_telegram_title_tag(item), label)
                self.assertIn(escape(title, quote=False), text)
                self.assertNotIn("\n- 규제 관측", text)

        observed_titles = [
            "한국앤컴퍼니-롯데렌탈 기업결합 승인 유력",
            "한국앤컴퍼니-롯데렌탈 기업결합 조건부 승인 확실시",
            "한국앤컴퍼니-롯데렌탈 기업결합 불허될 듯",
            "한국앤컴퍼니-롯데렌탈 기업결합 승인?",
            "한국앤컴퍼니-롯데렌탈 기업결합 승인, 가능할까",
            "공정위, 한국앤컴퍼니-롯데렌탈 기업결합 승인 결정 가능성",
            "공정위, 한국앤컴퍼니-롯데렌탈 기업결합 승인 결정?",
            "공정위, 한국앤컴퍼니-롯데렌탈 기업결합 불허 결정 전망",
            (
                "공정위, 한국앤컴퍼니-롯데렌탈 "
                "기업결합 심사 제동 가능성"
            ),
            (
                "한국앤컴퍼니가 롯데렌탈 인수 땐 "
                "공정위 심사 통과 유력"
            ),
        ]
        for offset, title in enumerate(observed_titles, 30):
            item = _classified(title, offset)
            with self.subTest(title=title):
                text = render_telegram(_briefing([item]))
                self.assertEqual(_telegram_title_tag(item), "규제 관측")
                self.assertIn(escape(title, quote=False), text)
                self.assertNotIn("\n- 기업결합 승인", text)
                self.assertNotIn("\n- 기업결합 불허", text)


class KioxiaRumorIdentityTest(unittest.TestCase):
    def test_stake_observation_variants_share_one_event(self) -> None:
        items = [
            _classified(
                "SK하이닉스 '일본 키옥시아 지분' 매각이냐 유지냐, "
                "경영권 인수는 일본...",
                10,
            ),
            _classified(
                "SK하이닉스, 일본 키옥시아 보유 지분 매각 가능성",
                11,
            ),
        ]

        clusters = cluster_items(items)

        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            {issue_key(item) for item in items},
            {"alias:sk하이닉스키옥시아지분관측|strategic-stake"},
        )
        self.assertEqual(
            history_event_id(clusters[0]),
            "event:alias:sk하이닉스키옥시아지분관측|strategic-stake",
        )

    def test_control_acquisition_observation_variants_share_one_event(self) -> None:
        items = [
            _classified(
                "SK하이닉스, 일본 키옥시아 경영권 인수설 재점화",
                14,
            ),
            _classified(
                "SK Hynix, Kioxia 경영권 인수 유력",
                15,
            ),
            _classified(
                "SK하이닉스, 키옥시아 경영권 인수 추진 여부 주목",
                16,
            ),
        ]

        self.assertEqual(
            {issue_key(item) for item in items},
            {"alias:sk하이닉스키옥시아인수관측|acquisition"},
        )
        self.assertEqual(len(cluster_items(items)), 1)

    def test_stake_and_control_observations_remain_separate(self) -> None:
        stake = _classified(
            "SK하이닉스, 키옥시아 보유 지분 매각 가능성",
            17,
        )
        control = _classified(
            "SK하이닉스, 키옥시아 경영권 인수 가능성 관측",
            18,
        )

        self.assertNotEqual(issue_key(stake), issue_key(control))
        self.assertEqual(len(cluster_items([stake, control])), 2)

    def test_binding_transaction_is_not_absorbed_by_observation_alias(self) -> None:
        titles = [
            "SK하이닉스, 키옥시아 지분 매각 계약 체결",
            "인수설 현실로…SK하이닉스, 키옥시아 지분 매각 결정",
            "SK하이닉스, 키옥시아 인수 계약 서명…업황 전망",
        ]
        for offset, title in enumerate(titles, 40):
            confirmed = _classified(title, offset)
            with self.subTest(title=title):
                self.assertNotIn(
                    "sk하이닉스키옥시아",
                    issue_key(confirmed),
                )
                self.assertNotEqual(confirmed.deal_status, STATUS_RUMOR)

    def test_legacy_ids_do_not_resend_matching_observation_scenarios(self) -> None:
        as_of = datetime(2026, 7, 30, 8, tzinfo=KST)
        cases = [
            (
                _classified(
                    "SK하이닉스 '일본 키옥시아 지분' 매각이냐 유지냐, "
                    "경영권 인수는 일본...",
                    50,
                ),
                "event:alias:sk하이닉스키옥시아지분관측|strategic-stake",
                "event:ownership-transfer:키옥시아",
            ),
            (
                _classified(
                    "SK하이닉스, 키옥시아 경영권 인수 가능성 관측",
                    51,
                ),
                "event:alias:sk하이닉스키옥시아인수관측|acquisition",
                "event:deal:sk하이닉스|키옥시아|acquisition",
            ),
        ]
        for current, expected_id, legacy_id in cases:
            with self.subTest(legacy_id=legacy_id):
                cluster = cluster_items([current])[0]
                current_id = history_event_id(cluster)
                facts = sorted(material_event_facts(cluster))
                self.assertEqual(current_id, expected_id)
                payload = {
                    "version": 1,
                    "updated_at": as_of.isoformat(),
                    "events": {
                        legacy_id: {
                            "facts": facts,
                            "first_seen": as_of.isoformat(),
                            "last_seen": as_of.isoformat(),
                            "last_sent": as_of.isoformat(),
                            "last_sent_status": "new",
                        }
                    },
                }
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "events.json"
                    path.write_text(
                        json.dumps(payload, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    display, statuses, _facts = evaluate_event_history(
                        [current],
                        path,
                        as_of=as_of + timedelta(days=1),
                    )

                self.assertEqual(display, [])
                self.assertEqual(statuses[current_id], "unchanged")

    def test_new_alias_then_next_day_wording_variant_is_unchanged(self) -> None:
        first = _classified(
            "SK하이닉스, 키옥시아 경영권 인수설 재점화",
            60,
        )
        repeated = _classified(
            "SK Hynix, Kioxia 경영권 인수 유력",
            61,
        )
        first_cluster = cluster_items([first])[0]
        repeated_cluster = cluster_items([repeated])[0]
        event_id = history_event_id(first_cluster)
        as_of = datetime(2026, 7, 30, 8, tzinfo=KST)
        payload = {
            "version": 1,
            "updated_at": as_of.isoformat(),
            "events": {
                event_id: {
                    "facts": sorted(material_event_facts(first_cluster)),
                    "first_seen": as_of.isoformat(),
                    "last_seen": as_of.isoformat(),
                    "last_sent": as_of.isoformat(),
                    "last_sent_status": "new",
                }
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )
            display, statuses, _facts = evaluate_event_history(
                [repeated],
                path,
                as_of=as_of + timedelta(days=1),
            )

        self.assertEqual(history_event_id(repeated_cluster), event_id)
        self.assertEqual(display, [])
        self.assertEqual(statuses[event_id], "unchanged")


if __name__ == "__main__":
    unittest.main()
