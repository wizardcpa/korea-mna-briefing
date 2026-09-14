from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _select_top_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import (
    filter_telegram_delivery_clusters,
    render_telegram,
)


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 20, 8, 10, tzinfo=KST)


class Aug20EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _classified(self, key: str, title: str, snippet: str = ""):
        return classify_item(
            NewsItem(
                title=title,
                url=f"https://example.com/aug20-e2e-{key}",
                source="example.com",
                published_at=AS_OF - timedelta(minutes=10),
                raw_snippet=snippet,
                origin="naver_news",
                metadata={"fixture_key": key},
            ),
            self.queries,
        )

    def test_real_transactions_are_recovered_while_noise_is_removed(self) -> None:
        expected = {
            "rotem": self._classified(
                "rotem",
                "현대차그룹 방산 현대로템 일원화…현대위아 특수사업부 연내 이관",
            ),
            "onemount": self._classified(
                "onemount",
                "법원, 원마운트 회생계획 인가…리딩자산운용 최종 인수예정자",
                "리딩자산운용이 제3자배정 유상증자로 원마운트 경영권을 약 1790억원에 인수한다.",
            ),
            "beyond": self._classified(
                "beyond",
                "프랙시스캐피탈, 몸값 이견에 비욘드뮤직 매각 절차 중단",
                "양측의 가격 차이로 매각 절차를 중단하고 당분간 보류했다.",
            ),
            "vada": self._classified(
                "vada",
                "에스에스알, 지란지교에스앤씨 VADA 사업부 인수",
                "에스에스알이 취약점 진단 솔루션 VADA 사업부와 영업권을 양수했다.",
            ),
            "sungwon": self._classified(
                "sungwon",
                "성원에너텍, 회생절차로 경영권 매각 무산",
                "경영권 매각 절차가 최종 무산됐다.",
            ),
            "banglim": self._classified(
                "banglim",
                "방림, 자회사 지분 전량 매각 결정",
                "방림이 보유한 자회사 지분 100%를 매각하기로 결정했다.",
            ),
            "suhyup-intent": self._classified(
                "suhyup-intent",
                "수협은행장, 강소 금융사 인수 의향 밝혀",
                "자본 여력을 바탕으로 금융사 인수를 검토하겠다고 밝혔다.",
            ),
        }
        noise = {
            "hana-finance": self._classified(
                "hana-finance",
                "하나은행, 금리 하락기 IB 실적 탄탄…PEF 손잡고 인수금융 독주",
            ),
            "flakt-capex": self._classified(
                "flakt-capex",
                "삼성전자, 플랙트 인수 1년 만에 2400억 투자…냉각시장 공략",
            ),
            "public-capex": self._classified(
                "public-capex",
                "전남광주특별시, 삼성·플랙트그룹 2400억원대 투자 유치",
            ),
            "kdb-profile": self._classified(
                "kdb-profile",
                "취임 1년 앞둔 산은 회장, KDB생명 매각 리더십 시험대",
                "한투금융이 우선협상대상자로 선정됐고 출자 여력은 6000억원으로 분석됐다.",
            ),
            "suhyup-profile": self._classified(
                "suhyup-profile",
                "임기 막판 증권사 M&A 승부수…수협은행장 11월 연임 시험대",
                "과거 상상인증권 인수 양해각서를 체결한 뒤 실사를 진행 중이다.",
            ),
            "mia-store": self._classified(
                "mia-store",
                "롯데백화점 미아점, 매각 우선협상대상자 선정",
                "백화점 점포와 건물 등 단일 부동산 자산을 매각하는 거래다.",
            ),
        }

        for key, classified in expected.items():
            with self.subTest(expected=key):
                self.assertTrue(is_relevant(classified.item, classified))
        for key, classified in noise.items():
            with self.subTest(noise=key):
                self.assertFalse(is_relevant(classified.item, classified))

        self.assertNotEqual(expected["suhyup-intent"].deal_status, "signed")
        self.assertEqual(expected["sungwon"].deal_status, "failed")

    def test_corrected_candidates_survive_preflight_and_rendering(self) -> None:
        candidates = [
            self._classified(
                "rotem",
                "현대차그룹 방산 현대로템 일원화…현대위아 특수사업부 연내 이관",
            ),
            self._classified(
                "onemount",
                "법원, 원마운트 회생계획 인가…리딩자산운용 최종 인수예정자",
                "리딩자산운용이 제3자배정 유상증자로 원마운트 경영권을 약 1790억원에 인수한다.",
            ),
            self._classified(
                "beyond",
                "프랙시스캐피탈, 몸값 이견에 비욘드뮤직 매각 절차 중단",
                "양측의 가격 차이로 매각 절차를 중단하고 당분간 보류했다.",
            ),
            self._classified(
                "vada",
                "에스에스알, 지란지교에스앤씨 VADA 사업부 인수",
                "에스에스알이 취약점 진단 솔루션 VADA 사업부와 영업권을 양수했다.",
            ),
            self._classified(
                "sungwon",
                "성원에너텍, 회생절차로 경영권 매각 무산",
                "경영권 매각 절차가 최종 무산됐다.",
            ),
            self._classified(
                "banglim",
                "방림, 자회사 지분 전량 매각 결정",
                "방림이 보유한 자회사 지분 100%를 매각하기로 결정했다.",
            ),
            self._classified(
                "daegu",
                "대구백화점 지분거래일 또 연기…매각 무산되나",
                "중도금 지급일을 다시 연기했으며 거래는 아직 종료되지 않았다.",
            ),
        ]
        relevant = [
            item for item in candidates if is_relevant(item.item, item)
        ]
        preflight = run_daily_preflight(relevant)
        eligible = filter_telegram_delivery_clusters(preflight.clusters)
        top_items = _select_top_items(
            preflight.items,
            3,
            clusters=eligible,
        )
        briefing = Briefing(
            generated_at=AS_OF.astimezone(timezone.utc),
            collection_cutoff_at=AS_OF.astimezone(timezone.utc),
            items=preflight.items,
            top_items=top_items,
            delivery_clusters=eligible,
        )

        rendered = render_telegram(briefing)

        for company in (
            "현대로템",
            "원마운트",
            "비욘드뮤직",
            "에스에스알",
            "성원에너텍",
            "방림",
            "대구백화점",
        ):
            self.assertIn(company, rendered)
        self.assertIn("지분거래일 또 연기…매각 무산되나", rendered)
        daegu_card = next(block for block in rendered.split("\n\n") if "href=" in block and "대구백화점" in block)
        self.assertNotIn("\n- 무산·철회", daegu_card)
        self.assertEqual(
            len({history_event_id(cluster) for cluster in eligible}),
            len(eligible),
        )


if __name__ == "__main__":
    unittest.main()
