import unittest
from datetime import datetime, timedelta, timezone

from newsclipper.classifier import classify_item, is_relevant
from newsclipper.config import load_queries
from newsclipper.editorial_updates import bind_corrected_payment_schedules, bind_superseded_loi_questions, loi_receipt
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.issues import IssueCluster
from newsclipper.models import NewsItem
from newsclipper.renderers import _telegram_delivered_facts, _telegram_supplement_entries, delivery_cluster_title, public_cluster_section, select_telegram_delivery_event_ids


class EditorialUpdatesTest(unittest.TestCase):
    day = datetime(2026, 11, 26, 9, tzinfo=timezone(timedelta(hours=9)))

    def article(self, title, snippet="", hours=0):
        return NewsItem(title, "https://news.example/" + str(hours), "기사", self.day + timedelta(hours=hours), snippet)

    def cluster(self, *rows):
        values = [classify_item(row, load_queries()) for row in rows]
        return IssueCluster("test", values[0], values)

    def test_later_company_confirmation_replaces_earlier_unanswered_request(self):
        question = self.article('홈플러스 노조 "인수의향서 접수 확인 안 돼"…사측 답변 요구')
        other = self.article('다른기업 노조 "인수의향서 접수 확인 안 돼"')
        confirmed = self.article("홈플러스, 인수의향서 접수 재확인…노조, M&A 협력키로",
                                 "매각주관사를 통해 공식적으로 접수를 재확인했다.", 5)
        later_question = self.article(question.title, hours=7)
        bind_superseded_loi_questions([question, other, confirmed, later_question])
        self.assertFalse(is_relevant(question, classify_item(question, load_queries())))
        self.assertNotIn("_loi_question_superseded", other.metadata)
        self.assertNotIn("_loi_question_superseded", later_question.metadata)
        cluster = self.cluster(question, confirmed)
        self.assertEqual(delivery_cluster_title(cluster), confirmed.title)
        self.assertIn("status:loi-receipt-confirmed", material_event_facts(cluster))
        entries = _telegram_supplement_entries(cluster.items[-1], related_companies=["목적", "정상기업"])
        self.assertIn("관련 회사: 정상기업", dict(entries))

    def test_receipt_inquiry_is_not_positive_confirmation(self):
        for ending in ("확인되지 않아", "확인할 수 없다", "확인 나서…주관사에 질의", '확인" 요청', "확인?"):
            with self.subTest(ending=ending):
                self.assertNotEqual(loi_receipt("홈플러스, 인수의향서 접수 " + ending)[1], "confirmed")

    def test_regulatory_announcements_have_scoped_identity(self):
        titles = ["금감원, 공개매수 공시 심사 내실화", "개인정보위, 대한항공·지마켓 기업결합 개인정보 이전 실태 점검"]
        events = [self.cluster(self.article(title)) for title in titles]
        self.assertTrue(all(public_cluster_section(c) == "법·제도" for c in events))
        self.assertNotEqual(history_event_id(events[0]), history_event_id(events[1]))

    def test_review_with_company_denial_does_not_confirm_sale_or_price(self):
        row = self.article("[단독] 완성차 부품사 ‘라이쏠’ 매각 검토",
                           "라이쏠 최대주주 측이 매각 주관사로 삼정KPMG를 선정했다. 추산 500억원. 라이쏠 측은 매각을 진행하는 것은 아니라고 밝혔다.")
        cluster = self.cluster(row)
        # The publisher's headline stays; the denial is a visible supplement.
        self.assertEqual(delivery_cluster_title(cluster), "완성차 부품사 ‘라이쏠’ 매각 검토")
        facts = material_event_facts(cluster)
        entries = dict(_telegram_supplement_entries(cluster.representative, evidence_facts=facts))
        self.assertEqual(entries.get("회사 측 매각 진행 부인"), {"status:company-denied-sale"})
        self.assertFalse(any(v.startswith("price:") for v in facts))

    def test_corrected_payment_schedule_requires_matching_consideration(self):
        row = self.article("드림인사이트 - [기재정정]최대주주변경을수반하는주식양수도계약체결")
        row.origin = "dart"
        row.metadata.update(dart_is_correction=True, dart_detail_status="ok", transaction_value="18,000,000,000",
                            dart_report_family="최대주주변경을수반하는주식양수도계약체결")
        evidence = self.article("드림인사이트 지분 41.73% 양도 일정 두 차례로 분할",
                                "총 양수도 대금은 180억원이다. 1차 잔금 95억원은 26일, 2차 잔금 80억원은 12월 1일 지급할 예정이다.", 8)
        bind_corrected_payment_schedules([row, evidence])
        cluster = self.cluster(row)
        title = delivery_cluster_title(cluster)
        self.assertIn("12월 1일 80억원", title)
        expected = {"condition:payment-schedule:" + row.metadata["_corrected_payment_schedule"]["label"]}
        self.assertEqual(material_event_facts(cluster), expected)
        self.assertEqual(_telegram_delivered_facts(cluster), expected)
        self.assertNotIn("계약 체결", dict(_telegram_supplement_entries(cluster.representative, title=title)))
        event_id = history_event_id(cluster)
        def select_with_delta(delta):
            return select_telegram_delivery_event_ids(
                [cluster], display_event_ids=[event_id], event_statuses={event_id: "updated"},
                event_fact_deltas={event_id: list(delta)},
            )

        self.assertEqual(select_with_delta(expected), [event_id])
        self.assertEqual(select_with_delta([]), [])
        self.assertEqual(select_with_delta({"condition:payment-schedule:다른 일정"}), [])
        row.metadata["transaction_value"] = "19,000,000,000"
        bind_corrected_payment_schedules([row, evidence])
        self.assertNotIn("_corrected_payment_schedule", row.metadata)

    def test_concrete_gift_retains_governance_identity(self):
        row = self.article("아모레퍼시픽 후계 승계에 무슨 일이…차녀 서호정, 장녀 지분 추월",
                           "이번 증여만으로 경영권 승계가 가시화됐다고 보기는 어렵다.")
        cluster = self.cluster(row)
        self.assertEqual(public_cluster_section(cluster), "지배구조·상속·승계")
        self.assertIn("governance:", history_event_id(cluster))
        self.assertEqual(delivery_cluster_title(cluster), row.title)
        self.assertIn("오너 일가 지분 증여", dict(_telegram_supplement_entries(cluster.representative)))
