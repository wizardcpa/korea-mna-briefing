import json
import unittest
from datetime import datetime
from pathlib import Path

from newsclipper.classifier import classify_item
from newsclipper.company_extractor import (
    attach_companies,
    business_unit_transaction_evidence,
    headline_personnel_change_subject,
    headline_primary_transaction_clause,
    is_plausible_transaction_entity,
    regulatory_acquisition_parties,
)
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id
from newsclipper.issues import cluster_items, issue_key, transaction_scope_conflict
from newsclipper.models import NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.quality_gate import run_pre_send_quality_gate
from newsclipper.renderers import (
    _cluster_transaction_parties,
    _telegram_cluster_lines,
    _telegram_cluster_related_companies,
)


class Oct20IdentityValidationTests(unittest.TestCase):
    def article(self, title, snippet="", index=0):
        return classify_item(NewsItem(
            title=title, raw_snippet=snippet,
            url=f"https://example.com/oct20-identity/{index}",
            source="example.com", origin="naver_news",
            published_at=datetime.fromisoformat("2026-10-19T12:00:00+09:00"),
        ), load_queries())

    def test_personnel_subject_is_company_in_both_name_orders(self):
        for title, subject in (
            ("문학동네 김소영 공동대표 돌연 사임... 지분 매각 추진 때문?", "문학동네"),
            ('문학동네 김소영 대표 사임…"대주주 매각 항의 차원일 것"', "문학동네"),
            ("김소영 문학동네 공동대표 사임…최대주주 지분 매각 이후", "문학동네"),
            ("푸른출판 박민수 공동대표 퇴임…지분 매각에 반발", "푸른출판"),
            ("박민수 푸른출판 대표 사퇴…주주 갈등", "푸른출판"),
            ("정우성 사임·이정재 지분 매각…아티스트스튜디오, 2년 만에 사명 변경", "아티스트스튜디오"),
        ):
            with self.subTest(title=title):
                self.assertEqual(headline_personnel_change_subject(title), subject)
                item=self.article(title)
                self.assertEqual(item.item.metadata["companies"], [subject])
                self.assertNotIn("사임", issue_key(item))
                self.assertFalse(item.item.metadata.get("transaction_party_roles"))

    def test_personnel_coverage_clusters_by_company_actor_and_event(self):
        articles=[
            self.article("문학동네 김소영 공동대표 돌연 사임... 지분 매각 추진 때문?",index=1),
            self.article('문학동네 김소영 대표 사임…"대주주 매각 항의 차원일 것"',index=2),
            self.article("김소영 문학동네 공동대표 사임…최대주주 지분 매각 이후",index=3),
        ]
        self.assertEqual(len(cluster_items(articles)),1)
        acquisition=self.article("문학동네 경영권 매각 우선협상대상자 선정",index=4)
        another=self.article("문학동네 박민수 대표 사퇴…주주 갈등",index=5)
        self.assertTrue(transaction_scope_conflict(articles[0], acquisition))
        self.assertTrue(transaction_scope_conflict(articles[0], another))
        self.assertEqual(len(cluster_items([*articles,acquisition,another])),3)

    def test_executive_quote_and_takeover_remain_transactions(self):
        for title in (
            '푸른출판 박민수 대표 "한빛미디어 인수 계약 체결"',
            "푸른출판, 한빛미디어 인수 계약 체결…기존 대표 사임",
        ):
            self.assertEqual(headline_personnel_change_subject(title),"")
        self.assertTrue(is_plausible_transaction_entity("카카오",title="카카오 지분 매각"))
        self.assertFalse(is_plausible_transaction_entity("김소영",title="문학동네 김소영 대표 사임"))
        for value in ("보험", "전통보험", "잔여지분", "거래년도", "양도연도"):
            self.assertFalse(is_plausible_transaction_entity(value), value)
        for value in ("푸른보험", "새봄사업부", "손창욱 외 8인", "케이엔더블유 (KNW CO., LTD.)"):
            self.assertTrue(is_plausible_transaction_entity(value), value)

    def test_mixed_sale_headlines_share_primary_target_and_preserve_source(self):
        titles=(
            "중앙일보 인수 우선협상자에 다우키움…JTBC 매각 공고는 내달로",
            "중앙일보 우선협상대상자 선정…JTBC는 매각 공고 11월로 연기",
            "중앙일보 매각은 속도…JTBC는 매각 공고 11월로 연기",
        )
        articles=[self.article(t,index=i) for i,t in enumerate(titles)]
        for item,title in zip(articles,titles):
            self.assertEqual(item.item.title,title)
            self.assertNotIn("JTBC",item.item.metadata["primary_event_title"])
            self.assertEqual(item.item.metadata["transaction_party_roles"]["target"],["중앙일보"])
        self.assertEqual(len(cluster_items(articles)),1)
        separate=self.article("JTBC 매각 공고 다음 달로 연기",index=3)
        self.assertEqual(len(cluster_items([*articles,separate])),2)
        self.assertEqual(
            headline_primary_transaction_clause("한빛전자, 푸른테크 인수…방산사업 강화"),
            "한빛전자, 푸른테크 인수…방산사업 강화",
        )

    def test_named_process_and_subsidiary_merger_recover_roles(self):
        burger=self.article("버거킹 예비입찰 마감, 국내외 원매자 복수 참여",
                            "어피니티가 매각을 추진한다.")
        self.assertEqual(burger.item.metadata["transaction_party_roles"]["target"],["버거킹"])
        merger=self.article(
            "알테오젠, 신주 발행해 자회사 흡수합병…사업 효율화",
            "알테오젠은 종속회사인 알테오젠바이오로직스를 소규모합병 형태로 흡수합병한다고 공시했다.")
        self.assertEqual(merger.item.metadata["transaction_party_roles"]["dissolving_company"],
                         ["알테오젠바이오로직스"])
        self.assertFalse(history_event_id(cluster_items([merger])[0]).startswith("event:article:"))

    def test_all_relevant_archived_observations_form_one_business_transfer(self):
        fixture=json.loads((Path(__file__).parent/"fixtures/oct20_business_unit_observations.json").read_text(encoding="utf-8"))
        articles=[]
        for row in fixture:
            row["published_at"]=datetime.fromisoformat(row["published_at"]) if row["published_at"] else None
            articles.append(classify_item(NewsItem(**row),load_queries()))
        result=run_daily_preflight(articles)
        unit_id = "event:ownership-transfer:현대위아방산특수사업부"
        unit_clusters = [c for c in result.clusters if history_event_id(c) == unit_id]
        self.assertEqual(len(unit_clusters),1)
        self.assertGreaterEqual(len(fixture),37)
        self.assertEqual(len(unit_clusters[0].items),len(fixture)-1)
        self.assertTrue(any("1728319" in article.item.url for article in unit_clusters[0].items))
        # The remaining source actually misspells the seller as 현대위와.
        # Do not turn a text similarity guess into a global corporate alias.
        other = [c for c in result.clusters if c not in unit_clusters]
        self.assertEqual(len(other),1)
        self.assertIn("현대위와",other[0].representative.item.title)
        gate = run_pre_send_quality_gate(
            result.clusters, selected_event_ids=[history_event_id(c) for c in result.clusters],
        )
        self.assertEqual(gate.public_event_ids,[unit_id])
        # The 36 reports repeat product/strategy words such as 전차 and 열관리.
        # Repeated headline occurrences do not make them transaction parties.
        unit_cluster = unit_clusters[0]
        self.assertEqual(set(_cluster_transaction_parties(unit_cluster)), {"현대위아", "현대로템"})
        self.assertEqual(_telegram_cluster_related_companies(unit_cluster), [])
        card = "\n".join(_telegram_cluster_lines(unit_cluster, 1, True))
        self.assertNotIn("관련 회사:", card)
        self.assertIn("현대로템", card)
        self.assertIn("현대위아", card)

    def test_business_units_of_same_owner_and_buyer_remain_distinct(self):
        defence=self.article("한빛전자, 푸른테크 방산사업 3584억원에 인수",
            "한빛전자는 푸른테크의 특수사업부(방산사업)를 인수한다.",index=1)
        rail=self.article("한빛전자, 푸른테크 철도사업 3584억원에 인수",
            "한빛전자는 푸른테크의 특수사업부(철도사업)를 인수한다.",index=2)
        other_owner=self.article("한빛전자, 새봄테크 방산사업 3584억원에 인수",
            "한빛전자는 새봄테크의 특수사업부(방산사업)를 인수한다.",index=3)
        self.assertEqual(len(run_daily_preflight([defence,rail,other_owner]).clusters),3)
        unrelated=business_unit_transaction_evidence(
            "한빛전자, 동원그룹 인수 검토", "과거 푸른테크의 특수사업부를 매각했다.")
        self.assertEqual(unrelated,{})

    def test_current_seller_clause_resolves_buyer_but_past_background_does_not(self):
        title = "푸른테크, 방산사업 3584억원에 매각…신사업 집중"
        current = "이번 거래는 사업부의 영업자산과 부채 등 사업 전반을 한빛전자에 넘기는 방식이다."
        self.assertEqual(business_unit_transaction_evidence(title, current)["buyer"], "한빛전자")
        self.assertEqual(business_unit_transaction_evidence(
            title, "지난해 별도 사업을 한빛전자에 넘겼다."), {})
        seller_only = cluster_items([self.article(title, current)])[0]
        self.assertEqual(set(_cluster_transaction_parties(seller_only)), {"푸른테크", "한빛전자"})
        self.assertEqual(_telegram_cluster_related_companies(seller_only), ["한빛전자"])
        self.assertIn(
            "관련 회사: 한빛전자",
            "\n".join(_telegram_cluster_lines(seller_only, 1, True)),
        )

    def test_actual_dart_schema_label_is_quarantined_before_identity(self):
        row = json.loads((Path(__file__).parent/"fixtures/oct20_dart_schema_party.json").read_text(encoding="utf-8"))
        row["published_at"] = datetime.fromisoformat(row["published_at"])
        article = classify_item(NewsItem(**row), load_queries())
        self.assertEqual(article.item.metadata["dart_rejected_schema_parties"], ["거래년도"])
        self.assertNotIn("seller", article.item.metadata["transaction_party_roles"])
        self.assertIn("대유플러스자산관리", article.item.metadata["transaction_parties"])
        event_id = history_event_id(cluster_items([article])[0])
        self.assertNotIn("거래년도", event_id)
        self.assertNotIn("event:article:", event_id)
        cluster = cluster_items([article])[0]
        self.assertEqual(_telegram_cluster_related_companies(cluster), ["대유플러스자산관리"])
        self.assertEqual(len(_cluster_transaction_parties(cluster)), 2)

    def test_dart_issuer_spelling_requires_official_context_and_exact_suffix(self):
        def filing(*, origin="dart", candidate="에이비솔루션", references=True):
            item = NewsItem(
                title="AB솔루션 - 주요사항보고서(회사합병결정)",
                url="https://example.com/issuer-spelling",
                source="OpenDART", origin=origin,
                metadata={
                    "corp_code": "12345678", "transaction_type": "merger",
                    "transaction_party_roles": {"surviving_company": [candidate]},
                    "entity_refs": [{
                        "name": "AB솔루션", "entity_id": "dart:12345678",
                        "role": "issuer", "kind": "company",
                        "identifiers": {"dart_corp_code": "12345678"},
                    }] if references else [],
                },
            )
            attach_companies(item)
            return item.metadata["entity_refs"]

        linked = filing()
        self.assertEqual([ref["entity_id"] for ref in linked], ["dart:12345678"] * 2)
        for options in (
            {"origin": "naver_news"},
            {"references": False},
            {"candidate": "에이비솔루션자산관리"},
            {"candidate": "에이씨솔루션"},
        ):
            self.assertFalse(any(
                ref["name"] == options.get("candidate", "에이비솔루션")
                for ref in filing(**options)
            ), options)

    def test_current_shareholder_review_keeps_acquisition_identity(self):
        title = "[이슈] '대출비교 플랫폼' 핀다, 핀테크 최초로 저축은행 품나"
        snippet = ("금융위원회는 지난 16일 안건소위원회에서 핀다의 대원저축은행 인수를 위한 "
                   "대주주 변경 심사 승인안을 통과시켰다.")
        self.assertEqual(regulatory_acquisition_parties(title, snippet), ("핀다", "대원저축은행"))
        article = self.article(title, snippet, index=90)
        self.assertEqual(set(article.item.metadata["companies"]), {"핀다", "대원저축은행"})
        self.assertEqual(article.item.metadata["transaction_party_roles"],
                         {"buyer": ["핀다"], "target": ["대원저축은행"]})
        # An approval stage must not force a fresh standalone regulatory ID.
        article.stage = "공정위/규제"
        article.story_role = "regulatory"
        self.assertEqual(history_event_id(cluster_items([article])[0]),
                         "event:deal:대원저축은행|핀다|acquisition")
        for unrelated_title, unrelated_snippet in (
            (title, snippet.replace("지난 16일", "지난해")),
            (title, snippet.replace("금융위원회는", "다른 거래 사례에서 금융위원회는")),
            ("푸른금융, 한빛저축은행 인수 추진", snippet),
            ("핀다, 한빛저축은행 인수 추진", snippet),
        ):
            with self.subTest(title=unrelated_title, snippet=unrelated_snippet):
                self.assertIsNone(regulatory_acquisition_parties(unrelated_title, unrelated_snippet))
        self.assertEqual(
            regulatory_acquisition_parties(
                "새봄금융, 저축은행 인수 승인 기대",
                "금융위는 새봄금융의 푸른저축은행 인수를 위한 대주주 변경 승인안을 의결했다.",
            ), ("새봄금융", "푸른저축은행"),
        )


if __name__=="__main__":
    unittest.main()
