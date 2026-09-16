from __future__ import annotations

import copy
import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import Briefing, NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items
from newsclipper.quality_gate import _has_explicit_price_change, _transaction_amount_role_review, run_pre_send_quality_gate
from newsclipper.renderers import render_json, render_telegram

# Original observations from run35033691005 collection_input.json. Repeated
# same-URL observations deliberately retain distinct snippets before merging.
SAVED_COMPONENT_OBSERVATIONS = json.loads(r'''[
  {
    "title": "카카오게임즈, 미투온 인수로 판 넓힌다…포트폴리오·해외 사업 확대",
    "url": "https://dealsite.co.kr/articles/169084",
    "source": "dealsite.co.kr",
    "published_at": "2026-09-15T17:12:00+09:00",
    "raw_snippet": "이 가운데 손 대표가 매각하는 물량은 655만주로, 매매대금은 655억원이다. 카카오게임즈는 이와 별도로... 회사는 이 가운데 192억원을 신규 게임·콘텐츠 개발과 글로벌 신규 이용자 확보, 서비스 활성화 등 성장...",
    "origin": "naver_news",
    "metadata": {
      "query": "회사 매각",
      "naver_link": "https://dealsite.co.kr/articles/169084",
      "query_provenance": [
        "회사 매각"
      ],
      "collection_passes": [
        "initial"
      ]
    }
  },
  {
    "title": "카카오게임즈, 미투온 인수로 판 넓힌다…포트폴리오·해외 사업 확대",
    "url": "https://dealsite.co.kr/articles/169084",
    "source": "dealsite.co.kr",
    "published_at": "2026-09-15T17:12:00+09:00",
    "raw_snippet": "거래종결 일정은 기업결합 심사 등 관련 절차에 따라 변경될 수 있다. 미투온에는 신주 인수대금 279억원이 직접 유입된다. 회사는 이 가운데 192억원을 신규 게임·콘텐츠 개발과 글로벌 신규 이용자 확보, 서비스...",
    "origin": "naver_news",
    "metadata": {
      "query": "기업결합 심사",
      "naver_link": "https://dealsite.co.kr/articles/169084",
      "query_provenance": [
        "기업결합 심사"
      ],
      "collection_passes": [
        "initial"
      ]
    }
  },
  {
    "title": "신작 공백 속 '흑자 징검다리'…카카오게임즈가 미투온 택한 이유",
    "url": "https://www.bloter.net/news/articleView.html?idxno=673697",
    "source": "bloter.net",
    "published_at": "2026-09-15T17:41:00+09:00",
    "raw_snippet": "카카오게임즈에 이식하는 '흑자 엔진' 15일 금융감독원 전자공시시스템에 따르면 카카오게임즈는 미투온... 카카오게임즈는 손창욱 미투온 대표와 특수관계인 8명이 보유한 구주 701만1390주를 701억1390만원에 인수한다....",
    "origin": "naver_news",
    "metadata": {
      "query": "인수금융",
      "naver_link": "https://n.news.naver.com/mnews/article/293/0000090504?sid=105",
      "query_provenance": [
        "인수금융"
      ],
      "collection_passes": [
        "initial"
      ]
    }
  },
  {
    "title": "카카오게임즈, 미투온 980억원에 인수..지분 39.56% 확보",
    "url": "http://www.4th.kr/news/articleView.html?idxno=2118108",
    "source": "4th.kr",
    "published_at": "2026-09-15T16:54:00+09:00",
    "raw_snippet": "거래가 완료되면 증자 후 지분 39.56%를 보유한 최대주주로 올라서 경영권을 확보한다. 이번 거래는 기존... 손창욱 미투온 대표는 \"국내외 서비스 역량과 경험을 갖춘 카카오게임즈와 전략적 파트너가 되어 기쁘다...",
    "origin": "naver_news",
    "metadata": {
      "query": "전략적 투자 지분",
      "naver_link": "http://www.4th.kr/news/articleView.html?idxno=2118108",
      "query_provenance": [
        "전략적 투자 지분"
      ],
      "collection_passes": [
        "initial"
      ]
    }
  },
  {
    "title": "카카오게임즈, 미투온 980억원에 인수..지분 39.56% 확보",
    "url": "http://www.4th.kr/news/articleView.html?idxno=2118108",
    "source": "4th.kr",
    "published_at": "2026-09-15T16:54:00+09:00",
    "raw_snippet": "주당 인수가격은 2842원으로, 이 자금은 유상증자를 통해 미투온에 유입된다. 구주와 신주 대금 납입 완료 예정일은 11월16일이다. 관계기관과의 협의 등 제반 절차 진행 상황에 따라 일정은 변경될 수 있다....",
    "origin": "naver_news",
    "metadata": {
      "query": "인수 완료",
      "naver_link": "http://www.4th.kr/news/articleView.html?idxno=2118108",
      "query_provenance": [
        "인수 완료"
      ],
      "collection_passes": [
        "catchup"
      ]
    }
  },
  {
    "title": "카카오게임즈, 미투온 980억원에 인수..지분 39.56% 확보",
    "url": "http://www.4th.kr/news/articleView.html?idxno=2118108",
    "source": "4th.kr",
    "published_at": "2026-09-15T16:54:00+09:00",
    "raw_snippet": "거래가 완료되면 증자 후 지분 39.56%를 보유한 최대주주로 올라서 경영권을 확보한다. 이번 거래는 기존 최대주주 측의 구주를 인수하고 미투온의 제3자배정 유상증자에 참여하는 방식으로 진행된다. 손창욱 미투온...",
    "origin": "naver_news",
    "metadata": {
      "query": "경영권 인수 완료",
      "naver_link": "http://www.4th.kr/news/articleView.html?idxno=2118108",
      "query_provenance": [
        "경영권 인수 완료"
      ],
      "collection_passes": [
        "catchup"
      ]
    }
  }
]''')


def saved_cluster():
    fixture = Path(__file__).parent / "fixtures/sep16_control_coverage.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))["items"]
    rows += copy.deepcopy(SAVED_COMPONENT_OBSERVATIONS)
    raw = []
    for row in rows:
        row["published_at"] = datetime.fromisoformat(row["published_at"])
        raw.append(NewsItem(**row))
    canonical, _ = _coalesce_recent_canonical_items(raw)
    items = [classify_item(row, load_queries()) for row in canonical]
    primary = next(item for item in items if "980억 규모" in item.item.title)
    return IssueCluster("me2on-equity", primary, items)


class September16AmountRolesTest(unittest.TestCase):
    def test_saved_composite_purchase_has_scoped_roles_and_existing_amount_free_headline(self):
        cluster = saved_cluster()
        facts = material_event_facts(cluster)
        prices = sorted(fact for fact in facts if fact.startswith("price:"))
        self.assertTrue({"price:655억원", "price:701억원", "price:980억원"}.issubset(prices), prices)
        review = _transaction_amount_role_review(cluster, prices)
        self.assertTrue(review["suppress_amount"], review)
        self.assertEqual(review["review_kind"], "evidenced_composite_equity_purchase")
        self.assertEqual(review["buyer"], "카카오게임즈")
        self.assertEqual(review["target"], "미투온")
        self.assertEqual(review["selected_amount_free_url"], "https://dealsite.co.kr/articles/169084")
        self.assertEqual({claim["role"] for claim in review["claims"]},
                         {"combined_equity_total", "old_share_consideration", "new_equity_subscription", "seller_proceeds"})
        # The same source's two captured observations must both survive.
        source = next(item for item in cluster.items if item.item.url == review["selected_amount_free_url"])
        self.assertIn("매매대금은 655억원", source.item.raw_snippet)
        self.assertIn("신주 인수대금 279억원", source.item.raw_snippet)

    def test_amount_free_card_retains_sources_and_never_marks_components_as_total_prices(self):
        cluster = saved_cluster()
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [event_id], result.review_entries)
        self.assertTrue(all(item.item.metadata.get("_publication_amount") == "omit" for item in cluster.items))
        briefing = Briefing(datetime.fromisoformat("2026-09-16T08:10:00+09:00"),
                            list(cluster.items), [], delivery_clusters=[cluster], display_event_ids=[event_id])
        text = render_telegram(briefing)
        payload = json.loads(render_json(briefing))
        self.assertIn("카카오게임즈, 미투온 인수로 판 넓힌다", text)
        self.assertNotIn("980억", text)
        self.assertNotIn("701억", text)
        self.assertNotIn("655억", text)
        self.assertEqual(payload["delivery_card_count"], 1)
        self.assertFalse(any(fact.startswith("price:") for facts in briefing.delivered_event_facts.values() for fact in facts))
        self.assertEqual(len(payload["delivery_cards"][0]["article_ids"]), len(cluster.items))

    def test_unmatched_buyer_cannot_borrow_component_evidence(self):
        cluster = saved_cluster()
        for item in cluster.items:
            if item.item.origin == "dart":
                item.item.metadata["transaction_party_roles"]["buyer"] = ["별도매수기업"]
        prices = sorted(fact for fact in material_event_facts(cluster) if fact.startswith("price:"))
        review = _transaction_amount_role_review(cluster, prices)
        self.assertFalse(review["suppress_amount"], review)
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("conflicting_transaction_amounts", result.review_entries[0].reason_codes)

    def test_two_competing_combined_totals_remain_held(self):
        cluster = saved_cluster()
        original = next(item for item in cluster.items if "2118108" in item.item.url)
        conflicting = copy.deepcopy(original)
        conflicting.item.title = conflicting.item.title.replace("980억원", "1100억원")
        conflicting.item.url = "https://example.com/competing-total"
        cluster.items.append(conflicting)
        event_id = history_event_id(cluster)
        result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
        self.assertEqual(result.public_event_ids, [])
        self.assertIn("conflicting_transaction_amounts", result.review_entries[0].reason_codes)


    def test_component_mentions_without_explicit_combined_transaction_stay_held(self):
        cluster = saved_cluster()
        for item in cluster.items:
            if "2118108" in item.item.url:
                item.item.raw_snippet = "과거 구주 거래 사례를 소개했다. 별도로 유상증자를 검토 중인 회사도 있다."
        prices = ["price:655억원", "price:701억원", "price:980억원"]
        self.assertFalse(_transaction_amount_role_review(cluster, prices)["suppress_amount"])

    def test_buyer_name_prefix_does_not_borrow_subsidiary_purchase(self):
        cluster = saved_cluster()
        for item in cluster.items:
            if item.item.origin == "dart":
                item.item.metadata["transaction_party_roles"]["buyer"] = ["카카오"]
        prices = ["price:655억원", "price:701억원", "price:980억원"]
        self.assertFalse(_transaction_amount_role_review(cluster, prices)["suppress_amount"])

    def test_stale_component_cannot_explain_current_purchase(self):
        cluster = saved_cluster()
        for item in cluster.items:
            if "673697" in item.item.url:
                item.item.published_at = datetime.fromisoformat("2025-09-15T17:00:00+09:00")
        prices = ["price:655억원", "price:701억원", "price:980억원"]
        self.assertFalse(_transaction_amount_role_review(cluster, prices)["suppress_amount"])

    def test_schedule_change_does_not_exempt_amount_conflict_in_next_sentence(self):
        cluster = saved_cluster()
        self.assertFalse(_has_explicit_price_change([cluster]))
        row = cluster.items[0]
        row.item.title = "카카오게임즈, 미투온 인수대금 980억원으로 조정"
        self.assertTrue(_has_explicit_price_change([cluster]))



    def test_amount_free_replacement_cannot_bypass_publisher_clock(self):
        for key in ("202201010900000000000001", "202609050900000000000001"):
            with self.subTest(key=key):
                cluster = saved_cluster()
                replacement = next(item for item in cluster.items if "169084" in item.item.url)
                replacement.item.url = "https://www.thebell.co.kr/free/content/ArticleView.asp?key=" + key
                replacement.item.source = "thebell.co.kr"
                event_id = history_event_id(cluster)
                result = run_pre_send_quality_gate([cluster], selected_event_ids=[event_id])
                self.assertEqual(result.public_event_ids, [])
                self.assertFalse(any(item.item.metadata.get("_publication_primary_url") for item in cluster.items))


    def test_unexplained_seller_amount_remains_held(self):
        cluster = saved_cluster()
        prices = ["price:655억원", "price:701억원", "price:980억원", "price:888억원"]
        self.assertFalse(_transaction_amount_role_review(cluster, prices)["suppress_amount"])


if __name__ == "__main__":
    unittest.main()
