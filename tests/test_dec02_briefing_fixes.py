"""December 2 briefing fixes. Headlines, snippets and DART tables are from the
12/02 collection (run 46767159144) and the DART filings it referenced."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.company_extractor import snippet_declared_korean_parties
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_dart_transaction_detail, in_kind_distribution
from newsclipper.editorial_updates import supervision_topic
from newsclipper.event_history import _matching_previous_entries, history_event_id, material_event_facts
from newsclipper.issues import funding_amount_review
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import _ACQUIRER_FUNDING_COMMENTARY_RE
from newsclipper.renderers import (
    FilingPresentationBundle, _filing_presentation_groups, _is_low_value_dart_cluster,
    _telegram_best_fit_geography, _telegram_cluster_related_companies, filter_telegram_delivery_clusters,
)
from newsclipper.taxonomy import infer_control_effect

KST = timezone(timedelta(hours=9))
DAY = datetime(2026, 12, 1, 18, tzinfo=KST)


class December2BriefingFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet="", index=0, origin="naver_news", metadata=None, url=None):
        return classify_item(NewsItem(title, url or f"https://pub{index}.example/{index}", f"pub{index}.example",
                                      DAY - timedelta(hours=index), snippet, origin, metadata or {}), self.queries)

    def ids(self, rows):
        return [history_event_id(cluster) for cluster in run_daily_preflight(rows).clusters]

    # 1. Deal identity.

    def test_cause_and_category_words_never_key_a_sale(self):
        cases = [
            ("[더벨][코스닥 상장사 매물 분석] 케이쓰리아이, 주가 부진에 매각 무산",
             "인수인 측이 잔금 지급 일정을 소화하지 못하면서 구주 양수도 계약이 해제됐다.", "event:ownership-transfer:케이쓰리아이"),
            ("LG생건, 2100억 투입한 해태htb 결국 매각…수익구조 재편 방향에 쏠리는 관심",
             "LG생활건강이 해태htb 인수 이후 15년간 총 2100억원을 출자했다.", "event:ownership-transfer:해태htb"),
        ]
        for title, snippet, expected in cases:
            with self.subTest(title=title):
                row = self.row(title, snippet)
                self.assertTrue(is_relevant(row.item, row))
                self.assertEqual(self.ids([row]), [expected])
        homeplus = self.row("홈플러스 인수 제안 1조원대…폐점 점포도 매각 대상 편입 검토")
        self.assertNotIn("점포도", " ".join(homeplus.item.metadata.get("companies", [])))
        policy = self.row("가상자산거래소 지분 20% 제한 추진…매각 부담 커지고 M&A 위축 우려")
        self.assertNotIn("가상자산거래소", policy.item.metadata.get("companies", []))
        # "2100억 투입한" is what the seller put in, not the sale price.
        self.assertFalse(any(fact.startswith("price:") for fact in material_event_facts(
            run_daily_preflight([self.row(cases[1][0], cases[1][1])]).clusters[0])))

    def test_short_securities_names_and_tail_clauses_stay_on_one_deal(self):
        short = self.row("유진증권, 다올증권 인수 계약···3002억원 규모",
                         "유진투자증권이 다올투자증권 경영권 지분을 3002억원에 인수하는 계약을 체결했다.")
        tail = self.row("유진투자증권, 다올투자증권 인수 결정…우리금융 주식 처분 여부 주목",
                        "유진투자증권은 1일 이사회를 열고 다올투자증권 인수를 결정했다.", index=1)
        embrace = self.row("다올 품는 유진증권, 3002억원에 인수 추진", "", index=2)
        self.assertNotIn("event:ownership-transfer:우리금융", self.ids([tail]))
        self.assertEqual(set(embrace.item.metadata["companies"]), {"유진증권", "다올"})
        self.assertEqual(self.ids([embrace]), ["event:ownership-transfer:다올투자증권"])
        self.assertEqual(self.ids([short]), ["event:deal:다올투자증권|유진투자증권|acquisition"])
        # Half the shares with a planned merger is a takeover.
        self.assertEqual(infer_control_effect("유진투자증권, 다올투자증권 지분 50% 인수…2년 내 합병 추진"), "control_transfer")
        self.assertEqual(infer_control_effect("에이치투, 비스타랩 지분 50% 인수…성장 투자"), "non_control")

    def test_three_party_merger_and_person_sellers_match_the_delivered_deal(self):
        now = datetime(2026, 12, 2, 8, tzinfo=KST)
        events = {
            "event:deal:에어부산|에어서울|merger": {
                "facts": ["party:에어부산", "party:에어서울", "party:진에어"], "last_sent": "2026-11-17T08:19:58+09:00",
                "last_seen": "2026-11-17T08:19:58+09:00"},
            "event:deal:이재영외3인|케이쓰리아이|acquisition": {
                "facts": ["party:케이쓰리아이"], "last_sent": "2026-09-24T08:14:43+09:00",
                "last_seen": "2026-09-24T08:14:43+09:00"},
        }
        merger = _matching_previous_entries(
            "event:deal:에어서울|진에어|merger", set(), set(), False, events, {}, {}, now,
            current_titles=("[종목 브리핑] 한진칼 이사회, 진에어의 에어서울·에어부산 합병 추진 승인",))
        self.assertIn(events["event:deal:에어부산|에어서울|merger"], merger)
        failed = _matching_previous_entries(
            "event:ownership-transfer:케이쓰리아이", set(), set(), False, events, {}, {}, now,
            current_titles=("[코스닥 상장사 매물 분석] 케이쓰리아이, 주가 부진에 매각 무산",))
        self.assertIn(events["event:deal:이재영외3인|케이쓰리아이|acquisition"], failed)

    def test_acquirer_funding_commentary_is_not_a_new_deal(self):
        self.assertTrue(_ACQUIRER_FUNDING_COMMENTARY_RE.search("SK㈜, 에코플랜트 지분 취득에 1.9조…단기 CP 두 달 새 62% 증가"))
        self.assertFalse(_ACQUIRER_FUNDING_COMMENTARY_RE.search("유진투자증권, 3002억원에 다올투자증권 인수…2년 내 합병"))

    # 2. DART filings.

    def test_liquidation_payout_in_shares_is_not_an_acquisition(self):
        rows = [
            ["1. 발행회사", "회사명", "주식회사 우리금융지주(Woori Financial Group Inc.)"],
            ["3. 취득후 소유주식수 및 지분비율", "소유주식수(주)", "2,996,421"], ["지분비율(%)", "0.41"],
            ["4. 취득방법", "현물취득(계열회사 청산에 따른 잔여재산 분배)"],
            ["5. 취득목적", "청산으로 인한 주식 취득(투자원금 및 수익 회수)"],
        ]
        self.assertTrue(in_kind_distribution(rows))
        self.assertFalse(in_kind_distribution([["4. 취득방법", "현금취득"], ["5. 취득목적", "경영권 확보"]]))
        document = "<table>" + "".join(
            "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>" for cells in rows) + "</table>"
        detail = extract_dart_transaction_detail(document, corp_name="유진증권", report_name="타법인주식및출자증권취득결정")
        self.assertTrue(detail["non_mna_corporate_action"])
        filing = self.row("유진증권 - 타법인주식및출자증권취득결정", origin="dart", metadata=detail)
        self.assertFalse(is_relevant(filing.item, filing))

    def test_counterpartyless_completion_reports_leave_the_filings_section(self):
        for title, parties in [("우성 - 합병등종료보고서(합병)", ["우성"]), ("로젠 - 증권발행실적보고서(합병등)", [])]:
            row = self.row(title, origin="dart", metadata={"transaction_parties": parties})
            cluster = run_daily_preflight([row]).clusters
            with self.subTest(title=title):
                self.assertTrue(all(_is_low_value_dart_cluster(c) for c in cluster))
        named = self.row("NH농우바이오 - 합병등종료보고서(영업양수도)", origin="dart",
                         metadata={"transaction_parties": ["NH농우바이오", "농협경제지주"]})
        self.assertFalse(any(_is_low_value_dart_cluster(c) for c in run_daily_preflight([named]).clusters))

    def test_subsidiary_merger_filings_and_their_news_are_one_card(self):
        payload = json.loads((Path(__file__).parent / "fixtures/dec02_sungho_merger_package.json").read_text("utf-8"))
        rows = [classify_item(NewsItem(**{**row, "published_at": datetime.fromisoformat(row["published_at"])}), self.queries)
                for row in payload["items"]]
        groups = _filing_presentation_groups(run_daily_preflight(rows).clusters)
        bundles = [group for group in groups if isinstance(group, FilingPresentationBundle)]
        self.assertEqual(len(bundles), 1)
        self.assertEqual(sorted(bundles[0].targets), ["구수중전기홀딩스", "디이에스홀딩스", "제이케이아이홀딩스", "혜성홀딩스"])
        self.assertEqual([item.item.title for item in bundles[0].coverage], ["성호전자, 4개 홀딩스 흡수해 지배구조 재편 추진"])
        self.assertEqual(len(groups), 1)

    # 3. Geography.

    def test_articles_that_place_a_party_in_korea_decide_its_country(self):
        self.assertEqual(snippet_declared_korean_parties(
            "국내 사모펀드(PEF) 운용사 오케스트라프라이빗에쿼티(PE)가 일본의 대표적인 동관 제조기업 KMCT를 인수한다."),
            {"오케스트라프라이빗에쿼티"})
        self.assertEqual(snippet_declared_korean_parties(
            "시몬느자산운용은 2014년에 설립된 국내 사모펀드(PEF) 운용사다. 핸드백 ODM 글로벌 1위로 유명한"),
            {"시몬느자산운용"})
        self.assertEqual(snippet_declared_korean_parties(
            "글로벌 사모펀드(PEF) 운용사 베인캐피탈이 울산항 탱크터미널 운영사 센트럴터미널코리아(CTK) 인수를 마무리했다."),
            {"센트럴터미널코리아"})
        kmct = self.row("오케스트라PE, 日 동관 제조기업 KMCT 인수",
                        "국내 사모펀드(PEF) 운용사 오케스트라프라이빗에쿼티(PE)가 일본의 대표적인 동관 제조기업 KMCT를 "
                        "인수한다. 마루노우치캐피탈이 보유한 KMCT 지분 100%를 인수하는 주식매매계약(SPA)을 체결했다.")
        self.assertTrue(is_relevant(kmct.item, kmct))
        cluster, = run_daily_preflight([kmct]).clusters
        self.assertNotEqual(_telegram_best_fit_geography(cluster), "foreign")
        self.assertTrue(filter_telegram_delivery_clusters([cluster], retain_unresolved_for_review=True))

    def test_foreign_government_stake_is_foreign(self):
        rows = [self.row("트럼프 행정부, 엔비디아 지분 인수 검토⋯'제2의 인텔' 되나",
                         "삼성전자와 SK하이닉스 등 엔비디아와 긴밀한 사업 관계를 맺고 있는 기업들도 영향을 받을 수 있다.")]
        clusters = run_daily_preflight(rows).clusters
        self.assertTrue(all(_telegram_best_fit_geography(cluster) == "foreign" for cluster in clusters))
        self.assertEqual(filter_telegram_delivery_clusters(clusters, retain_unresolved_for_review=True), [])

    # 4. Status, policy and display.

    def test_past_failures_and_halted_operations_are_not_a_failed_deal(self):
        row = self.row("“홈플러스 다시 살리겠다”…인수 나선 더와이즈그룹은?",
                       "더와이즈 그룹은 오늘(1일) 홈플러스 매각 주관사에 인수의향서를 냈다고 밝혔습니다. 인수를 타진하는 대상은 "
                       "운영이 다시 중단된 홈플러스 점포 67개를... | 지난해 10월 공개매각에서도 2개 업체가 인수의향서를 "
                       "제출했지만 본입찰에 참여하지 않아 매각이 무산된 바 있다.")
        self.assertNotEqual(row.deal_status, "failed")

    def test_a_terminated_sale_drops_its_earlier_postponement(self):
        row = self.row("[코스닥 상장사 매물 분석] 케이쓰리아이, 주가 부진에 매각 무산",
                       "인수인 측이 잔금 지급 일정을 소화하지 못하면서 구주 양수도 계약이 해제됐다. | 당초 잔금 지급일은 "
                       "지난 26일이었으나 계약 조건을 변경해 다음달 15일로 연기했다.")
        facts = material_event_facts(run_daily_preflight([row]).clusters[0])
        self.assertIn("status:failed", facts)
        self.assertFalse(any(fact.startswith("condition:closing-target:") for fact in facts))

    def test_ownership_caps_are_one_policy_card_and_plans_are_not_deals(self):
        self.assertEqual(supervision_topic("가상자산거래소 지분 20% 제한 추진…매각 부담 커지고 M&A 위축 우려"),
                         "ownership-cap:거래소")
        self.assertEqual(supervision_topic("한경협, 가상자산거래소 지분 20% 제한에 제동…“재산권 침해 우려”"),
                         "ownership-cap:거래소")
        self.assertEqual(supervision_topic("거래소 지분 제한에 여야 반발 확산…핵심 과제는 '뒷전'"), "ownership-cap:거래소")
        calendar = self.row("[M&A 캘린더] [11월 30일~12월 4일] 이음PE, 5000억 규모 디앤티 인수 마무리")
        self.assertFalse(is_relevant(calendar.item, calendar))
        self.assertEqual(supervision_topic("유진투자증권, 다올투자증권 지분 50% 인수"), "")
        plan = self.row("삼성카드, 12년 만에 해외 진출 재추진…'법인 설립→지분 투자'로 선회")
        self.assertFalse(is_relevant(plan.item, plan))
        buyback = self.row("포스코홀딩스, 자사주 2500억원 매입·소각 결정", "포스코홀딩스가 자사주를 매입해 전량 소각한다.")
        self.assertFalse(is_relevant(buyback.item, buyback))
        holder = self.row("휴마시스, 최대주주 인콘 지분 확대…자사주 소각", "기존 최대주주 인콘이 장내 매수로 지분을 확대했다.")
        self.assertTrue(is_relevant(holder.item, holder))
        profile = self.row("[PE 라이징스타] ‘리멤버 흥행·화해 인수’ 아크앤파트너스, 5000억 펀드 ‘탄력’")
        self.assertFalse(is_relevant(profile.item, profile))

    def test_round_size_and_amount_raised_so_far_are_not_a_conflict(self):
        rows = [self.row("에이엠시지, 200억원 규모 프리IPO 투자 유치 순항… 155억원 확보",
                         "에이엠시지가 프리IPO 라운드에 투자 수요가 몰리면서, 당초 150억원이던 목표를 200억원으로 늘렸다.")]
        review = funding_amount_review(run_daily_preflight(rows).clusters[0])
        self.assertFalse(review.get("suppress_amount"))
        # "…투자금을 기술 고도화와 해외 사업 확대에" is use of proceeds, not a round still open.
        closed = [self.row("무빈, 100억원 투자 유치…로봇 학습용 모션 데이터 사업 확대",
                           "무빈은 이번 100억원 규모의 시리즈A 투자금을 기술 고도화와 해외 사업 확대에 쓸 계획이다.")]
        self.assertFalse(funding_amount_review(run_daily_preflight(closed).clusters[0]).get("suppress_amount"))

    def test_an_offer_price_printed_in_the_headline_is_visible(self):
        from newsclipper.renderers import _telegram_delivered_facts
        row = self.row("홈플러스 인수 제안 1조원대…폐점 점포도 매각 대상 편입 검토")
        cluster, = run_daily_preflight([row]).clusters
        self.assertIn("price:1조원", _telegram_delivered_facts(cluster, {"price:1조원"}))

    def test_a_former_name_is_not_another_related_company(self):
        rows = [self.row("롯데관광개발, 나인앤컴퍼니 인수 PEF에 400억 출자…제주 VIP 유치 총력",
                         "제주 드림타워 복합리조트를 운영하는 롯데관광개발이 나인앤컴퍼니(옛 공구우먼)를 인수한 사모펀드(PEF)에 "
                         "400억원을 출자한다.")]
        cluster, = run_daily_preflight(rows).clusters
        self.assertNotIn("공구우먼", _telegram_cluster_related_companies(cluster))


if __name__ == "__main__":
    unittest.main()
