from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import (
    _capital_market_pending_status_facts,
    _capital_market_status_facts,
    _invalidated_sent_facts_for_entry,
    _material_additions,
    evaluate_event_history,
    event_url_hash,
    material_event_facts,
)
from newsclipper.models import NewsItem
from newsclipper.issues import cluster_items
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.renderers import select_telegram_delivery_event_ids


class September14MetadataSemanticsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def classify(self, title, snippet=""):
        return classify_item(NewsItem(
            title=title,
            url="https://example.com/metadata-semantics",
            source="example.com",
            raw_snippet=snippet,
            origin="naver_news",
        ), self.queries)

    def test_year_end_application_is_planned_after_technical_evaluation(self):
        # Exact title and snippet retained in the Sep. 14 collection snapshot.
        item = self.classify(
            "원프레딕트, 기술성평가 통과… 연내 상장예비심사 청구",
            "제조 AI 전문기업 원프레딕트는 코스닥 기술특례상장을 위한 "
            "기술성평가를 통과했다며 연내 코스닥 상장예비심사 청구를 추진한다고 14일 밝혔다.",
        )
        self.assertEqual(item.deal_status, "announced")
        self.assertIn("status:ipo-technical-evaluation-passed", material_event_facts([item]))
        self.assertNotIn("status:ipo-applied", material_event_facts([item]))
        self.assertIn("status:ipo-applied", _capital_market_pending_status_facts(item.item.title))

    def test_recovered_dsk_title_and_coalesced_search_snippets_keep_forfeiture_as_risk(self):
        # All six query hits for the Sep. 14 saved collection, including the
        # duplicate initial/catchup snippet, enter one classifier input.
        title = "디에스케이 인수 잔금 1년째 못 모아... 윤진파트너스, 계약금 157억 몰취 우려"
        snippets = [
            "사모펀드(PEF) 운용사 윤진파트너스의 코스닥 상장사 디에스케이(DSK) 인수가 난항을 겪고 있다. "
            "지난해 계약을 체결한 뒤 자금을 모으지 못해 1년 넘게 잔금 납입을 미뤄왔으나, 이번에는 잔금 납입일 연장 협상도...",
            "IB업계 관계자는 “디에스케이 인수가 장기화하면서 계약 당시보다 매력도가 낮아져 투자자를 유치하기가 쉽지 않을 것으로 보인다”며 "
            "“다만 몰취될 수 있는 계약금 규모가 워낙 커 윤진파트너스 입장에서는 이번...",
            "사모펀드(PEF) 운용사 윤진파트너스의 코스닥 상장사 디에스케이(DSK) 인수가 난항을 겪고 있다. 지난해... "
            "프로톡스주를 통해 해외 시장 공략에 나선다는 계획이다. 다만 프로톡스의 올해 상반기 당기순손익은 54억원...",
            "윤진파트너스는 디에스케이 지분 25.4%를 확보해 새로운 최대주주에 오를 예정이었다. 하지만 디에스케이 인수는 좀처럼 "
            "결론을 짓지 못하고 있다. 인수 자금 절반 이상을 대기로 약속했던 전략적 투자자(SI)가...",
        ]
        rows = [NewsItem(
            title=title,
            url="https://biz.chosun.com/stock/market_trend/2026/09/14/RHGX23RJCNGLTMXH7N7XRQAMTY/",
            source="biz.chosun.com",
            raw_snippet=snippets[index],
            origin="naver_news",
        ) for index in (0, 0, 1, 2, 3, 0)]
        merged, _ = _coalesce_recent_canonical_items(rows)
        self.assertEqual(len(merged), 1)
        self.assertIn("몰취될 수 있는", merged[0].raw_snippet)
        item = classify_item(merged[0], self.queries)
        self.assertEqual(item.stage, "진행 중 딜/매각설")
        self.assertEqual(item.deal_status, "process")
        self.assertIn("stage:ongoing", material_event_facts([item]))
        self.assertNotIn("status:failed", material_event_facts([item]))

    def test_contract_forfeiture_risk_is_not_a_terminal_history_fact(self):
        for outcome in ("몰취 우려", "몰취 가능성", "몰취 위기", "몰취될 수 있어", "계약 해제 위기", "계약 파기 가능성"):
            with self.subTest(outcome=outcome):
                item = self.classify(f"윤진파트너스, 디에스케이 인수 {outcome}", "지난해 계약을 체결했다.")
                self.assertEqual(item.stage, "진행 중 딜/매각설")
                self.assertEqual(item.deal_status, "process")
                self.assertNotIn("status:failed", material_event_facts([item]))
                # A stale legacy stage cannot turn a hypothetical current
                # headline into a terminal fact using historical snippets.
                item.stage = "딜 무산/후속"
                item.item.raw_snippet += " 과거 인수 계약 해제 확정."
                self.assertNotIn("status:failed", material_event_facts([item]))

    def test_actual_contract_termination_and_forfeiture_still_fail(self):
        for outcome in ("계약 해제 확정", "계약 파기 결정", "계약금 157억 몰취 확정", "계약금 반환 불가 결정", "계약 해제·몰취 확정"):
            with self.subTest(outcome=outcome):
                item = self.classify(f"윤진파트너스, 디에스케이 인수 {outcome}")
                self.assertEqual(item.stage, "딜 무산/후속")
                self.assertEqual(item.deal_status, "failed")
                self.assertIn("status:failed", material_event_facts([item]))

    def test_skstoa_reapplication_survives_prior_withdrawal_in_coalesced_snippets(self):
        title = "라포랩스, SK스토아 인수 재신청...자금 전액 자기자본"
        snippets = [
            "라포랩스는 지난해 12월 데이터홈쇼핑 업체 SK스토아 인수 계약을 체결하고 올해 1월 변경승인을 신청했지만, "
            "세 차례 보완 절차와 전문가 심사위원회 심사를 거친 뒤 지난 7월 신청을 자진 취하했다. 당시 심사에서는...",
            "당시 심사에서는 비교적 규모가 작은 스타트업이 대기업 계열 홈쇼핑사를 인수하는 데 따른 재무적 안정성과 "
            "사업 지속 가능성이 주요 쟁점으로 부각됐다. 특히 인수자금 조달 능력과 최다액출자자로서 SK스토아의...",
        ]
        rows = [NewsItem(
            title=title,
            url="https://www.straightnews.co.kr/news/articleView.html?idxno=311037",
            source="straightnews.co.kr",
            raw_snippet=snippets[index],
            origin="naver_news",
        ) for index in (0, 1, 0)]
        merged, _ = _coalesce_recent_canonical_items(rows)
        self.assertEqual(len(merged), 1)
        self.assertIn("취하했다", merged[0].raw_snippet)
        item = classify_item(merged[0], self.queries)
        self.assertEqual(item.stage, "진행 중 딜/매각설")
        self.assertEqual(item.deal_status, "process")
        self.assertNotIn("status:failed", material_event_facts([item]))

    def test_restart_itself_can_still_fail(self):
        for action in ("재신청", "재추진", "재시동"):
            for outcome in ("무산", "자진 취하", "철회 결정"):
                with self.subTest(action=action, outcome=outcome):
                    item = self.classify(f"라포랩스, SK스토아 인수 {action} {outcome}")
                    self.assertEqual(item.stage, "딜 무산/후속")
                    self.assertEqual(item.deal_status, "failed")
            item = self.classify(f"라포랩스, 과거 인수 무산 후 SK스토아 인수 {action}", "지난해 신청을 자진 취하했다.")
            self.assertEqual(item.deal_status, "process")

    def test_process_supplements_keep_current_proof_and_reject_old_or_pending_claims(self):
        restart_title = "라포랩스, SK스토아 인수 재신청…자금 전액 자기자본"
        risk_title = "디에스케이 인수 잔금 1년째 못 모아…윤진파트너스, 계약금 157억 몰취 우려"
        cases = (
            ("[이슈+] SK스토아 인수 재시동 건 라포랩스", "라포랩스는 SK스토아 인수 주식매매계약(SPA)을 새롭게 체결했다.", "status:contract", True),
            (restart_title, "라포랩스는 SK스토아 인수 계약을 재체결했다.", "status:contract", True),
            (restart_title, "라포랩스는 이번 재신청을 앞두고 SK텔레콤과 거래구조를 다시 조정하고 새로운 주식매매계약(SPA)을 체결했다.", "status:contract", True),
            (restart_title, "라포랩스는 지난해 SK스토아 인수 계약을 재체결했다.", "status:contract", False),
            (restart_title, "라포랩스는 SK스토아 인수 계약을 재체결할 예정이다.", "status:contract", False),
            (restart_title, "라포랩스는 SK스토아 인수 계약을 재체결했다는 보도를 부인했다.", "status:contract", False),
            (restart_title, "한화는 미래테크 인수 계약을 재체결했다.", "status:contract", False),
            (risk_title, "윤진파트너스의 디에스케이 인수 거래 일정이 연기됐다.", "status:process-delayed", True),
            (risk_title, "지난해 윤진파트너스의 디에스케이 인수 거래 일정이 연기됐다.", "status:process-delayed", False),
            (risk_title, "윤진파트너스의 디에스케이 인수 거래 일정이 연기될 수 있다.", "status:process-delayed", False),
            (risk_title, "한화의 미래테크 인수 거래 일정이 연기됐다.", "status:process-delayed", False),
        )
        for title, snippet, fact, expected in cases:
            with self.subTest(snippet=snippet):
                item = self.classify(title, snippet)
                self.assertEqual(item.deal_status, "process")
                self.assertEqual(fact in material_event_facts([item]), expected)
                self.assertNotIn("status:failed", material_event_facts([item]))

    def test_restarted_cluster_retains_only_current_renewed_contract(self):
        latest = self.classify("라포랩스, SK스토아 인수 재신청…자금 전액 자기자본")
        renewed = self.classify(
            "라포랩스, SK스토아 인수 재추진…SKT와 거래구조 조정",
            "앞서 라포랩스는 SK텔레콤과 거래 구조를 조정하고 주식매매계약(SPA)을 새로 체결했다.",
        )
        renewed.item.url = "https://example.com/skstoa-renewed-contract"
        facts = material_event_facts([latest, renewed])
        self.assertIn("status:process-restart", facts)
        self.assertIn("status:contract", facts)
        self.assertNotIn("status:failed", facts)
        old = self.classify(
            "라포랩스, SK스토아 인수 재추진…SKT와 거래구조 조정",
            "라포랩스는 지난해 SK텔레콤과 주식매매계약(SPA)을 새로 체결했다.",
        )
        self.assertNotIn("status:contract", material_event_facts([latest, old]))
        for item in (latest, renewed):
            item.item.published_at = datetime(2026, 9, 13, tzinfo=timezone.utc)
        for outcome, terminal_fact in (("인수 계약 해제 확정", "status:failed"), ("인수 완료", "status:completed")):
            with self.subTest(outcome=outcome):
                terminal = self.classify(f"라포랩스, SK스토아 {outcome}")
                terminal.item.url = "https://example.com/skstoa-later-terminal"
                terminal.item.published_at = datetime(2026, 9, 14, tzinfo=timezone.utc)
                terminal_facts = material_event_facts([latest, renewed, terminal])
                self.assertIn(terminal_fact, terminal_facts)
                self.assertNotIn("stage:ongoing", terminal_facts)
                if terminal_fact == "status:failed":
                    self.assertNotIn("status:contract", terminal_facts)

    def test_technical_evaluation_plans_and_denials_are_not_achievements(self):
        fact = "status:ipo-technical-evaluation-passed"
        for suffix in ("예정", "목표", "전망", "부인", "했다는 보도 부인", "하지 않았다"):
            title = f"원프레딕트, 기술성평가 통과 {suffix}"
            with self.subTest(title=title):
                self.assertNotIn(fact, _capital_market_status_facts(title))
                self.assertNotIn(fact, material_event_facts([self.classify(title)]))
        self.assertIn(fact, _capital_market_status_facts("원프레딕트, 기술성평가 통과…연내 상장예비심사 청구"))
        self.assertNotIn("status:ipo-approved", _capital_market_status_facts("원프레딕트, 기술성평가 통과"))

    def test_later_ipo_stage_cannot_regress_to_new_technical_evaluation(self):
        evaluation = "status:ipo-technical-evaluation-passed"
        for later in ("status:ipo-applied", "status:ipo-approved", "status:ipo-listed"):
            with self.subTest(later=later):
                self.assertEqual(_material_additions({evaluation}, {later}), set())
                self.assertEqual(_material_additions({later}, {evaluation}), {later})

    def test_achieved_technical_evaluation_ranks_before_fundraising_plan(self):
        titles = (
            "원프레딕트, 기술성평가 통과… 연내 상장예비심사 청구",
            "어코드엔터, 20억 프리 A 투자 유치",
            "엑티브온 코스닥 상장예비심사 신청",
            "오브로, 150억 규모 투자유치 추진",
        )
        items = [self.classify(title) for title in titles]
        for index, item in enumerate(items):
            item.item.url = f"https://example.com/technical-evaluation-cap/{index}"
            item.geography = "domestic"
        clusters = cluster_items(items)
        selected = select_telegram_delivery_event_ids(clusters)
        self.assertEqual(len(selected), 4)
        self.assertIn("event:capital-market:원프레딕트:ipo", selected)
        planned = next(event_id for event_id in selected if "오브로" in event_id)
        self.assertLess(selected.index("event:capital-market:원프레딕트:ipo"), selected.index(planned))

    def test_relative_deadlines_do_not_override_explicit_completed_application(self):
        for deadline in ("연내", "월내", "분기 내", "내달"):
            with self.subTest(deadline=deadline):
                title = f"미래테크, 기술성평가 통과…{deadline} 상장예비심사 청구"
                self.assertNotIn("status:ipo-applied", _capital_market_status_facts(title))
                completed = f"미래테크, {deadline} 상장을 위해 상장예비심사 청구했다"
                self.assertIn("status:ipo-applied", _capital_market_status_facts(completed))
                self.assertNotEqual(self.classify(completed).deal_status, "review")

    def test_old_preferred_bidder_selection_is_not_current_stage(self):
        item = self.classify(
            "[이슈+] SK스토아 인수 재시동 건 라포랩스",
            "라포랩스는 지난해 11월 우선협상자 선정 당시 융통 가능한 현금 650억원에 "
            "벤처캐피털(VC) 투자유치 및 증권사·사모펀드(PEF) 등을 통한 인수금융으로 "
            "자금을 마련한다고 밝힌 바 있다. 라포랩스는 주식매매계약(SPA)을 새롭게 체결했다.",
        )
        self.assertNotIn("우선협상대상자 선정", item.tags)
        self.assertNotIn("status:preferred-bidder", material_event_facts([item]))
        self.assertNotEqual(item.sector, "금융/핀테크")

    def test_current_selection_remains_current_despite_historical_background(self):
        item = self.classify(
            "라포랩스, SK스토아 인수 우선협상대상자 선정",
            "지난해 매각은 무산됐다. 이번에 라포랩스가 우선협상대상자로 선정됐다.",
        )
        self.assertIn("우선협상대상자 선정", item.tags)
        self.assertIn("status:preferred-bidder", material_event_facts([item]))

    def test_tactical_card_does_not_outrank_drug_development_evidence(self):
        item = self.classify(
            "메드팩토 매각 장기전…‘백토서팁·MP010’ 반전 카드 될까",
            "의약품 유통 기업 테라젠이텍스가 신약 개발 자회사 메드팩토 매각을 추진한다.",
        )
        self.assertEqual(item.sector, "바이오/헬스케어")
        self.assertNotIn("카드", item.tags)
        no_industry = self.classify("미래컴퍼니 매각 장기전…반전 카드 될까")
        self.assertEqual(no_industry.sector, "기타")

    def test_reporting_diagnosis_is_not_medical_sector_evidence(self):
        item = self.classify(
            '머스트운용, 리얼티파인에 "지분 매각 시 전체 주주 동일 가액 보장" 요구',
            '사모펀드(PEF)"라는 데 있다고 진단했다. 그 근거로 리얼티파인이 '
            '잠재 투자자들에게 배포한 투자설명서를 제시했다.',
        )
        self.assertNotEqual(item.sector, "바이오/헬스케어")
        self.assertNotIn("진단", item.tags)
        diagnostic = self.classify("한빛기업, 체외 진단키트 개발사 인수 계약 체결")
        self.assertEqual(diagnostic.sector, "바이오/헬스케어")

    def test_financing_advisers_do_not_set_industry_but_card_business_does(self):
        item = self.classify(
            "라포랩스의 SK스토아 인수 재추진",
            "라포랩스는 인수자금 전액을 자기자본으로 조달한다. "
            "증권사·사모펀드 등을 통해 자금을 마련한다고 밝힌 바 있다. "
            "라포랩스는 지난해 융통 가능한 현금 650억원에 벤처캐피털 투자유치 및 증권사·사모펀드...",
        )
        self.assertEqual(item.sector, "기타")
        card_business = self.classify("한빛은행, 신용카드 업체 인수 계약 체결")
        self.assertEqual(card_business.sector, "금융/핀테크")
        unknown_target = self.classify(
            "맥쿼리PE, 가비아 공개매수 기한 임박",
            "맥쿼리자산운용은 가비아 공개매수를 진행한다.",
        )
        self.assertEqual(unknown_target.sector, "기타")

    def test_known_party_alias_is_not_a_material_change(self):
        self.assertEqual(_material_additions(
            {"party:맥쿼리pe", "status:tender-offer"},
            {"party:맥쿼리", "status:tender-offer"},
        ), set())
        self.assertEqual(_material_additions(
            {"party:맥쿼리", "status:tender-offer"},
            {"party:맥쿼리pe", "status:tender-offer"},
        ), set())
        self.assertEqual(_material_additions(
            {"party:sk증권", "status:tender-offer"},
            {"party:sk", "status:tender-offer"},
        ), {"party:sk증권"})
        self.assertEqual(_material_additions(
            {"party:mbk파트너스", "status:tender-offer", "price:5000억원"},
            {"party:mbk", "status:tender-offer", "price:4000억원"},
        ), {"price:5000억원"})

    def test_verified_bad_application_baseline_cannot_hide_the_real_application(self):
        event_id = "event:capital-market:원프레딕트:ipo"
        sent_at = "2026-09-14T10:42:38.283263+09:00"
        entry = {
            "first_seen": sent_at,
            "last_seen": sent_at,
            "last_sent": sent_at,
            "facts": ["status:ipo-applied"],
            "observed_facts": ["status:ipo-applied"],
            "facts_schema_version": 4,
            "observed_url_hashes": [event_url_hash(
                "https://www.digitaltoday.co.kr/news/articleView.html?idxno=700262"
            )],
        }
        self.assertEqual(_invalidated_sent_facts_for_entry(event_id, entry), {"status:ipo-applied"})
        actual = self.classify("원프레딕트, 코스닥 상장예비심사 청구했다")
        as_of = datetime(2026, 9, 15, 8, 10, tzinfo=timezone(timedelta(hours=9)))
        actual.item.published_at = as_of
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "events.json"
            ledger.write_text(json.dumps({"version": 1, "events": {event_id: entry}}), encoding="utf-8")
            before = ledger.read_bytes()
            display, statuses, _facts = evaluate_event_history([actual], ledger, as_of=as_of)
            self.assertIn(event_id, display)
            self.assertEqual(statuses[event_id], "updated")
            self.assertEqual(ledger.read_bytes(), before)
            # A later genuine delivery is a valid baseline again, even on the
            # same date. The repair applies only to the verified send instant.
            entry["last_sent"] = "2026-09-14T11:00:00+09:00"
            self.assertEqual(_invalidated_sent_facts_for_entry(event_id, entry), set())
            ledger.write_text(json.dumps({"version": 1, "events": {event_id: entry}}), encoding="utf-8")
            self.assertNotIn(event_id, evaluate_event_history([actual], ledger, as_of=as_of)[0])
            entry["last_sent"] = sent_at
            entry["observed_url_hashes"] = []
            self.assertEqual(_invalidated_sent_facts_for_entry(event_id, entry), set())


if __name__ == "__main__":
    unittest.main()
