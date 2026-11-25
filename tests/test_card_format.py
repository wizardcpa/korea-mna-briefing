"""Telegram card layout: Korea-linked placement, compact lines and the display-only amount tag."""
from datetime import datetime, timedelta
import unittest

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.delivery_receipt import rendered_telegram_card_count
from newsclipper.event_history import _receipt_card_title, history_event_id
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import (
    TELEGRAM_MA_CROSS_BORDER_SECTION, TELEGRAM_MA_GLOBAL_SECTION, TELEGRAM_MA_SECTION, TELEGRAM_SECTION_ORDER,
    _card_amount_tag, _prior_report_line, _reported_sale_stake_line, _telegram_cluster_lines,
    _telegram_display_title, public_cluster_section, render_telegram,
)
from newsclipper.target_market import prepare_target_markets


NOW = datetime.fromisoformat("2026-11-24T08:11:00+09:00")


def manual(title, snippet="", *, url="https://pub.example/1", **metadata):
    item = NewsItem(title, url, "pub.example", NOW - timedelta(hours=1), snippet, "news_search", metadata)
    return ClassifiedItem(item, "진행 중 딜/매각설", "기타", "medium", 60, "", event_type="mna",
                          deal_status="process", story_role="transaction")


class CardFormatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queries = load_queries()

    def classified(self, reports):
        return [classify_item(NewsItem(title, f"https://pub{index}.example/news/{index}", f"pub{index}.example",
                                       NOW - timedelta(hours=index + 1), snippet, "news_search"), self.queries)
                for index, (title, snippet) in enumerate(reports)]

    def card(self, *reports):
        clusters = run_daily_preflight(self.classified(reports)).clusters
        prepare_target_markets(clusters, NOW.date())
        self.assertEqual(len(clusters), 1, [c.items for c in clusters])
        return clusters[0]

    def test_korea_linked_overseas_deal_follows_domestic_section(self):
        self.assertLess(TELEGRAM_SECTION_ORDER.index(TELEGRAM_MA_CROSS_BORDER_SECTION),
                        TELEGRAM_SECTION_ORDER.index(TELEGRAM_MA_GLOBAL_SECTION))
        self.assertLess(TELEGRAM_SECTION_ORDER.index(TELEGRAM_MA_GLOBAL_SECTION),
                        TELEGRAM_SECTION_ORDER.index(TELEGRAM_MA_SECTION))
        item = manual("국내회사, 美 셰일가스 생산자산 인수", buyer_country="KR")
        group = IssueCluster("fixture", item, [item])
        prepare_target_markets([group], NOW.date())
        self.assertEqual(public_cluster_section(group), TELEGRAM_MA_CROSS_BORDER_SECTION)
        lines = _telegram_cluster_lines(group, 1, True)
        text = "\n".join(lines)
        self.assertIn("대상 지역: 미국", text)
        self.assertNotIn("· 한국 연계", text)
        # 11/25: card facts stay above the source link; the earlier-report
        # link follows it with the other links.
        prior = manual("국내회사, 美 셰일가스 생산자산 인수", buyer_country="KR",
                       _prior_inquiry_report={"url": "https://pub.example/0", "title": "앞선 제목",
                                              "briefing_date": "2026-11-23"})
        for cluster in (IssueCluster("p", prior, [prior]),
                        IssueCluster("p", prior, [prior, manual("국내회사, 美 셰일가스 생산자산 인수 완료",
                                                                  url="https://pub.example/2", buyer_country="KR")])):
            prepare_target_markets([cluster], NOW.date())
            lines = _telegram_cluster_lines(cluster, 1, True)
            source = next(index for index, line in enumerate(lines) if "원문 열기 ↗" in line)
            market = next(index for index, line in enumerate(lines) if "대상 지역: 미국" in line)
            self.assertLess(market, source, lines)
            self.assertIn("https://pub.example/0", lines[source + 1])

    def test_domestic_card_omits_repeated_market_and_keeps_coverage_on_source_line(self):
        group = self.card(("현대엘리베이터, 현대무벡스 지분 1026억원에 매각 계약", ""),
                          ("현대엘리베이터, 현대무벡스 지분 1026억원에 매각", ""))
        lines = _telegram_cluster_lines(group, 1, True)
        text = "\n".join(lines)
        self.assertNotIn("대상 지역: 한국", text)
        source = next(line for line in lines if "원문 열기 ↗" in line)
        self.assertIn("유사 보도 1건 | ", source)
        self.assertIn("추가 보도", source)
        self.assertFalse(any(line.startswith("- 유사 보도") for line in lines))

    def test_amount_tag_from_lead_or_other_headline(self):
        hedged = self.card(("신한은행, 카디프생명 지분 14.99% 매각 추진…한투와 협의",
                            "신한은행이 카디프생명 지분 매각을 추진한다. 전체 거래금액은 약 850억원 수준으로 알려졌다."))
        self.assertTrue(_telegram_cluster_lines(hedged, 1, True)[0].endswith("</b> · 약 850억 원 거론"))
        # 11/19: the card's headline omits the amount another headline states.
        tender = manual("하이브재팬, 키홀더 지분 50.1% 공개매수 추진", "공개매수 최대 취득금액 1057억원을 투입한다.")
        other = manual("하이브, 1057억원에 일본 엔터사 키홀더 인수", url="https://pub.example/2")
        capped = IssueCluster("fixture", tender, [tender, other])
        self.assertEqual(_card_amount_tag(capped, tender, ["1. <b>하이브재팬, 키홀더 지분 50.1% 공개매수 추진</b>"]),
                         "최대 1,057억 원")
        # Rounded and precise reports of one price show the precise figure.
        wacom = manual("MBK파트너스, ‘삼성S펜’ 기술 日 와콤 인수 추진",
                       "사모펀드 운용사 MBK파트너스가 일본 디지털 펜 전문기업 와콤을 약 1조1600억원 규모에 인수한다.",
                       company_candidates_by_source={"title": ["MBK파트너스", "와콤"]})
        rounded = manual("MBK파트너스, 日 와콤 1.1조원 인수…내년 2월 공개매수", url="https://pub.example/3")
        self.assertEqual(_card_amount_tag(IssueCluster("w", wacom, [wacom, rounded]), wacom,
                                          ["1. <b>MBK파트너스, ‘삼성S펜’ 기술 日 와콤 인수 추진</b>"]), "약 1조 1,600억 원")
        undisclosed = self.card(("아트라스콥코, 부산 노바센 인수 합의", "인수 금액은 공개되지 않았다."))
        self.assertTrue(_telegram_cluster_lines(undisclosed, 1, True)[0].endswith("</b> · 금액 비공개"))

    def test_amount_tag_skips_non_price_conflicting_and_withheld_figures(self):
        for title, snippet in (
            ("한빛그룹, 누리화학 인수 추진", "한빛그룹은 2030년까지 설비투자 2조1000억원을 집행한다."),
            ("한빛그룹, 누리화학 인수 추진", "2024년 매각 추진 당시 2조원대 기업가치가 거론됐다."),
            ("한빛그룹, 누리화학 지분 매각 추진", "한빛그룹은 지분 매각으로 약 20조원 가량의 차익을 거뒀다."),
            ("한빛그룹, 누리화학 인수 추진", "인수가는 800억원으로 거론된다. 일각에서는 인수가 1200억원도 거론된다."),
            # 11/20-23 replays: another deal in background, a past price, a seller's ask.
            ("보험사 M&A 명암", "신한금융은 지난달 롯데손보 지분 77.04%를 6933억원에 인수하는 계약을 체결했다."),
            ("KT스카이라이프, HCN 흡수합병 결정", "5151억원에 인수했으며 지난해 2월 KT HCN으로 사명을 바꿨다."),
            ("캑터스PE, 전분당 인수 추진", "CJ제일제당은 최소 2000억 원 이상의 매각가를 요구하는 반면 원매자들은 더 낮은 금액을 제시했다."),
            ("한빛그룹, 누리화학 인수 추진", "다온은 누리소재를 500억원에 인수했다."),
        ):
            with self.subTest(snippet=snippet):
                item = manual(title, snippet)
                group = IssueCluster("fixture", item, [item])
                self.assertEqual(_card_amount_tag(group, item, [f"1. <b>{title}</b>"]), "")
        caption = manual("SK하이닉스, 일본 키옥시아 전환사채 주식 전환…14.1% 보유",
                         "▲ 손정의 소프트뱅크그룹 회장은 SK하이닉스의 1조달러 인수 자금 조달 방안을 월가와 논의했다.",
                         company_candidates_by_source={"title": ["SK하이닉스", "키옥시아"]})
        self.assertEqual(_card_amount_tag(IssueCluster("c", caption, [caption]), caption,
                                          ["1. <b>SK하이닉스, 일본 키옥시아 전환사채 주식 전환…14.1% 보유</b>"]), "")
        # 11/23: the sentence names both parties, but the amount is Palo
        # Alto's price for another company, reported in the preceding clause.
        parties = {"title": ["크라우드스트라이크", "지스케일러"]}
        headline = "크라우드스트라이크, 지스케일러 인수 추진"
        for snippet in (
            "팔로알토 네트웍스가 18일(현지시간) 오픈웨이트 AI 모델 학습 및 추론 스타트업 어플라이트 컴퓨트를 "
            "45억달러에 인수하기로 한데 이어 이번에는 크라우드스트라이크가 지스케일러 인수를 위한 협상을 벌이고 있다.",
            "팔로알토 네트웍스의 인수 금액은 45억달러로, 크라우드스트라이크가 지스케일러 인수를 추진한다.",
        ):
            with self.subTest(snippet=snippet):
                item = manual(headline, snippet, company_candidates_by_source=parties)
                self.assertEqual(_card_amount_tag(IssueCluster("o", item, [item]), item, [f"1. <b>{headline}</b>"]), "")
        # The card's own clause keeps its own price.
        own = manual(headline, "팔로알토가 어플라이트를 45억달러에 인수한 데 이어 크라우드스트라이크는 "
                               "지스케일러를 300억달러에 인수한다.", company_candidates_by_source=parties)
        self.assertEqual(_card_amount_tag(IssueCluster("o", own, [own]), own, [f"1. <b>{headline}</b>"]), "300억 달러")
        # Another headline in the card must name one of its parties.
        lead = manual(headline, "", company_candidates_by_source=parties)
        unrelated = manual("팔로알토, 어플라이트 45억달러에 인수", url="https://pub.example/9")
        self.assertEqual(_card_amount_tag(IssueCluster("o", lead, [lead, unrelated]), lead, [f"1. <b>{headline}</b>"]), "")
        withheld = manual("한빛·누리, 주식 인수 계약의 의결권 한도 19.99%→49.99%",
                          "누리는 4000만달러에 지분을 인수한다.",
                          voting_cap_subscription_evidence={"buyer": "누리", "target": "한빛"})
        self.assertEqual(_card_amount_tag(IssueCluster("w", withheld, [withheld]), withheld,
                                          ["1. <b>한빛·누리, 주식 인수 계약의 의결권 한도 19.99%→49.99%</b>"]), "")

    def test_amount_tag_is_display_only_and_receipts_read_the_bold_headline(self):
        rows = self.classified([("신한은행, 카디프생명 지분 14.99% 매각 추진…한투와 협의",
                                 "신한은행이 카디프생명 지분 매각을 추진한다. 전체 거래금액은 약 850억원 수준으로 알려졌다.")])
        clusters = run_daily_preflight(rows).clusters
        prepare_target_markets(clusters, NOW.date())
        event_id = history_event_id(clusters[0])
        briefing = Briefing(NOW, rows, [], delivery_clusters=clusters, display_event_ids=[event_id],
                            event_statuses={event_id: "new"})
        text = render_telegram(briefing)
        self.assertIn("</b> · 약 850억 원 거론", text)
        self.assertFalse(any(fact.startswith("price:") for fact in briefing.delivered_event_facts[event_id]))
        line = next(line for line in text.splitlines() if line.startswith("1. <b>"))
        self.assertEqual(_receipt_card_title(line), "1. 신한은행, 카디프생명 지분 14.99% 매각 추진…한투와 협의")
        self.assertEqual(rendered_telegram_card_count(text), 1)


class CardLabelTest(unittest.TestCase):
    def test_newsroom_corner_names_are_removed_but_topical_brackets_stay(self):
        for raw, shown in (
            ("‘케이카’ 품은 캑터스PE, CJ제일제당 전분당 인수 추진 [시그널]", "‘케이카’ 품은 캑터스PE, CJ제일제당 전분당 인수 추진"),
            ("CJ씨푸드 김동환, 9억 부족인데…주주 손놓나[더시그널]", "CJ씨푸드 김동환, 9억 부족인데…주주 손놓나"),
            ("SK하이닉스, 일본 키옥시아 전환사채 주식 전환…14.1% 보유(종합)", "SK하이닉스, 일본 키옥시아 전환사채 주식 전환…14.1% 보유"),
            ("최태원, SK지분 9천440억원 매각키로(종합2보)", "최태원, SK지분 9천440억원 매각키로"),
            ("[분석] 한국투자금융그룹, 카디프생명 인수전 촉각", "한국투자금융그룹, 카디프생명 인수전 촉각"),
            ("[HIT알공] HLB, HLB생과 흡수합병", "HLB, HLB생과 흡수합병"),
            ("[2026 국감] 방사청장, 한화-KAI 인수 가능성 검토", "[2026 국감] 방사청장, 한화-KAI 인수 가능성 검토"),
            ("[이나인페이 IPO] 이나인페이, 증권신고서 제출", "[이나인페이 IPO] 이나인페이, 증권신고서 제출"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(_telegram_display_title(raw, source_url="https://news.example/1"), shown)
        filing = "에코프로 - [기재정정]타법인주식및출자증권취득결정(자율공시)"
        self.assertEqual(_telegram_display_title(filing, source_url="https://dart.fss.or.kr/x"), filing)

    def test_earlier_report_line_names_date_and_headline(self):
        line = _prior_report_line({"title": "“손정의, 하이닉스 1조달러에 인수 검토”… SK측 “아는바 없다”",
                                   "url": "https://www.donga.com/news/1", "sent_at": "2026-11-23T08:16:28+09:00"})
        self.assertTrue(line.startswith("- 11/23 브리핑: <a href="), line)
        self.assertIn("손정의, 하이닉스 1조달러에 인수 검토", line)
        self.assertNotIn("인수 타진 보도", line)

    def test_stake_line_does_not_repeat_the_headline_or_link_opaquely(self):
        # 11/19: the tranche comes from the article that names it.
        lead = ("18일 금융권에 따르면 신한은행은 카디프생명 지분 14.99%를 한국투자금융지주에 "
                "매각하는 방안을 논의하고 있다.")
        source = manual("신한은행, 카디프생명 지분 17년 만에 정리…한투에 매각 추진", lead)
        group = IssueCluster("s", source, [source])
        line = _reported_sale_stake_line(group, "1. <b>신한은행, 카디프생명 지분 17년 만에 정리…한투에 매각 추진</b>")
        self.assertEqual(line, "- 매각 논의 지분: 신한은행 보유 카디프생명 14.99%")
        repeated = "1. <b>신한은행, 카디프생명 지분 14.99% 매각 추진…한투와 협의</b>"
        self.assertEqual(_reported_sale_stake_line(group, repeated), "")

if __name__ == "__main__":
    unittest.main()
