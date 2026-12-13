"""Evidence behind the December 14 mixed-label cards."""
from datetime import datetime
from unittest import TestCase

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import filter_telegram_delivery_clusters, public_cluster_section, render_telegram
from newsclipper.same_event_reports import corroborated_holder_result, scheduled_merger_coverage
from newsclipper.taxonomy import is_retrospective_business_profile, is_specific_minority_equity_event


DAY = datetime.fromisoformat("2026-12-13T18:00:00+09:00")


def report(title, snippet="", number=1):
    item = NewsItem(title, f"https://paper{number}.example/news/{number}", "news", DAY, snippet, "naver_news")
    return classify_item(item, load_queries())


class SameEventReportsTest(TestCase):
    def test_excluding_takeovers_from_a_size_comparison_is_not_a_control_claim(self):
        rows = [
            report("삼성전자, 리벨리온에 3000억 규모 지분 투자 추진",
                   "삼성전자가 리벨리온에 대규모 지분 투자를 추진한다. 거래가 성사되면 경영권 인수 목적의 투자를 제외하고 삼성전자의 국내 최대 투자다."),
            report("삼성전자, 리벨리온 지분 투자 추진…설계·파운드리·HBM 'AI 원팀'",
                   "삼성전자가 리벨리온에 투자를 검토한다.", 2),
            report("삼성전자, K-팹리스 리벨리온에 2억달러 지분 투자 검토",
                   "리벨리온은 국내 팹리스 스타트업이다. 13일 업계에 따르면 경영권 인수를 제외한 삼성전자의 국내 비상장 벤처기업 투자액으로도 역대 최대 규모다.", 3),
            report("삼성전자, AI 칩 스타트업 리벨리온에 지분 투자 추진",
                   "삼성전자가 국내 인공지능(AI) 반도체 스타트업 리벨리온에 투자를 추진한다.", 4),
        ]
        self.assertTrue(all(r.event_type == "minority_equity" for r in rows))
        self.assertFalse(any(r.control_effect == "control_transfer" for r in rows))
        result = run_daily_preflight(rows)
        self.assertEqual(result.diagnostics["taxonomy_conflict_cards_withheld"], 0)
        cluster, = filter_telegram_delivery_clusters(result.clusters)
        self.assertEqual(public_cluster_section(cluster), "지분투자")
        message = render_telegram(Briefing(DAY, rows, [], delivery_clusters=[cluster]))
        self.assertNotIn("관련 회사: 설계", message)
        for extra in ("경영권 인수에 합의했다.", "공동 지배에 합의했다."):
            self.assertFalse(is_specific_minority_equity_event(rows[0].item.title, rows[0].item.raw_snippet + extra))

    def test_rank_and_stake_reports_must_agree_on_holder_issuer_and_percentage(self):
        title = "조원태, 한진칼 지분 21.07% 확보… 호반 다시 제쳐"
        anchors = [
            report("조원태, 호반 제치고 한진칼 최대주주로…지분율 21.07%",
                   "거래 완료에 따라 지난달 이후 한 달 만의 탈환이다."),
            report("조원태 회장, 한진칼 최대주주로 복귀", number=2),
        ]
        rows = [*anchors, report(title, number=3)]
        self.assertTrue(corroborated_holder_result(rows))
        result = run_daily_preflight(rows)
        cluster, = filter_telegram_delivery_clusters(result.clusters)
        self.assertEqual(public_cluster_section(cluster), "지배구조·상속·승계")
        for other in (title.replace("조원태", "김가람"), title.replace("한진칼", "다른기업"),
                      title.replace("21.07", "20.71"), title.replace("21.07", "100")):
            self.assertFalse(corroborated_holder_result([*anchors, report(other, number=3)]), other)

    def test_outlook_requires_a_matching_imminent_merger_not_a_board_change(self):
        deal = report("1988년 ‘서울항공’부터 38년... 아시아나항공, 17일 대한항공 흡수합병으로 역사 속으로",
                      "아시아나항공이 오는 17일 모회사 대한항공에 흡수합병되며 역사 속으로 사라진다.")
        title = "'메가 캐리어' 대한항공 출범…조원태, 운임·재무·지배구조 '3중 시험대'"
        lead = "대한항공은 오는 17일 아시아나항공과의 합병을 마무리하고 통합 항공사로 출범한다."
        outlook = report(title, lead, 2)
        self.assertTrue(scheduled_merger_coverage([deal, outlook]))
        for other in (lead.replace("17일", "18일"), lead.replace("오는", "지난"), lead.replace("아시아나항공", "가람항공")):
            self.assertFalse(scheduled_merger_coverage([deal, report(title, other, 2)]))
        self.assertFalse(scheduled_merger_coverage([deal, report(title + " 지배구조 개편", lead, 2)]))

    def test_farewell_history_does_not_announce_a_new_sale(self):
        title = "[굿바이 아시아나 ②] '올해의 항공사'는 왜 매물로 나왔나"
        old = report(title, "2019년 4월 15일, 금호산업 이사회는 아시아나항공 지분을 전량 매각하기로 했다.")
        self.assertFalse(is_relevant(old.item, old))
        self.assertFalse(is_retrospective_business_profile(title + "…새 인수 계약 체결"))
        self.assertFalse(is_retrospective_business_profile("가람테크는 왜 매물로 나왔나"))
