from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.event_history import evaluate_event_history, history_event_id
from newsclipper.models import Briefing, ClassifiedItem, NewsItem
from newsclipper.pipeline import _select_top_items
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import (
    filter_telegram_delivery_clusters,
    render_telegram,
    select_telegram_delivery_event_ids,
)


KST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 8, 18, 8, 10, tzinfo=KST)


class August18EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.queries = load_queries()

    def _news(
        self,
        key: str,
        title: str,
        snippet: str = "",
        *,
        source: str = "example.com",
    ) -> ClassifiedItem:
        item = NewsItem(
            title=title,
            url=f"https://{source}/aug18-e2e-{key}",
            source=source,
            published_at=AS_OF - timedelta(minutes=30),
            raw_snippet=snippet,
            origin="naver_news",
            metadata={"fixture_key": key},
        )
        return classify_item(item, self.queries)

    @staticmethod
    def _dart(
        key: str,
        title: str,
        metadata: dict,
    ) -> ClassifiedItem:
        item = NewsItem(
            title=title,
            url=f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo=aug18e2e{key}",
            source="OpenDART",
            published_at=AS_OF - timedelta(minutes=5),
            raw_snippet=title,
            origin="dart",
            metadata=metadata,
        )
        return ClassifiedItem(
            item=item,
            stage="확정 딜/공시",
            sector="기타",
            confidence="높음",
            score=100,
            summary=title,
            tags=["dart", "공시"],
            event_type="mna",
            deal_status="announced",
            control_effect="unknown",
            geography="domestic",
            story_role="filing",
        )

    def test_corrected_candidates_survive_all_delivery_gates(self) -> None:
        candidates = [
            self._news(
                "rotem",
                "[단독] 현대로템, 올해 연말까지 ‘현대위아 방산 특수사업부’ 인수[이...",
            ),
            self._news(
                "homeplus-deadline",
                "홈플러스에 쏟은 돈 벌써 6조원…“9월 4일까지 매각 총력전”",
                "새 인수자를 찾기 위한 매각 절차와 제출 기한을 다뤘다.",
            ),
            self._news(
                "daegu-delay",
                "대백 매각 일정 미뤄졌다…223억 경영권 거래 성사 ‘분수령’",
                "대구백화점 경영권 매각 본계약 일정이 2주 연기됐다.",
            ),
            self._news(
                "alibaba-games",
                '알리바바, 게임 사업부 15억달러에 매각… "AI에 화력 집중"',
                "알리바바가 게임 사업부를 15억달러에 매각하는 절차를 추진하고 있다.",
            ),
            self._news(
                "stripe-usd",
                "스트라이프, AI 라우팅 스타트업 오픈라우터 70억달러에 인수",
                "외신은 양사가 인수에 합의했다고 보도했지만 회사의 공식 발표는 없다.",
                source="tokenpost.kr",
            ),
            self._news(
                "stripe-krw",
                "스트라이프, AI 게이트웨이 오픈라우터 9조9050억원에 인수",
                "외신 보도에 따르면 인수가 70억달러, 원화 약 9조9050억원이다. 공식 발표는 없다.",
                source="wikitree.co.kr",
            ),
            self._news(
                "medicol",
                "의료기관 운영 업무 AI 에이전트로 자동화…메디콜, 시드투자 유치",
            ),
            self._news(
                "kdb-roundup",
                "“한투가 KDB생명 찜, 우리는 어쩌나”…카디프생명·롯데손보 매각 빨라지나",
                "KDB생명 우선협상대상자 선정 이후 카디프생명과 롯데손보의 "
                "매각에도 속도가 붙을지 보험업계가 주목한다.",
            ),
            self._news(
                "kdb-commentary",
                "이상한 KDB생명 매각법(feat. 산업은행)",
                "산업은행의 매각 방식과 우선협상대상자 선정 배경을 비판적으로 살폈다.",
            ),
            self._news(
                "succession-theme",
                '"후계자 없어 폐업 고려"…中企 사업승계, \'제3자\' 길 넓힌다',
                "중소기업의 일반적인 사업승계 어려움을 다뤘다. 구체적인 법 개정이나 "
                "특정 회사의 지분·경영권 변동은 없다.",
            ),
            self._news(
                "homeplus-history",
                "[지배구조 톺아보기] 삼성→테스코→MBK... 홈플러스의 29년",
                "홈플러스의 과거 주주 변천과 인수 역사를 되짚었다.",
            ),
            self._news(
                "korean-carbon-kat",
                "한국카본, KAT '흡수합병'…3세 신사업 힘싣기",
            ),
            self._dart(
                "samchuly",
                "삼천리자전거 - 공개매수신고서",
                {
                    "corp_code": "00128607",
                    "non_mna_corporate_action": True,
                    "transaction_parties": ["삼천리자전거"],
                },
            ),
            self._dart(
                "dh",
                "DH오토넥스 - [기재정정]주요사항보고서(타법인주식및출자증권양도결정)",
                {
                    "corp_code": "00126089",
                    "transaction_parties": ["DH오토넥스", "양수도주식수"],
                    "transaction_party_roles": {"target": ["양수도주식수"]},
                },
            ),
        ]
        # The later local-currency report is the intended representative.
        stripe_krw = next(item for item in candidates if item.item.metadata.get("fixture_key") == "stripe-krw")
        stripe_krw.item.published_at += timedelta(minutes=1)
        alibaba_support = copy.deepcopy(next(item for item in candidates if item.item.metadata.get("fixture_key") == "alibaba-games"))
        alibaba_support.item.url = "https://second-publisher.test/alibaba-games"
        alibaba_support.item.source = "second-publisher.test"
        candidates.append(alibaba_support)
        relevant = [
            item for item in candidates if is_relevant(item.item, item)
        ]
        preflight = run_daily_preflight(relevant)
        eligible = filter_telegram_delivery_clusters(preflight.clusters)

        prior_korean_carbon_id = "event:deal:립스|한국카본|merger"
        timestamp = (AS_OF - timedelta(days=1)).isoformat()
        ledger = {
            "version": 1,
            "events": {
                prior_korean_carbon_id: {
                    "facts": [
                        "party:한국카본",
                        "party:한국항공기술케이에이티",
                        "stage:confirmed",
                    ],
                    "observed_facts": [
                        "party:한국카본",
                        "party:한국항공기술케이에이티",
                        "stage:confirmed",
                    ],
                    "observed_family_keys": [
                        "dart:receipt:00159795:20260814002642"
                    ],
                    "last_seen": timestamp,
                    "last_sent": timestamp,
                    "facts_schema_version": 4,
                }
            },
        }
        fact_deltas: dict[str, list[str]] = {}
        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "events.json"
            ledger_path.write_text(
                json.dumps(ledger, ensure_ascii=False),
                encoding="utf-8",
            )
            display_ids, statuses, facts = evaluate_event_history(
                preflight.items,
                ledger_path,
                as_of=AS_OF,
                clusters=eligible,
                fact_deltas=fact_deltas,
            )

        candidate_ids = set(display_ids)
        candidate_clusters = [
            cluster
            for cluster in eligible
            if history_event_id(cluster) in candidate_ids
        ]
        provisional_top = _select_top_items(
            preflight.items,
            3,
            clusters=candidate_clusters,
        )
        selected_ids = select_telegram_delivery_event_ids(
            eligible,
            top_items=provisional_top,
            display_event_ids=display_ids,
            event_statuses=statuses,
            event_fact_deltas=fact_deltas,
        )
        selected_set = set(selected_ids)

        expected_by_title = {
            cluster.representative.item.title: history_event_id(cluster)
            for cluster in eligible
        }
        expected_titles = {
            "[단독] 현대로템, 올해 연말까지 ‘현대위아 방산 특수사업부’ 인수[이...",
            "홈플러스에 쏟은 돈 벌써 6조원…“9월 4일까지 매각 총력전”",
            "대백 매각 일정 미뤄졌다…223억 경영권 거래 성사 ‘분수령’",
            '알리바바, 게임 사업부 15억달러에 매각… "AI에 화력 집중"',
            "스트라이프, AI 게이트웨이 오픈라우터 9조9050억원에 인수",
            "의료기관 운영 업무 AI 에이전트로 자동화…메디콜, 시드투자 유치",
        }
        self.assertEqual(
            expected_by_title[
                '알리바바, 게임 사업부 15억달러에 매각… "AI에 화력 집중"'
            ],
            "event:ownership-transfer:알리바바게임사업부",
        )
        self.assertEqual(
            selected_set,
            {expected_by_title[title] for title in expected_titles},
        )
        self.assertEqual(statuses["event:deal:kat|한국카본|merger"], "unchanged")

        selected_clusters = [
            cluster
            for cluster in eligible
            if history_event_id(cluster) in selected_set
        ]
        briefing = Briefing(
            generated_at=AS_OF.astimezone(timezone.utc),
            collection_cutoff_at=AS_OF.astimezone(timezone.utc),
            items=preflight.items,
            top_items=_select_top_items(
                preflight.items,
                3,
                clusters=selected_clusters,
            ),
            delivery_clusters=preflight.clusters,
            display_event_ids=selected_ids,
            event_statuses=statuses,
            event_facts=facts,
            event_fact_deltas=fact_deltas,
        )
        rendered = render_telegram(briefing)

        self.assertNotIn("<b>[오늘의 하이라이트]</b>", rendered)
        core, details = rendered.split("<b>[국내 M&amp;A]</b>", 1)
        self.assertIn("현대로템", details)
        self.assertNotIn("스트라이프", core)
        self.assertNotIn("<b>[해외 주요 딜]</b>", rendered)
        self.assertIn("알리바바", rendered)
        self.assertEqual(details.count("스트라이프"), 1)
        self.assertIn("오픈라우터 9조9050억원에 인수", details)
        self.assertNotIn("중요 후속", rendered)
        for forbidden in (
            "한투가 KDB생명 찜",
            "이상한 KDB생명 매각법",
            "후계자 없어 폐업 고려",
            "홈플러스의 29년",
            "한국카본",
            "삼천리자전거",
            "DH오토넥스",
        ):
            self.assertNotIn(forbidden, rendered)


if __name__ == "__main__":
    unittest.main()
