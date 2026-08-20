from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import newsclipper.issues as issues_module
from newsclipper.event_history import (
    evaluate_event_history,
    history_event_id,
    material_event_facts,
    record_sent_events,
)
from newsclipper.issues import cluster_items, issue_key
from newsclipper.models import Briefing, ClassifiedItem, NewsItem


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 20, 8, 10, tzinfo=KST)


def _classified(
    title: str,
    *,
    url: str | None = None,
    snippet: str = "",
    origin: str = "naver_news",
    metadata: dict | None = None,
    stage: str = "진행 중 딜/매각설",
    event_type: str = "mna",
    deal_status: str = "process",
    control_effect: str = "control_transfer",
    story_role: str = "transaction",
) -> ClassifiedItem:
    return ClassifiedItem(
        item=NewsItem(
            title=title,
            url=url or f"https://example.com/{abs(hash(title))}",
            source="example.com",
            published_at=AS_OF,
            raw_snippet=snippet or title,
            origin=origin,
            metadata=dict(metadata or {}),
        ),
        stage=stage,
        sector="기타",
        confidence="높음",
        score=90,
        summary=title,
        event_type=event_type,
        deal_status=deal_status,
        control_effect=control_effect,
        geography="domestic",
        story_role=story_role,
    )


def _event(item: ClassifiedItem) -> tuple[str, set[str]]:
    cluster = cluster_items([item])[0]
    return history_event_id(cluster), material_event_facts(cluster)


def _write_ledger(path: Path, events: dict[str, dict]) -> None:
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "updated_at": AS_OF.isoformat(),
                "events": events,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _sent_entry(
    facts: set[str] | list[str],
    *,
    observed_facts: set[str] | list[str] | None = None,
    last_sent: datetime = AS_OF,
    url_hashes: list[str] | None = None,
    family_keys: list[str] | None = None,
) -> dict:
    values = sorted(facts)
    return {
        "facts": values,
        "observed_facts": sorted(observed_facts if observed_facts is not None else values),
        "first_seen": last_sent.isoformat(),
        "last_seen": last_sent.isoformat(),
        "last_sent": last_sent.isoformat(),
        "last_sent_status": "new",
        "observed_url_hashes": list(url_hashes or []),
        "observed_family_keys": list(family_keys or []),
    }


class Aug20IdentityHistoryTest(unittest.TestCase):
    def test_repeated_cluster_identity_reuses_company_extraction(self) -> None:
        items = [
            _classified(
                f"{word} 거래 검토",
                url=f"https://example.com/cache-{index}",
                metadata={"companies": [f"{word}Corp"]},
            )
            for index, word in enumerate(("Alpha", "Bravo", "Charlie"))
        ]
        issues_module._COMPANY_EXTRACTION_CACHE.clear()
        original = issues_module.extract_companies
        with patch.object(
            issues_module,
            "extract_companies",
            wraps=original,
        ) as extractor:
            clusters = issues_module.cluster_items(items)
            expected = [
                issues_module.cluster_event_id(cluster)
                for cluster in clusters
            ]
            for _ in range(5):
                self.assertEqual(
                    [
                        issues_module.cluster_event_id(cluster)
                        for cluster in clusters
                    ],
                    expected,
                )

        self.assertLessEqual(extractor.call_count, len(items))

    def test_sgc_minority_stake_ignores_kai_background_alias(self) -> None:
        sgc = _classified(
            "노앤파트너스, SGC그린파워 소수지분 인수…발전 인프라 투자",
            snippet=(
                "노앤파트너스가 SGC그린파워 소수지분을 인수했다. "
                "한편 파이브가이즈 매각과 KAI 인수전도 시장의 관심을 받았다."
            ),
            metadata={
                "companies": ["노앤파트너스", "SGC그린파워", "KAI"],
                "transaction_parties": ["노앤파트너스", "SGC그린파워"],
                "transaction_party_roles": {
                    "buyer": ["노앤파트너스"],
                    "target": ["SGC그린파워"],
                },
            },
            stage="확정 딜/공시",
            event_type="minority_equity",
            deal_status="signed",
            control_effect="non_control",
        )
        kai = _classified(
            "한화·현대로템, KAI 인수전 참여 검토",
            metadata={"companies": ["한화", "현대로템", "KAI"]},
        )

        sgc_id, _facts = _event(sgc)
        kai_id, _ = _event(kai)

        self.assertEqual(
            sgc_id,
            "event:deal:sgc그린파워|노앤파트너스|strategic-stake",
        )
        self.assertNotEqual(sgc_id, kai_id)
        self.assertNotIn("kai인수전", issue_key(sgc))

    def test_snippet_only_alias_is_blocked_with_partial_or_missing_roles(self) -> None:
        metadata_cases = (
            {
                "companies": ["노앤파트너스", "SGC그린파워"],
                "transaction_parties": ["노앤파트너스", "SGC그린파워"],
            },
            {
                "companies": ["노앤파트너스", "SGC그린파워"],
                "transaction_parties": ["노앤파트너스", "SGC그린파워"],
                "transaction_party_roles": {"buyer": ["노앤파트너스"]},
            },
            {
                "companies": ["노앤파트너스", "SGC그린파워"],
                "transaction_party_roles": {"buyer": ["노앤파트너스"]},
            },
        )
        stable_ids: list[str] = []
        for index, metadata in enumerate(metadata_cases):
            with self.subTest(index=index):
                item = _classified(
                    "노앤파트너스, SGC그린파워 소수지분 인수",
                    url=f"https://example.com/partial-role-{index}",
                    snippet=(
                        "시장에서는 파이브가이즈 매각과 KAI 인수전도 "
                        "거론됐다."
                    ),
                    metadata=metadata,
                    stage="확정 딜/공시",
                    event_type="minority_equity",
                    deal_status="signed",
                    control_effect="non_control",
                )

                self.assertNotIn("파이브가이즈", issue_key(item))
                self.assertNotIn("kai인수전", issue_key(item))
                event_id, _facts = _event(item)
                self.assertEqual(
                    event_id,
                    "event:deal:sgc그린파워|노앤파트너스|strategic-stake",
                )
                stable_ids.append(event_id)

        other = _classified(
            "노앤파트너스, 코윈테크 소수지분 인수",
            snippet="시장에서는 파이브가이즈 매각도 거론됐다.",
            metadata={
                "companies": ["노앤파트너스", "코윈테크"],
                "transaction_parties": ["노앤파트너스", "코윈테크"],
            },
            stage="확정 딜/공시",
            event_type="minority_equity",
            deal_status="signed",
            control_effect="non_control",
        )
        other_id, _facts = _event(other)
        self.assertNotEqual(other_id, stable_ids[0])
        self.assertIn("코윈테크", other_id)

    def test_predicate_fragments_never_become_event_parties(self) -> None:
        cases = (
            (
                "하나투어, 다시 돌리는 경영권 매각 시계",
                "돌리",
                {"target": ["돌리"]},
            ),
            (
                "하나은행, PEF 손잡고 인수금융 독주",
                "손잡고",
                {"buyer": ["하나은행"], "target": ["손잡고"]},
            ),
            (
                "수협은행장, 증권사 M&A 계약 체결이나 연임은 불투명",
                "체결이나",
                {"buyer": ["수협은행"], "target": ["체결이나"]},
            ),
        )
        for index, (title, junk, roles) in enumerate(cases):
            with self.subTest(junk=junk):
                item = _classified(
                    title,
                    url=f"https://example.com/junk-{index}",
                    metadata={
                        "companies": [title.split(",", 1)[0], junk],
                        "transaction_parties": [title.split(",", 1)[0], junk],
                        "transaction_party_roles": roles,
                    },
                )
                event_id, facts = _event(item)
                self.assertNotIn(junk, event_id)
                self.assertNotIn(f"party:{junk}", facts)

        hanatour = _classified(
            "하나투어, 다시 돌리는 경영권 매각 시계",
            metadata={
                "companies": ["하나투어", "돌리"],
                "transaction_party_roles": {"target": ["돌리"]},
            },
        )
        self.assertEqual(_event(hanatour)[0], "event:ownership-transfer:하나투어")

    def test_context_local_amounts_exclude_financing_capex_and_old_round(self) -> None:
        kdb = _classified(
            "한투금융, KDB생명 인수 실탄 따져보니…출자 여력 6000억",
            snippet="KDB생명 인수 우선협상대상자로 선정됐고 출자 여력은 6000억원이다.",
            metadata={"companies": ["한투금융", "KDB생명"]},
        )
        flaekt = _classified(
            "삼성전자, 플랙트 인수 1년 만에 2400억 투자…냉각시장 공략",
            snippet="인수 완료 후 생산설비에 2400억원을 투자한다.",
            metadata={"companies": ["삼성전자", "플랙트"]},
            deal_status="completed",
        )
        ihw = _classified(
            "저전력 AI 반도체 iHW, 520억원 시리즈A 투자 유치",
            snippet="iHW는 앞서 프리A에서 120억원을 유치한 뒤 이번 시리즈A 520억원을 유치했다.",
            stage="VC/스타트업 투자",
            event_type="startup_funding",
            deal_status="signed",
            control_effect="non_control",
        )

        self.assertNotIn("price:6000억원", _event(kdb)[1])
        self.assertNotIn("price:2400억원", _event(flaekt)[1])
        ihw_facts = _event(ihw)[1]
        self.assertIn("amount:krw:520억", ihw_facts)
        self.assertNotIn("amount:krw:120억", ihw_facts)

    def test_question_form_failure_is_not_terminal_but_confirmed_failure_is(self) -> None:
        uncertain = [
            _classified(
                "대구백화점 지분거래일 또 연기…매각 무산되나",
                snippet="잔금 지급 여부에 따라 무산 가능성도 제기된다.",
                deal_status="failed",
            ),
            _classified("성원에너텍 매각 무산될 가능성 커져", deal_status="failed"),
            _classified("성원에너텍 매각 무산될 위기", deal_status="failed"),
            _classified("성원에너텍 매각 무산될 수 있다", deal_status="failed"),
        ]
        confirmed = _classified(
            "성원에너텍 경영권 매각 결국 무산됐다",
            snippet="협상 결렬로 매각 무산이 공식 확정됐다.",
            stage="딜 무산/후속",
            deal_status="failed",
        )

        for item in uncertain:
            with self.subTest(title=item.item.title):
                self.assertNotIn("status:failed", _event(item)[1])
        self.assertIn("status:failed", _event(confirmed)[1])

    def test_business_transfer_identity_is_stable_across_seller_and_buyer_views(self) -> None:
        pairs = (
            (
                _classified(
                    "현대차그룹 방산 현대로템 일원화…현대위아 특수사업부 연내 이관",
                    metadata={
                        "companies": ["현대위아", "현대로템"],
                        "transaction_party_roles": {
                            "seller": ["현대위아"],
                            "buyer": ["현대로템"],
                            "target": ["특수사업부"],
                        },
                    },
                    control_effect="business_transfer",
                ),
                _classified(
                    "현대로템, 현대위아 방산 특수사업부 인수",
                    metadata={
                        "companies": ["현대로템", "현대위아"],
                        "transaction_party_roles": {
                            "buyer": ["현대로템"],
                            "target": ["현대위아"],
                        },
                    },
                    control_effect="business_transfer",
                ),
                "event:ownership-transfer:현대위아방산특수사업부",
            ),
            (
                _classified(
                    "지란지교에스앤씨, VADA 사업부 에스에스알에 양도",
                    metadata={
                        "companies": ["지란지교에스앤씨", "에스에스알"],
                        "transaction_party_roles": {
                            "seller": ["지란지교에스앤씨"],
                            "buyer": ["에스에스알"],
                            "target": ["VADA 사업부"],
                        },
                    },
                    deal_status="signed",
                    control_effect="business_transfer",
                ),
                _classified(
                    "에스에스알, 지란지교에스앤씨 VADA 사업부 인수",
                    metadata={
                        "companies": ["에스에스알", "지란지교에스앤씨"],
                        "transaction_party_roles": {
                            "buyer": ["에스에스알"],
                            "target": ["지란지교에스앤씨 VADA 사업부"],
                        },
                    },
                    deal_status="signed",
                    control_effect="business_transfer",
                ),
                None,
            ),
        )

        for seller, buyer, expected in pairs:
            with self.subTest(title=seller.item.title):
                seller_id = _event(seller)[0]
                buyer_id = _event(buyer)[0]
                self.assertEqual(seller_id, buyer_id)
                self.assertFalse(seller_id.startswith("event:article:"))
                if expected is not None:
                    self.assertEqual(seller_id, expected)

    def test_named_target_events_do_not_fall_back_to_article_identity(self) -> None:
        sungwon_process = _classified(
            "성원에너텍, 경영권 매각 절차 착수",
            metadata={"companies": ["성원에너텍"]},
        )
        sungwon_failed = _classified(
                "성원에너텍, 경영권 매각 최종 무산",
                stage="딜 무산/후속",
                deal_status="failed",
                metadata={"companies": ["성원에너텍"]},
        )
        wonmount_buyer = _classified(
            "법원, 원마운트 회생계획 인가…리딩자산운용 최종 인수예정자",
            snippet="리딩자산운용이 원마운트 경영권의 최종 인수예정자다.",
            metadata={
                "companies": ["원마운트", "리딩자산운용"],
                "transaction_party_roles": {
                    "buyer": ["리딩자산운용"],
                    "target": ["원마운트"],
                },
            },
        )
        wonmount_seller = _classified(
            "원마운트, 리딩자산운용에 경영권 매각 추진",
            metadata={
                "companies": ["원마운트", "리딩자산운용"],
                "transaction_party_roles": {
                    "seller": ["원마운트"],
                    "buyer": ["리딩자산운용"],
                    "target": ["원마운트"],
                },
            },
        )
        cases = (sungwon_process, sungwon_failed, wonmount_buyer, wonmount_seller)
        for item in cases:
            with self.subTest(title=item.item.title):
                self.assertFalse(_event(item)[0].startswith("event:article:"))
        self.assertEqual(_event(sungwon_process)[0], _event(sungwon_failed)[0])
        self.assertEqual(_event(wonmount_buyer)[0], _event(wonmount_seller)[0])
        self.assertEqual(_event(wonmount_buyer)[0], "event:ownership-transfer:원마운트")

    def test_polluted_sgc_legacy_is_inherited_only_for_exact_aug20_shape(self) -> None:
        sgc = _classified(
            "노앤파트너스, SGC그린파워 소수지분 인수",
            metadata={
                "companies": ["노앤파트너스", "SGC그린파워"],
                "transaction_party_roles": {
                    "buyer": ["노앤파트너스"],
                    "target": ["SGC그린파워"],
                },
            },
            stage="확정 딜/공시",
            event_type="minority_equity",
            deal_status="signed",
            control_effect="non_control",
        )
        event_id, current_facts = _event(sgc)
        legacy_id = "event:alias:kai인수전|acquisition"
        polluted = set(current_facts).union({"party:kai", "party:한화"})
        legacy_observed = set(current_facts).union({"status:contract"})

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            _write_ledger(
                path,
                {
                    legacy_id: _sent_entry(
                        polluted,
                        observed_facts=legacy_observed,
                    )
                },
            )
            display, statuses, _facts = evaluate_event_history(
                [sgc], path, as_of=AS_OF + timedelta(days=1)
            )
            self.assertEqual(display, [])
            self.assertEqual(statuses[event_id], "unchanged")

            legacy = _sent_entry(polluted, observed_facts=legacy_observed)
            legacy["last_sent"] = (AS_OF - timedelta(days=1)).isoformat()
            _write_ledger(path, {legacy_id: legacy})
            display, statuses, _facts = evaluate_event_history(
                [sgc], path, as_of=AS_OF + timedelta(days=1)
            )
            self.assertEqual(display, [event_id])
            self.assertEqual(statuses[event_id], "new")

    def test_sjg_placeholder_legacy_requires_exact_receipt_and_real_parties(self) -> None:
        sjg = _classified(
            "SJG세종 - 주요사항보고서(회사합병결정)",
            snippet="회사합병결정",
            origin="dart",
            metadata={
                "corp_code": "00134510",
                "receipt_no": "20260819000385",
                "companies": ["SJG세종", "에스제이지중앙연구소"],
                "transaction_parties": ["에스제이지중앙연구소"],
                "transaction_party_roles": {
                    "surviving_company": ["SJG세종"],
                    "dissolving_company": ["에스제이지중앙연구소"],
                },
            },
            stage="확정 딜/공시",
            event_type="merger",
            deal_status="signed",
        )
        event_id, facts = _event(sjg)
        self.assertEqual(
            event_id,
            "event:deal:sjg세종|에스제이지중앙연구소|merger",
        )
        legacy_id = "event:deal:sjg세종|거래대상회사|merger"

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            valid = _sent_entry(
                facts,
                family_keys=["dart:receipt:00134510:20260819000385"],
            )
            valid["facts"] = sorted(set(valid["facts"]).union({"party:sjg세종", "party:에스제이지중앙연구소"}))
            _write_ledger(path, {legacy_id: valid})
            display, statuses, _facts = evaluate_event_history(
                [sjg], path, as_of=AS_OF + timedelta(days=1)
            )
            self.assertEqual(display, [])
            self.assertEqual(statuses[event_id], "unchanged")

            invalid = _sent_entry(facts)
            invalid["facts"] = sorted(set(invalid["facts"]).union({"party:sjg세종", "party:에스제이지중앙연구소"}))
            _write_ledger(path, {legacy_id: invalid})
            display, statuses, _facts = evaluate_event_history(
                [sjg], path, as_of=AS_OF + timedelta(days=1)
            )
            self.assertEqual(display, [event_id])
            self.assertEqual(statuses[event_id], "new")

    def test_aug20_hanatour_and_aurora_identity_repairs_do_not_resend(self) -> None:
        cases = (
            (
                _classified(
                    "하나투어, 다시 돌리는 경영권 매각 시계",
                    url="https://example.com/hanatour-corrected",
                    metadata={"companies": ["하나투어"]},
                ),
                "event:ownership-transfer:돌리",
                "03ec3755f83aabecbc25ee1081ad1478bb2c4ecfbbc81fecf953d45bf8173524",
                {"party:하나투어"},
            ),
            (
                _classified(
                    "현대차, 7년 만에 미국 오로라 지분 전량 매각",
                    url="https://example.com/aurora-corrected",
                    snippet="현대차가 보유한 오로라 소수지분 0.6%를 전량 매각했다.",
                    metadata={
                        "companies": ["현대차", "오로라"],
                        "transaction_party_roles": {
                            "seller": ["현대차"],
                            "target": ["오로라"],
                        },
                    },
                    stage="확정 딜/공시",
                    event_type="minority_equity",
                    deal_status="completed",
                    control_effect="non_control",
                ),
                "event:article:8c858affcf3244083ea1f926",
                "4598d98044a2ef8fc27a9d843a3644bacb35c401554ca844d6ed59c85e6280bd",
                set(),
            ),
        )
        for item, legacy_id, url_hash, required in cases:
            with self.subTest(title=item.item.title):
                event_id, facts = _event(item)
                old_facts = set(facts).union(required)
                # Aurora's corrected non-control taxonomy is explicitly
                # inherited by compatibility logic; model the old card without it.
                if "오로라" in item.item.title:
                    old_facts.discard("control:non_control")
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "events.json"
                    _write_ledger(
                        path,
                        {legacy_id: _sent_entry(old_facts, url_hashes=[url_hash])},
                    )
                    display, statuses, _facts = evaluate_event_history(
                        [item], path, as_of=AS_OF + timedelta(days=1)
                    )
                self.assertEqual(display, [])
                self.assertEqual(statuses[event_id], "unchanged")

    def test_invalidated_kdb_fact_is_baseline_only_and_genuine_reuse_is_recorded(self) -> None:
        ordinary = _classified(
            "한투금융, KDB생명 인수 우선협상대상자 선정",
            url="https://example.com/kdb-ordinary",
            metadata={
                "companies": ["한투금융", "KDB생명"],
                "transaction_party_roles": {
                    "buyer": ["한투금융"],
                    "target": ["KDB생명"],
                },
            },
        )
        event_id, ordinary_facts = _event(ordinary)
        self.assertEqual(event_id, "event:alias:kdb생명|acquisition")
        genuine = _classified(
            "한투금융, KDB생명 6000억원에 인수 본계약 체결",
            url="https://example.com/kdb-genuine-6000",
            metadata={
                "companies": ["한투금융", "KDB생명"],
                "transaction_party_roles": {
                    "buyer": ["한투금융"],
                    "target": ["KDB생명"],
                },
            },
            stage="확정 딜/공시",
            deal_status="signed",
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            _write_ledger(
                path,
                {
                    event_id: _sent_entry(
                        set(ordinary_facts).union({"price:6000억원"})
                    )
                },
            )
            display, statuses, _facts = evaluate_event_history(
                [ordinary], path, as_of=AS_OF + timedelta(days=1)
            )
            self.assertEqual(display, [])
            self.assertEqual(statuses[event_id], "unchanged")

            deltas: dict[str, list[str]] = {}
            display, statuses, facts = evaluate_event_history(
                [genuine],
                path,
                as_of=AS_OF + timedelta(days=2),
                fact_deltas=deltas,
            )
            self.assertEqual(statuses[event_id], "updated")
            self.assertIn("price:6000억원", deltas[event_id])

            briefing = Briefing(
                generated_at=AS_OF + timedelta(days=2),
                items=[genuine],
                top_items=[],
                display_event_ids=display,
                event_statuses=statuses,
                event_facts=facts,
                event_fact_deltas=deltas,
                delivered_event_facts={event_id: facts[event_id]},
            )
            record_sent_events(
                briefing,
                path,
                recorded_at=AS_OF + timedelta(days=2),
            )
            stored = json.loads(path.read_text(encoding="utf-8"))
            repeated_display, repeated_statuses, _ = evaluate_event_history(
                [genuine],
                path,
                as_of=AS_OF + timedelta(days=3),
            )

        self.assertIn("price:6000억원", stored["events"][event_id]["facts"])
        self.assertEqual(repeated_display, [])
        self.assertEqual(repeated_statuses[event_id], "unchanged")

    def test_invalidated_old_ihw_amount_can_be_a_genuine_current_round_fact(self) -> None:
        current = _classified(
            "iHW, 120억원 규모 시리즈A 투자 유치 확정",
            url="https://example.com/ihw-genuine-120",
            stage="VC/스타트업 투자",
            event_type="startup_funding",
            deal_status="signed",
            control_effect="non_control",
        )
        event_id, current_facts = _event(current)
        self.assertEqual(event_id, "event:funding:ihw:round:series-a")
        self.assertIn("amount:krw:120억", current_facts)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            _write_ledger(
                path,
                {
                    event_id: _sent_entry(
                        {"amount:krw:120억", "stage:announced"}
                    )
                },
            )
            deltas: dict[str, list[str]] = {}
            display, statuses, facts = evaluate_event_history(
                [current],
                path,
                as_of=AS_OF + timedelta(days=1),
                fact_deltas=deltas,
            )
            self.assertEqual(statuses[event_id], "updated")
            self.assertIn("amount:krw:120억", deltas[event_id])

            record_sent_events(
                Briefing(
                    generated_at=AS_OF + timedelta(days=1),
                    items=[current],
                    top_items=[],
                    display_event_ids=display,
                    event_statuses=statuses,
                    event_facts=facts,
                    event_fact_deltas=deltas,
                    delivered_event_facts={event_id: facts[event_id]},
                ),
                path,
                recorded_at=AS_OF + timedelta(days=1),
            )
            stored = json.loads(path.read_text(encoding="utf-8"))
            repeated_display, repeated_statuses, _ = evaluate_event_history(
                [current],
                path,
                as_of=AS_OF + timedelta(days=2),
            )

        self.assertIn("amount:krw:120억", stored["events"][event_id]["facts"])
        self.assertEqual(repeated_display, [])
        self.assertEqual(repeated_statuses[event_id], "unchanged")


if __name__ == "__main__":
    unittest.main()
