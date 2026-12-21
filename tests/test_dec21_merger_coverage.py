"""A filed merger decision should keep its evidence across sections."""
from datetime import datetime
from unittest import TestCase
from urllib.parse import quote

from newsclipper.classifier import classify_item
from newsclipper.config import load_queries
from newsclipper.event_history import history_event_id, material_event_facts
from newsclipper.merger_coverage import matches_merger_decision
from newsclipper.models import Briefing, NewsItem
from newsclipper.preflight import run_daily_preflight
from newsclipper.renderers import _cluster_to_dict, render_telegram
from newsclipper.transaction_dossiers import internal_merger_terms, partition_transactions


ACTOR, TARGET = "한빛서비스", "한빛쇼핑지주"
DAY = datetime.fromisoformat("2026-12-21T08:00:00+09:00")
SCOPE = "2027-02-23:1/0"


class FiledMergerCoverage(TestCase):
    queries = load_queries()

    def news(self, title, snippet=""):
        return classify_item(NewsItem(title, "https://example.org/" + quote(title), "example.org",
                                      DAY, snippet), self.queries)

    def filing(self, issuer=ACTOR, target=TARGET, ratio="0.0", with_label=False):
        n = "20261218000101" if issuer == ACTOR else "20261218000102"
        roles = dict(merger_party=[target])
        if issuer == ACTOR:
            roles.update(surviving_company=(["업종"] if with_label else []) + [ACTOR], dissolving_company=[TARGET])
        parties = [issuer, target] + (["업종"] if with_label else [])
        fields = dict(parties=list(parties), effective_date="2027년 02월 23일", target=target,
                      merger_ratio=f"(주){ACTOR} : (주){TARGET} = 1.000 : {ratio}")
        return classify_item(NewsItem(
            issuer + " - 주요사항보고서(회사합병결정)", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + n,
            "dart", DAY, origin="dart", metadata=dict(
                dart_detail_status="ok", receipt_no=n, transaction_type="merger", transaction_party_roles=roles,
                transaction_parties=list(parties), companies=list(parties), transaction_material_fields=fields,
                internal_reorganization=True,
            )), self.queries)

    def test_decision_and_its_analysis_share_a_single_filing_bound_card(self):
        rows = [self.filing(), self.filing(TARGET, ACTOR),
                self.news("한빛서비스, 한빛쇼핑지주 흡수합병 결정…빛솔·새별 자회사로",
                          "앞서 한빛쇼핑 지분 공개매수와 주식교환을 마쳤다."),
                self.news("한빛서비스 한빛쇼핑지주 흡수합병 결정"),
                self.news("별빛·새별 품는다...한빛서비스, 쇼핑지주 흡수합병"),
                self.news("한빛그룹, 쇼핑지주 흡수합병…지배구조 개편", "한빛서비스가 한빛쇼핑지주를 흡수합병한다."),
                self.news("한빛쇼핑 지배구조 개편 마무리…한빛서비스 실익은",
                          "합병비율은 1대 0으로 한빛서비스가 한빛쇼핑지주의 의무를 승계한다.")]
        cluster, = run_daily_preflight(rows).clusters
        self.assertEqual({r.item.url for r in rows}, {r.item.url for r in cluster.items})
        event = history_event_id(cluster)
        self.assertTrue(event.endswith(SCOPE))
        # Legacy follow-up consolidation can add a commentary item after the
        # original source binding. The two dated disclosures still agree.
        key = rows[-1].item.metadata.pop("_transaction_leg")
        facts = material_event_facts(cluster)
        self.assertNotIn("status:tender-offer", facts)
        self.assertEqual(internal_merger_terms(cluster, rows[2].item.title), "합병비율 1대 0 · 합병기일 2027.02.23")
        rows[-1].item.metadata["_transaction_leg"] = key
        briefing = Briefing(DAY, cluster.items, [], delivery_clusters=[cluster],
                            display_event_ids=[event], event_facts={event: sorted(facts)})
        text = render_telegram(briefing)
        self.assertIn("합병비율 1대 0 · 합병기일 2027.02.23", text)
        self.assertEqual(text.count("원문 열기"), 1)
        self.assertEqual(text.count("dart.fss.or.kr"), 2)
        self.assertIn(rows[-1].item.url, text)
        self.assertTrue(any(f.startswith("deal-field:merger-ratio:") for f in briefing.delivered_event_facts[event]))
        card = _cluster_to_dict(cluster, briefing=briefing)
        self.assertIn("합병비율 1대 0 · 합병기일 2027.02.23", card["display_metadata"])
        self.assertEqual({entry["url"] for entry in card["source_links"]}, {r.item.url for r in rows})

    def test_other_development_or_inconsistent_terms_are_separate(self):
        for title, lead in [
            ("한빛서비스, 한빛쇼핑지주 흡수합병 완료", ""),
            ("한빛서비스, 한빛쇼핑지주 흡수합병 비율 변경", ""),
            ("한빛서비스, 한빛쇼핑지주 흡수합병 반대", ""),
            ("다른한빛서비스, 쇼핑지주 흡수합병", ""),
            ("한빛서비스, 다른쇼핑지주 흡수합병", ""),
            ("한빛서비스, 다른쇼핑지주 흡수합병", "한빛서비스가 한빛쇼핑지주를 흡수합병한 뒤 두 번째다."),
            ("한빛쇼핑지주, 한빛서비스 흡수합병", "한빛서비스가 한빛쇼핑지주를 흡수합병한다는 보도에 반박했다."),
            ("한빛서비스, 한빛쇼핑지주 흡수합병", "합병 비율은 1대 0.8"),
            ("한빛서비스, 한빛쇼핑지주 흡수합병", "합병기일은 2월 24일이다."),
            ("한빛서비스, 한빛쇼핑지주 흡수합병", "합병기일: 2027.02.26"),
            ("한빛쇼핑 지배구조 개편 마무리…한빛서비스 실익은", "한빛쇼핑지주에 자금 지원."),
        ]:
            with self.subTest(title=title, lead=lead):
                self.assertFalse(matches_merger_decision(title, ACTOR, TARGET, lead=lead, scope=SCOPE))

    def test_ambiguous_filings_cannot_use_a_shared_abbreviation(self):
        rows = [self.filing(), self.filing(ratio="0.58"), self.news("한빛서비스, 쇼핑지주 흡수합병 결정")]
        rest, legs = partition_transactions(rows)
        self.assertFalse(legs)
        self.assertCountEqual(rest, rows)

    def test_form_label_cannot_become_a_survivor_or_receipt_party(self):
        row = self.filing(with_label=True)
        self.assertEqual(row.item.metadata["transaction_party_roles"]["surviving_company"], [ACTOR])
        cluster, = run_daily_preflight([row]).clusters
        self.assertNotIn("업종", history_event_id(cluster))
        self.assertNotIn("party:업종", material_event_facts(cluster))
        self.assertIn(TARGET, history_event_id(cluster))
