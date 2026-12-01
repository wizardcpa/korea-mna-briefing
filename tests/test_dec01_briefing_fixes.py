"""December 1 briefing fixes. Headlines, snippets and DART tables are from the
12/01 collection (run 46534139744) and the DART filings it referenced."""
import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant, named_deal_milestone_stage
from newsclipper.company_extractor import clean_company_candidate, explicit_funding_recipient
from newsclipper.config import load_queries
from newsclipper.dart_details import extract_correction_changes, extract_withdrawal_summary, _share_exchange_roles
from newsclipper.editorial_updates import supervision_topic
from newsclipper.event_history import _mark_already_delivered_co_listings, _matching_previous_entries, history_event_id, material_event_facts
from newsclipper.event_semantics import is_funding_program_cumulative_result
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _card_amount_candidates, _is_own_subsidiary_injection, _withdrawal_title, dart_correction_line
from newsclipper.taxonomy import split_launch_entity
from newsclipper.transaction_evidence import failure_is_transaction_outcome

KST = timezone(timedelta(hours=9))
DAY = datetime(2026, 11, 30, 18, tzinfo=KST)


class December1BriefingFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def row(self, title, snippet="", index=0, origin="naver_news", metadata=None):
        return classify_item(NewsItem(title, f"https://pub{index}.example/{index}", f"pub{index}.example",
                                      DAY - timedelta(hours=index), snippet, origin, metadata or {}), self.queries)

    def ids(self, rows):
        return [history_event_id(cluster) for cluster in run_daily_preflight(rows).clusters]

    # 1. Named deal milestones are not dropped as 확인 필요.

    def test_headline_deal_milestones_reach_the_briefing(self):
        for title, snippet in [
            ("SK에코플랜트, SK㈜와 포괄적 주식교환 의결…주당 8만8천원 확정",
             "SK에코플랜트가 기존 장외매수가격과 동일한 주당 8만8천원 조건으로 SK㈜와의 포괄적 주식교환을 의결했다."),
            ("[Invest]SK㈜, 글랜우드·한투 보유 에코플랜트 RCPS 4220억에 매입 확정",
             "잔여 보통주에 대한 포괄적 주식교환을 거쳐 내년 2월 SK에코플랜트 완전자회사화를 마무리할 예정이다."),
            ("더와이즈그룹 컨소시엄, 홈플러스 인수에 1조원대 제시… 본사 희망가와...",
             "홈플러스가 부동산 개발사 더와이즈그룹이 이끄는 컨소시엄과 인수합병(M&A) 협의에 들어갔다."),
            ("아부다비 PE 액사이트, 화성코스메틱 인수 참여…한국 첫 투자 [시그널...",
             "액사이트는 맥쿼리자산운용이 주도하는 화성코스메틱과 나우코스 인수 투자에 참여했다고 30일 밝혔다."),
            ("[Invest]1조 '통매각' 접은 이지스…조갑주·대신금융 중심 재편 가닥", ""),
        ]:
            with self.subTest(title=title):
                row = self.row(title, snippet)
                self.assertTrue(is_relevant(row.item, row), (row.event_type, row.stage))
        self.assertEqual(named_deal_milestone_stage("[Invest]1조 '통매각' 접은 이지스…")[0], "딜 무산/후속")
        self.assertEqual(named_deal_milestone_stage("홈플러스, 이르면 연내 합병 합의", "홈플러스는 국내 대형마트다.")[0],
                         "진행 중 딜/매각설")
        # A purely foreign merger waits for overseas evidence; it is not put
        # in front of readers with an unknown country (11/26 스페이스X·테슬라).
        self.assertIsNone(named_deal_milestone_stage(
            "스페이스X·테슬라, 이르면 연내 합병 합의", "두 회사의 시가총액은 약 3조4000억달러다."))
        self.assertIsNone(named_deal_milestone_stage("클라리언트, 美 애슐랜드 47억달러대 인수", ""))
        self.assertIsNone(named_deal_milestone_stage("솔리스, 한화스팩과 합병 승인", "합병안이 가결됐다."))
        # A price reaction headline is still not a deal.
        rally = self.row('[美증시 특징주] 테슬라·스페이스X, 합병 기대감에 랠리 지속…WSJ "합병 임박"')
        self.assertFalse(is_relevant(rally.item, rally))

    # 2. DART corrections, withdrawals and share exchanges.

    def test_correction_tables_say_what_changed(self):
        side_reason = [  # 피앤씨테크 layout: [항목, 정정사유, 정정전, 정정후]
            ["3. 정정사항"], [],
            ["항 목", "정정사유", "정 정 전", "정 정 후"],
            ["5. 양수예정일자", "일자변경", "2026년 11월 30일", "2027년 03월 31일"],
            ["7. 거래대금지급", "중도금(2차) 및 잔금 지급시기 변경", "중도금(2차): 5,387,000,000(2026년 11월 30일)",
             "중도금(2차): 5,387,000,000(2027년 03월 31일)"], [],
        ]
        changes = extract_correction_changes(side_reason)
        self.assertEqual(dart_correction_line({"dart_correction_changes": changes["changes"]}),
                         "정정: 양수예정일자 2026.11.30→2027.03.31")
        reason_row = [  # 벡트로보틱스 layout: 정정사유 row, then [정정항목, 정정전, 정정후]
            ["3. 정정사유", "계약 당사자 간 변경합의서 체결에 따른 양수도 주식수 및 계약금액 변경, 2차 거래종결"],
            ["4. 정정사항"], ["정정항목", "정정전", "정정후"],
            ["2. 계약 내역 - 양수도 주식수(주)", "8,801,533", "7,201,533"],
            ["2. 계약 내역 - 양수도 대금(원)", "22,003,832,500", "18,003,832,500"], [],
            ["1. 발행회사", "회사명", "벡트로보틱스"],
        ]
        changes = extract_correction_changes(reason_row)
        self.assertTrue(changes["reason"].startswith("계약 당사자 간 변경합의서"))
        self.assertEqual(dart_correction_line({"dart_correction_changes": changes["changes"]}),
                         "정정: 양수도 주식수 8,801,533→7,201,533 · 양수도 대금 220억 원→180억 원")
        # An undetermined new date reads as such (솔루스첨단소재).
        self.assertEqual(dart_correction_line({"dart_correction_changes": [
            {"item": "취득예정일자", "before": "2026-11-30", "after": "-"}]}), "정정: 취득예정일자 2026.11.30→미정")

    def test_withdrawal_filing_names_target_amount_and_cause(self):
        text = ("<p>2.철회내용 가.타법인주식 및 출자증권 양도결정 1) 공시제출일(최초) : 2025년 08월 06일 2) 철회대상주식 : "
                "주식회사 디에스케이 보통주 3) 양도주식수 : 6,425,432주 4) 계약일 : 2025년 08월 06일 5) 양도금액 : "
                "금 사백사십구억칠천팔백이만사천원 (￦44,978,024,000) 3. 철회사유 -당사는 2026년 9월 30일 체결한 추가계약에 "
                "따라 잔금 지급기한을 2026년 11월 12일로 변경하였으나, 동 기한까지 매수인 측이 잔금을 지급하지 않았으며</p>")
        summary = extract_withdrawal_summary(text)
        self.assertEqual((summary["target"], summary["amount"]), ("디에스케이", "44,978,024,000"))
        row = self.row("시너지이노베이션 - 기타주요경영사항 (타법인 주식 및 출자증권 양도결정 철회)", "", origin="dart",
                       metadata={"dart_withdrawal": summary})
        self.assertEqual(_withdrawal_title(row),
                         "시너지이노베이션, 디에스케이 지분 양도결정 철회…매수인 잔금 미지급 · 449.8억 원 규모")

    def test_both_share_exchange_filings_name_the_same_parent_and_target(self):
        rows = [["2. 교환ㆍ이전 대상법인", "가. 회사명", "SK 주식회사 (SK Inc.)"],
                ["9. 교환ㆍ이전 후 완전모회사명", "SK 주식회사 (SK Inc.)"]]
        self.assertEqual(_share_exchange_roles(rows, "에스케이에코플랜트"),
                         {"buyer": ["SK"], "target": ["SK에코플랜트"]})
        rows = [["2. 교환ㆍ이전 대상법인", "가. 회사명", "에스케이에코플랜트 주식회사"],
                ["9. 교환ㆍ이전 후 완전모회사명", "SK 주식회사 (SK Inc.)"]]
        self.assertEqual(_share_exchange_roles(rows, "SK"), {"buyer": ["SK"], "target": ["SK에코플랜트"]})

    # 3. Status.

    def test_a_missed_year_end_is_a_delay_not_a_failed_deal(self):
        self.assertFalse(failure_is_transaction_outcome("상상인저축은행, 연내 매각 무산…비용 부담·적격성 심사 '가시밭길'"))
        self.assertTrue(failure_is_transaction_outcome("A사, B사 인수 철회"))

    def test_a_repeated_delay_with_a_new_date_is_an_update(self):
        row = self.row("상상인저축은행 매각 협상 해 넘기나…내달 31일까지 재협상",
                       "상상인저축은행 주식을 KBI그룹에 처분하기로 결정했지만, 매각 협상이 지연되면서 거래 종결이 1년 넘게 미뤄지고 있다.")
        facts = material_event_facts([row])
        self.assertIn("condition:closing-target:12-31", facts)
        from newsclipper.event_history import _material_additions
        previous = {"status:process-delayed", "status:contract", "party:상상인저축은행"}
        self.assertIn("condition:closing-target:12-31", _material_additions(facts, previous))
        # A plan with a date is no delay.
        self.assertNotIn("condition:closing-target:12-15",
                         material_event_facts([self.row("홈플러스, 12월 15일 본입찰 예정")]))

    def test_a_delivered_decision_filing_already_carries_the_contract(self):
        from newsclipper.event_history import _material_additions
        previous = {"filing:share-acquisition", "party:라온시큐리티", "party:인스피언"}
        self.assertFalse(_material_additions({"status:contract", "party:인스피언", "stage:confirmed"}, previous))

    def test_share_exchange_and_stake_buyout_reports_are_one_deal(self):
        rows = [
            self.row("SK에코플랜트, SK㈜와 포괄적 주식교환 의결…주당 8만8천원 확정",
                     "SK에코플랜트가 주당 8만8천원 조건으로 SK㈜와의 포괄적 주식교환을 의결했다."),
            self.row("SK, SK에코플랜트 완전자회사 편입 추진…잔여 주식 주당 8만8000원에 취...",
                     "SK가 포괄적 주식교환을 통해 SK에코플랜트를 100% 자회사로 편입하기로 결정했다고 30일 공시했다.", 1),
            self.row("[Invest]SK㈜, 글랜우드·한투 보유 에코플랜트 RCPS 4220억에 매입 확정",
                     "잔여 보통주에 대한 포괄적 주식교환을 거쳐 내년 2월 SK에코플랜트 완전자회사화를 마무리할 예정이다.", 2),
        ]
        self.assertEqual(self.ids(rows), ["event:deal:sk|sk에코플랜트|acquisition"])

    # 4. Parties.

    def test_issue_and_accounting_nouns_are_not_parties(self):
        for word in ("사법리스크", "임상", "부채", "일체", "출자증권", "입찰가", "사옥", "지배구조"):
            self.assertEqual(clean_company_candidate(word), "", word)
        for name in ("미래에셋자산", "한국투자증권", "KB증권"):
            self.assertEqual(clean_company_candidate(name), name)

    def test_an_investor_describing_the_issuer_is_not_the_company_sold(self):
        row = self.row("하나은행 투자 베트남 BIDV, 정부 지분 매각 추진…추가 투자 길 열리나",
                       "하나은행이 전략적 주주로 참여하고 있는 베트남투자개발은행(BIDV)의 정부 보유 지분 매각 가능성이 커졌다.")
        self.assertNotIn("하나은행", self.ids([row])[0])
        unit = self.row("현대모비스 소액주주연대, 램프 사업 매각 재검토 요구",
                        "제조부문 적자 우려 속 현금 유출 감수 흑자사업부 매각 의문 현대모비스 소액주주연대는 재검토를 요구했다.")
        self.assertNotIn("유출감수", self.ids([unit])[0])

    def test_a_price_reaction_to_sale_news_is_coverage_of_that_sale(self):
        rows = [self.row("경영권 매각설에 26% 뛴 다올투자증권…사법리스크·지배구조 논란 속 ‘손바뀜’ 기대",
                         "다올투자증권 주가가 경영권 매각설에 26% 올랐다."),
                self.row("다올투자증권 경영권 매각, 이르면 내일 윤곽 드러날 듯", "다올투자증권 매각 작업이 막바지다.", 1)]
        self.assertEqual(self.ids(rows), ["event:ownership-transfer:다올투자증권"])

    # 5. Cross-day identity.

    def test_an_investor_led_headline_keys_the_round_to_the_investee(self):
        self.assertEqual(explicit_funding_recipient("교보증권, 뮤즈엠 IPO 주관계약…시리즈B 리드 투자자로도 참여"), "뮤즈엠")

    def test_a_target_only_report_matches_the_delivered_bilateral_deal(self):
        events = {"event:deal:라온시큐리티|인스피언|acquisition": {
            "facts": ["filing:share-acquisition", "party:라온시큐리티", "party:인스피언"],
            "first_seen": "2026-11-24T08:16:20+09:00", "last_seen": "2026-11-24T08:16:20+09:00",
            "last_sent": "2026-11-24T08:16:20+09:00"}}
        now = datetime(2026, 12, 1, 8, 12, tzinfo=KST)
        matched = _matching_previous_entries(
            "event:ownership-transfer:라온시큐리티", set(), set(), False, events, {}, {}, now,
            current_titles=("인스피언, 라온시큐리티 인수 계약 체결…보안사업 영역 확대",))
        self.assertEqual(len(matched), 1)
        self.assertFalse(_matching_previous_entries(
            "event:ownership-transfer:라온시큐리티", set(), set(), False, events, {}, {}, now,
            current_titles=("다른회사, 라온시큐리티 인수 추진",)))

    def test_an_already_delivered_co_listing_is_named(self):
        row = self.row("링크플로우·트위니, 코스닥 상장예비심사 신청")
        events = {"event:capital-market:링크플로우:ipo": {"facts": ["status:ipo-applied"],
                                                     "first_seen": "2026-11-27T08:19:13+09:00",
                                                     "last_seen": "2026-11-27T08:19:13+09:00",
                                                     "last_sent": "2026-11-27T08:19:13+09:00"}}
        _mark_already_delivered_co_listings("event:capital-market:트위니:ipo", [row], events,
                                            datetime(2026, 12, 1, 8, 12, tzinfo=KST))
        self.assertEqual([value["name"] for value in row.item.metadata["_already_delivered_co_listings"]], ["링크플로우"])

    def test_two_reports_of_one_spin_off_are_one_reorganization(self):
        rows = [self.row("‘신세계몰’ 독립법인 출범, 신세계 남매 계열분리 가속…“쓱닷컴은 신선식품에, 신세계몰은 패션에 집중”",
                         "쓱닷컴은 그간 남매의 계열분리 과정의 가장 큰 숙제로 꼽혔다."),
                self.row("신세계 계열분리 핵심 ‘신세계몰’ 내달 1일 독립 법인 출범",
                         "남매 계열분리의 핵심 과제였던 주식회사 신세계몰이 내달 1일 독립 법인으로 공식 출범한다.", 1)]
        self.assertEqual(split_launch_entity(rows[1].item.title), "신세계몰")
        self.assertEqual(self.ids(rows), ["event:reorg:신세계몰:split-launch"])

    # 6-8. Policy, amounts and noise.

    def test_kftc_notification_rule_reports_are_one_policy_topic(self):
        for title in ("AI 인재 영입형 거래 '애크하이어'도 기업결합 신고 대상…공정위 고시 시행",
                      "신유형 기업결합 대응 위한 '기업결합 신고요령' 개정·시행",
                      "스타트업 핵심인력 영입도 기업결합 신고해야…공정위 고시 개정"):
            self.assertEqual(supervision_topic(title, "공정거래위원회는 30일 기업결합 신고요령 개정안을 시행한다고 밝혔다."),
                             "kftc:merger-notification-rules", title)
        self.assertEqual(supervision_topic("공정위, 한화오션 기업결합 조건부 승인", ""), "")

    def test_commitments_contributions_and_ranges_are_not_prices(self):
        for title in ("한화갤러리아, 보령빌딩 인수 추진…250억 조건부 투자",
                      "롯데관광개발, 나인앤컴퍼니 인수 PEF에 400억 출자…제주 VIP 유치 총력"):
            self.assertFalse(any(f.startswith("price:") for f in material_event_facts([self.row(title)])), title)
        self.assertIn("price:750억원", material_event_facts([self.row("누리금융, 가온물류 지분 51%를 750억원에 인수")]))
        self.assertEqual(_card_amount_candidates("매각 대상 주식을 모두 인수할 경우 거래대금은 약 187억~224억원이다.", headline=False), [])

    def test_programme_totals_and_own_subsidiary_injections_are_not_deal_cards(self):
        self.assertTrue(is_funding_program_cumulative_result("제주 청년창업기업 6곳 투자유치… 4년간 누적 51억원"))
        self.assertTrue(is_funding_program_cumulative_result("경남 청년창업기업 10곳, 매출 75억원·투자유치 36억원 성과"))
        self.assertFalse(is_funding_program_cumulative_result("'로봇 플랫폼' 스완로보틱스, 신성델타테크 등서 25억 투자유치"))
        own = self.row("아이티엠반도체 - 타법인주식및출자증권취득결정", "", origin="dart",
                       metadata={"transaction_material_fields": {"target": "ITM SEMICONDUCTOR VIETNAM CO", "holding_ratio": "100"}})
        other = self.row("서진시스템 - 타법인주식및출자증권취득결정", "", origin="dart",
                         metadata={"transaction_material_fields": {"target": "텍슨", "holding_ratio": "100"}})
        self.assertTrue(_is_own_subsidiary_injection(own))
        self.assertFalse(_is_own_subsidiary_injection(other))


if __name__ == "__main__":
    unittest.main()
