import json
from unittest import TestCase

from newsclipper.review_choices import parse_choices


class ReviewChoicesTests(TestCase):
    def setUp(self):
        self.binding = dict(date="2026-12-16", run_id="25", attempt="2", digest="d"*64, test=False)
        self.cards = []
        self.source = []
        for i in range(1, 10):
            title = f"가온전자, 새솔산업 인수…소식 {i}"
            self.cards.append(dict(id=i, event_id=f"deal:{i}", title=title, parties=["가온전자", "새솔산업"],
                                   status="new", deal_status="process", evidence=[]))
            self.source.append(dict(event_id=f"deal:{i}", event_type="mna",
                                    source_links=[dict(origin="naver_news")], material_facts=["price:500억원"]))
        self.packet = dict(**self.binding, schema="ma-review-v1", cards=self.cards,
                           held=[{"id": 10}], prior=[])
        self.one = dict(id=1, keep=2, reason="duplicate", quote="새솔산업")

    def check(self, *holds, **edits):
        payload = dict(**self.binding, schema="ma-review-result-v1", holds=holds, watch=[])
        payload.update(edits)
        return parse_choices(json.dumps(payload).encode(), self.packet, self.source)

    def test_multiple_duplicates_keep_one_and_watch_only_held_candidates(self):
        third = dict(self.one, id=3)
        self.assertEqual(self.check(self.one, third, watch=[10]),
                         {"holds": [self.one, third], "watch": [10]})

    def test_reject_partial_or_stale_responses(self):
        for field, value in (("date", "2026-12-15"), ("run_id", "26"), ("attempt", "1"), ("digest", "changed"),
                             ("test", 0), ("test", True), ("schema", "ma-review-v1"), ("text", "새 기사"),
                             ("watch", [1]), ("watch", [10, 10]), ("watch", [10.0]), ("watch", [11])):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.check(self.one, **{field: value})
        for raw in (b'{}', b'\xff', b'{"a":2,"a":1}', b'['*1100, b' '*65537):
            with self.assertRaises(ValueError):
                parse_choices(raw, self.packet, self.source)

    def test_bound_identifiers_and_no_cycles_or_chains(self):
        for edits in (dict(id=1), dict(id=0), dict(id=10), dict(id=3, keep=False), dict(id=2, keep=1),
                      dict(id=2, keep=3), dict(id=3, keep=3), dict(id=3, keep=10), dict(id=3.0),
                      dict(id=3, new_title="기사 수정"), dict(id=3, quote="인수"), dict(id=3, quote="다른기업")):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.check(self.one, dict(self.one, **edits))
        with self.assertRaises(ValueError):
            self.check(*(dict(self.one, id=i) for i in (1, 3, 4, 5)))

    def test_keep_filings_bundles_and_different_deals(self):
        for fields in (dict(source_links=[dict(origin="dart")]), dict(public_section="주요 공시"),
                       dict(event_ids=["deal:1", "deal:10"]), dict(presentation_kind="affiliate_merger_package"),
                       dict(material_facts=["filing:purchase"]), dict(event_type="startup_funding"),
                       dict(material_facts=["price:300억원"]), dict(material_facts=["status:contract"]),
                       dict(material_facts=["stake-ratio:25"])):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                old = self.source[0]
                self.source[0] = dict(old, **fields)
                try:
                    self.check(self.one)
                finally:
                    self.source[0] = old
        self.cards[1].update(title="가온전자, 다른기업 인수", parties=["가온전자", "다른기업"])
        with self.assertRaises(ValueError):
            self.check(dict(self.one, quote="가온전자"))
        self.cards[1].update(title="가온전자, 새솔산업 인수", parties=self.cards[0]["parties"], deal_status="failed")
        with self.assertRaises(ValueError):
            self.check(self.one)

    def test_shared_issuer_without_other_corroboration_is_insufficient(self):
        for i in (0, 1):
            self.cards[i].update(parties=["가온전자"])
            self.source[i].update(material_facts=[])
        with self.assertRaises(ValueError):
            self.check(dict(self.one, quote="가온전자"))

    def test_explanations_need_matching_evidence(self):
        for title, reason, quote, snippet in (
            ("연말 초대형 M&A 성과에 눈길", "retrospective", "2020년 사업 인수", "2020년 사업 인수 계약 체결"),
            ("기업 인수 3년 만에 첫 기술수출", "retrospective", "3년 만에", ""),
            ("스팩 1510원에 마감…합병 승인 종목 20% 상승", "market_only", "1510원에 마감", ""),
            ("앵커기업, 스타트업 투자 유치까지 돕는다", "support_only", "투자 유치까지 돕는다", ""),
            ('"금융사 합병 추진 즉각 중단"', "demand_only", "합병 추진 즉각 중단", "도의회의 입장이다.")):
            with self.subTest(reason=reason):
                self.cards[0].update(title=title, snippet=snippet)
                choice = dict(id=1, reason=reason, quote=quote)
                self.assertEqual(self.check(choice)["holds"], [choice])
                with self.assertRaises(ValueError):
                    self.check(dict(choice, quote=quote+"없는 말"))
        self.cards[0].update(title="금융사 합병 추진 중단", snippet="양사가 최종 발표했다.")
        with self.assertRaises(ValueError):
            self.check(dict(id=1, reason="demand_only", quote="합병 추진 중단"))
        self.cards[0].update(title="신규 인수 계약 체결로 주가 상승")
        with self.assertRaises(ValueError):
            self.check(dict(id=1, reason="market_only", quote="주가"))

    def test_repeat_requires_prior_evidence_and_no_new_milestone(self):
        self.cards[0].update(title="가온전자, 인적분할 완료")
        row = dict(id=1, reason="repeated", quote="가온전자, 인적분할")
        with self.assertRaises(ValueError):
            self.check(row)
        self.packet["prior"].append(dict(date="2026-12-15", titles=["가온전자, 인적분할 마무리"]))
        self.assertEqual(self.check(row)["holds"], [row])
        self.cards[0].update(status="updated")
        with self.assertRaises(ValueError):
            self.check(row)
