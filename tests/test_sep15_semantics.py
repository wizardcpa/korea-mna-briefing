from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import permutations
import json
from pathlib import Path
import unittest

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import material_event_facts
from newsclipper.issues import cluster_items
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.renderers import (
    _cluster_transaction_amount,
    _telegram_delivered_facts,
    _transaction_amount,
    _telegram_material_update_extra,
    _telegram_filing_label,
)
from newsclipper.taxonomy import contract_failure_state


class September15SemanticsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def news(self, title, snippet="", index=0, source="example.com"):
        return NewsItem(
            title=title, raw_snippet=snippet, source=source,
            url=f"https://{source}/article/{index}", origin="naver_news",
            published_at=datetime(2026, 9, 14, 10, tzinfo=timezone(timedelta(hours=9))) + timedelta(hours=index),
        )

    def classify(self, title, snippet="", index=0, **kwargs):
        return classify_item(self.news(title, snippet, index, **kwargs), self.queries)

    def test_same_url_background_and_demand_do_not_override_current_contract(self):
        title = "SK스토아 인수 조건 손본 '퀸잇' 라포랩스 … 이번엔 품을까"
        snippets = [
            "기존 심사에서 제기된 의견을 반영해 SK텔레콤과 주식매매계약(SPA)을 새로 체결했다. "
            "라포랩스는 지난해 12월 SK스토아 인수 계약을 맺고 올해 1월 변경승인을 신청했다.",
            "이번 재신청에서는 지분 전량을 인수하려던 기존 계획을 수정했다. "
            "승인 절차가 완료되면 라포랩스가 경영권을 넘겨받되 SK텔레콤은 일부 지분을 보유한 주주로 남는다. "
            "구체적인 지분율과 거래금액은 공개하지 않았다.",
            "앞서 노동조합 SK스토아지부는 라포랩스의 재정능력을 문제 삼으며 "
            "매각 계약 파기와 재계약 중단을 요구했다. "
            "지난 12월 기존 계약은 SK스토아를 1100억원에 인수하는 구조였다.",
        ]
        for order in permutations(snippets):
            rows = [self.news(title, snippet) for snippet in order]
            merged, _ = _coalesce_recent_canonical_items(rows)
            item = classify_item(merged[0], self.queries)
            facts = material_event_facts([item])
            self.assertEqual(item.deal_status, "process")
            self.assertIn("status:contract", facts)
            self.assertNotIn("status:failed", facts)
            self.assertNotIn("status:completed", facts)
            self.assertFalse(any(fact.startswith("price:") for fact in facts))
            self.assertNotIn("요구했다", item.item.metadata["event_evidence_snippet"])

    def test_restart_articles_share_current_evidence_independent_of_order_and_names(self):
        for target, buyer in (("SK스토아", "라포랩스"), ("미래리빙", "한빛그룹")):
            titles = [f"{buyer}, {target} 인수 재도전", f"{target} 인수 재신청한 {buyer}…연내 성사될까"]
            old = self.classify(f"{buyer}, {target} 인수 계약 파기 결정", index=0)
            current = [self.classify(title, f"{buyer}는 {target} 인수 계약을 새롭게 체결했다.", index=i+1)
                       for i, title in enumerate(titles)]
            for order in permutations([old, *current]):
                facts = material_event_facts(list(order))
                self.assertIn("status:process-restart", facts)
                self.assertIn("status:contract", facts)
                self.assertNotIn("status:failed", facts)

    def test_requested_loss_is_not_an_actual_loss_but_decisions_survive(self):
        for ending in ("요구했다", "촉구했다", "요청했다", "해야 한다고 주장했다"):
            title = f"노조, 한빛그룹의 미래리빙 매각 계약 파기와 재계약 중단을 {ending}"
            item = self.classify(title)
            self.assertNotEqual(contract_failure_state(title), "failed")
            self.assertNotIn("status:failed", material_event_facts([item]))
        for title in (
            "한빛그룹, 미래리빙 인수 계약 파기 결정",
            "한빛그룹, 미래리빙 인수 재도전 끝에 계약 해제 통보",
            "한빛그룹, 미래리빙 인수 재신청 철회 결정",
            "한빛그룹, 미래리빙 인수 계약 취소설은 부인했지만 계약 취소 결정",
        ):
            item = self.classify(title)
            self.assertEqual(item.deal_status, "failed", title)
            self.assertIn("status:failed", material_event_facts([item]), title)

    def test_old_price_and_conditional_control_are_not_current_transaction_terms(self):
        item = self.classify(
            "한빛그룹, 미래리빙 인수 재도전…기존 주주 지분 유지",
            "기존 계약에서는 미래리빙 지분 100%를 약 1100억원에 인수하는 구조였지만, "
            "이번에는 승인이 완료되면 한빛그룹이 경영권을 확보한다. "
            "이번 거래금액은 공개하지 않았다.",
        )
        facts = material_event_facts([item])
        self.assertFalse(any(fact.startswith("price:") for fact in facts))
        self.assertNotIn("status:completed", facts)
        self.assertEqual(_transaction_amount(item), "")
        actual = self.classify("한빛그룹, 미래리빙 1100억원 인수 계약 체결")
        self.assertTrue(any(fact.startswith("price:") for fact in material_event_facts([actual])))

    def test_old_preferred_bidder_date_does_not_create_a_new_selection(self):
        for period in ("지난 6월", "지난해", "당시"):
            item = self.classify(
                "한화생명, 애큐온캐피탈 인수 협상 계속",
                f"한화생명은 {period} 애큐온캐피탈 인수 우선협상대상자로 선정된 뒤 현재 협상 중이다.",
            )
            self.assertNotIn("우선협상대상자 선정", item.tags)
            self.assertNotIn("status:preferred-bidder", material_event_facts([item]))
        current = self.classify("한화생명, 애큐온캐피탈 인수 우선협상대상자 선정", "지난 6월에는 다른 인수자를 물색했다.")
        self.assertIn("status:preferred-bidder", material_event_facts([current]))

    def test_background_transaction_financial_analysis_is_not_a_new_deal(self):
        item = self.classify(
            "'애큐온 패키지 인수' 한화생명, '아픈손가락' 저축은행 골머리",
            "한화생명은 지난 6월 애큐온캐피탈 인수 우선협상대상자로 선정된 뒤 "
            "현재 애큐온캐피탈 인수를 추진하고 있다. 저축은행의 실적 부진이 부담이다.",
        )
        self.assertEqual(item.story_role, "analysis")
        self.assertFalse(is_relevant(item.item, item))
        self.assertNotIn("status:preferred-bidder", material_event_facts([item]))

    def test_funding_services_are_not_receipts_even_with_targets_and_past_rounds(self):
        for title in (
            "부산 딥테크·AX 스타트업 키운다…시리즈벤처스, 투자유치 '집중 코칭'",
            "시리즈벤처스, 스타트업 투자유치 역량 강화 캠프",
            "새빛벤처스, 100억원 투자유치 목표 코칭",
        ):
            item = self.classify(title, "지난해 참가 기업은 30억원 투자를 유치했다. 이번 캠프는 창업기업의 투자유치 경쟁력을 높이기 위해 마련됐다.")
            self.assertFalse(is_relevant(item.item, item), title)
            self.assertNotEqual(item.event_type, "startup_funding", title)
        for title in (
            "미래테크, 새빛벤처스로부터 투자 유치…금액 비공개",
            "AI 코칭 교육기업 코치랩, 새빛벤처스로부터 10억원 투자 유치",
        ):
            item = self.classify(title, "스타트업이 신규 투자를 유치했다.")
            self.assertEqual(item.event_type, "startup_funding", title)
            self.assertTrue(is_relevant(item.item, item), title)

    def test_publication_amount_omission_applies_to_card_and_receipt(self):
        item = self.classify("한빛그룹, 미래리빙 인수 계약 체결", "한빛그룹의 미래리빙 인수 거래금액은 1100억원이다.")
        item.item.metadata["_publication_amount"] = "omit"
        cluster = cluster_items([item])[0]
        self.assertEqual(_cluster_transaction_amount(cluster, item), "")
        self.assertFalse(any(fact.startswith(("price:", "amount:")) for fact in _telegram_delivered_facts(cluster)))
        self.assertIn("status:contract", _telegram_delivered_facts(cluster))

    def test_audit_findings_and_cancellation_challenges_do_not_change_deal_status(self):
        for title in (
            '감사원 “YTN 통매각, 이동관 부당 개입”… 범여권 “매각 취소를”',
            '유진ENT "감사 결과, YTN 인수 승인취소 근거 안돼"',
            '방미통위, YTN 최대주주 승인 취소 논의…"감사원서 새로운 사실 확인"',
            '최민희 "YTN 매각승인 취소, 언제까지 숙의?"',
            '감사원, YTN 매각개입 확인, 수사참고자료 송부',
        ):
            item = self.classify(title, "지난해 YTN 인수 승인 이후 매각 절차를 감사했다.")
            facts = material_event_facts([item])
            self.assertEqual(item.story_role, "reaction", title)
            self.assertNotIn("status:failed", facts, title)
            self.assertNotIn("status:regulatory-approved", facts, title)
            self.assertNotIn("party:감사원", facts, title)
        actual = self.classify("방미통위, YTN 매각 승인 취소 결정")
        self.assertIn("status:failed", material_event_facts([actual]))

    def test_amount_omission_cannot_return_through_supporting_titles(self):
        primary = self.classify("한빛그룹, 미래리빙 매각 절차 진행")
        priced = self.classify("한빛그룹, 미래리빙 4600억원 인수 본계약 체결", index=1)
        neutral = self.classify("한빛그룹, 미래리빙 인수 본계약 체결", index=2)
        for item in (primary, priced, neutral):
            item.item.metadata["_publication_amount"] = "omit"
        selected = _telegram_material_update_extra(primary, [priced, neutral], {"status:contract", "price:4600억원"})
        self.assertIs(selected, neutral)
        self.assertIsNone(_telegram_material_update_extra(primary, [priced], {"status:contract", "price:4600억원"}))
        filing = self.classify("미래리빙 - 거래계약 4600억원 변경 안내")
        filing.item.origin = "dart"
        filing.item.metadata["_publication_amount"] = "omit"
        self.assertEqual(_telegram_filing_label(filing), "거래 관련 공시")

    def test_budget_outlook_without_a_target_is_not_a_deal(self):
        for title in (
            "M&A에 쓴다고 했던 935억 파킹통장에… 백종원 더본코리아, 연내 인수전 나설까",
            "미래그룹, 인수 예산 500억 쌓였지만…올해 인수전 나서나",
        ):
            item = self.classify(title)
            self.assertEqual(item.story_role, "analysis", title)
            self.assertFalse(is_relevant(item.item, item), title)
            self.assertFalse(any(fact.startswith(("status:contract", "status:completed", "status:failed", "price:", "party:")) for fact in material_event_facts([item])), title)
        for title in (
            "HMM 인수 재도전 채비 나서는 동원…업계 반응 싸늘",
            "인수 실탄 확보한 동원, HMM 인수전 나설까",
        ):
            item = self.classify(title)
            self.assertNotEqual(item.story_role, "analysis", title)
            self.assertTrue(is_relevant(item.item, item), title)

    def test_multi_company_valuation_comparison_is_not_a_single_deal(self):
        item = self.classify(
            "버거킹, 맘스터치 희망 매각가 1조? 사모펀드와 버거 '불편한 함수'",
            "어피니티는 버거킹 운영사 BKR 지분 100% 매각을 재추진하고 있다.",
        )
        self.assertEqual(item.story_role, "analysis")
        self.assertEqual(item.event_type, "market_insight")
        self.assertEqual(material_event_facts([item]), {"status:observed"})
        actual = self.classify("어피니티, 버거킹 매각 본격화…10월 중순 예비입찰")
        self.assertEqual(actual.event_type, "mna")
        self.assertTrue(is_relevant(actual.item, actual))

    def test_collector_truncated_budget_outlook_is_not_a_deal(self):
        data = json.loads((Path(__file__).parent / "fixtures/sep15_theborn_collector.json").read_text(encoding="utf8"))
        rows = [NewsItem(**{**row, "published_at": datetime.fromisoformat(row["published_at"])}) for row in data["items"]]
        self.assertTrue(rows)
        for order in (rows, list(reversed(rows))):
            canonical, _ = _coalesce_recent_canonical_items(order)
            for news in canonical:
                self.assertTrue(news.title.endswith("..."))
                item = classify_item(news, self.queries)
                self.assertEqual(item.story_role, "analysis")
                self.assertFalse(is_relevant(news, item))

    def test_only_current_named_consortium_joining_is_a_visible_party_update(self):
        primary = self.classify("위메이드, 최대주주 변경 절차 진행")
        joined = self.classify("킹넷, 위메이드 인수전 공식 합류 '어제의 적이 우군으로'", index=1)
        self.assertIn("party:킹넷", material_event_facts([joined]))
        self.assertIs(_telegram_material_update_extra(primary, [joined], {"party:킹넷"}), joined)
        cluster = cluster_items([primary, joined])[0]
        self.assertIn("party:킹넷", _telegram_delivered_facts(cluster, {"party:킹넷"}))
        for title in (
            "킹넷, 위메이드 인수 컨소시엄 참여 예정",
            "킹넷, 위메이드 인수 컨소시엄 참여 불참 결정",
            "킹넷, 위메이드 인수 컨소시엄에 지난 6월 합류",
            "킹넷, 위메이드 인수 컨소시엄에 합류했던 당시 회고",
            "킹넷, 위메이드 인수 컨소시엄 합류설 부인",
        ):
            item = self.classify(title)
            self.assertNotIn("party:킹넷", material_event_facts([item]), title)
            self.assertIsNone(_telegram_material_update_extra(primary, [item], {"party:킹넷"}), title)

    def test_unrelated_future_closing_does_not_erase_current_completion(self):
        item = self.classify(
            "한빛그룹, 미래리빙 인수 완료",
            "별도 거래인 우리금융의 새빛은행 인수는 오는 10월 30일까지 거래 종결을 위한 절차를 진행한다.",
        )
        self.assertEqual(item.deal_status, "completed")
        self.assertIn("status:completed", material_event_facts([item]))

    def test_future_calendar_closing_is_not_a_completed_transaction(self):
        for title, snippet in (
            ('위메이드 경영권 매각...컨소시엄 "10월 30일 거래 종결 ...', ""),
            ("위메이드 경영권 매각…거래 종결", "위메이드 인수는 다음달 30일까지 거래 종결을 위한 제반 절차를 진행하고 있다. 인수가 완료되면 최대주주가 된다."),
        ):
            item = self.classify(title, snippet)
            self.assertEqual(item.deal_status, "process")
            self.assertNotIn("status:completed", material_event_facts([item]))
            cluster = cluster_items([item])[0]
            self.assertNotIn("status:completed", _telegram_delivered_facts(cluster))
        actual = self.classify("위메이드 경영권 매각…9월 10일 거래 종결")
        self.assertEqual(actual.deal_status, "completed")
        self.assertIn("status:completed", material_event_facts([actual]))

    def test_current_signing_and_restart_survive_a_future_closing(self):
        cases = (
            ("위메이드 매각 본계약 체결, 10월 30일 거래 종결", ""),
            ('위메이드 경영권 매각...컨소시엄 "10월 30일 거래 종결 ...',
             '위메이드 주식양수도계약(SPA)을 체결했다”며 “다음달 30일까지 잔금 지급 및 당국 승인 등 거래 종결을 위한 제반 절차를 진행하고 있다”고 밝혔다.'),
            ("위메이드 인수 재신청…10월 30일 거래 종결",
             "위메이드 인수 본계약을 새로 체결했다. 위메이드 인수가 완료되면 최대주주가 된다."),
        )
        for title, snippet in cases:
            item = self.classify(title, snippet)
            facts = material_event_facts([item])
            self.assertEqual(item.deal_status, "signed", title)
            self.assertIn("status:contract", facts, title)
            self.assertNotIn("status:completed", facts, title)
            if "재신청" in title:
                self.assertIn("status:process-restart", facts)
        future_contract = self.classify("위메이드 인수 재신청…10월 30일 거래 종결", "위메이드 인수 본계약을 새로 체결할 예정이다.")
        self.assertNotIn("status:contract", material_event_facts([future_contract]))


if __name__ == "__main__":
    unittest.main()
