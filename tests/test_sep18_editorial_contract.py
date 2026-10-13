"""The archived replay must reject the defects found by independent reading."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from scripts.replay_saved_collection import editorial_checks


class EditorialContractTest(unittest.TestCase):
    def group(self, name):
        golden = json.loads((Path(__file__).parent / 'fixtures/sep18_editorial_expectations.json').read_text(encoding='utf-8'))
        return {'groups': [g for g in golden['groups'] if g['name'] == name]}

    def check(self, name, cards, *, events=None, facts=None, sent=None, recorded=None):
        golden = self.group(name)
        self.assertEqual(len(golden['groups']), 1)
        return editorial_checks(golden, cards, events or [], facts or {}, sent or {}, recorded or {})

    def test_missing_kb_article_is_a_failure_even_when_no_bad_parties_are_visible(self):
        name = 'kb-indonesia-internal-reorganization-recovered'
        self.assertFalse(self.check(name, [])[name + ':card_count'])
        card = {'event_id':'kb','title':'KB국민은행, KB데이터시스템 인도네시아 지분 95.1% 인수 추진',
                'public_section':'기업재편','deal_status':'process',
                'transaction_parties':['KB국민은행','KB데이터시스템인도네시아']}
        self.assertTrue(all(self.check(name, [card]).values()))
        card['transaction_parties'] = ['KB국민은행','인도네시아','직접']
        result = self.check(name, [card])
        self.assertFalse(result[name + ':required_transaction_parties'])
        self.assertFalse(result[name + ':forbidden_transaction_parties'])

    def test_retrospective_reclassification_must_fix_both_card_and_history_facts(self):
        name = 'sejong-retrospective-governance-analysis'
        card = {'event_id':'sejong','title':'[세종메디칼 미스터리] 수상한 경영권 매각',
                'public_section':'지배구조·상속·승계','story_role':'analysis','deal_status':'unknown'}
        self.assertTrue(all(self.check(name, [card]).values()))
        for layer in ('facts','sent','recorded'):
            with self.subTest(layer=layer):
                self.assertFalse(self.check(name, [card], **{layer:{'sejong':['stage:ongoing']}})[name + ':supported_facts'])
        wrong = dict(card, public_section='국내 M&A', story_role='transaction', deal_status='process')
        result = self.check(name, [wrong])
        self.assertFalse(result[name + ':section'])
        self.assertFalse(result[name + ':story_role'])
        self.assertFalse(result[name + ':supported_status'])

    def test_group_name_substitution_and_hidden_full_names_do_not_pass(self):
        name = 'enhance-investor-legal-entities-preserved'
        card = {'event_id':'enhance','title':'인핸스, 512억 시리즈C 유치','public_section':'스타트업·IPO',
                'related_companies':['포스코기술투자','LG CNS'],
                'display_metadata':['시리즈 C','관련 회사: 포스코기술투자, LG CNS']}
        self.assertTrue(all(self.check(name, [card]).values()))
        wrong = deepcopy(card)
        wrong['display_metadata'] = ['관련 회사: 포스코, LG']
        self.assertFalse(self.check(name, [wrong])[name + ':metadata_meaning_preserved'])
        wrong['related_companies'] = ['포스코','LG']
        result = self.check(name, [wrong])
        self.assertFalse(result[name + ':required_related_companies'])
        self.assertFalse(result[name + ':forbidden_related_companies'])

    def test_hiding_an_unproven_attachment_is_insufficient_if_the_events_stay_merged(self):
        name = 'unproven-dabolink-terra-filing-link-separated'
        card = {'event_id':'dabo','title':'다보링크 - 계약체결','public_section':'주요 공시'}
        events = [{'event_id':'dabo','source_links':[{'url':'https://dart.fss.or.kr/?rcpNo=20260917900374'}]},
                  {'event_id':'terra','source_links':[{'url':'https://dart.fss.or.kr/?rcpNo=20260917000340'}]}]
        self.assertTrue(all(self.check(name, [card], events=events).values()))
        events[1]['event_id'] = 'dabo'
        self.assertFalse(self.check(name, [card], events=events)[name + ':separate_events_including_held'])
        self.assertFalse(self.check(name, [card], events=events[:1])[name + ':separate_events_including_held'])

    def test_suppressed_candidate_requires_history_and_correct_internal_facts(self):
        golden = {'groups': [{'name': 'repeat', 'title_contains_any': ['홈플러스'],
            'card_count': 0, 'candidate_source_urls': ['666206'],
            'candidate_status': 'unchanged', 'candidate_required_parties': ['홈플러스'],
            'candidate_forbidden_facts': ['status:failed']}]}
        event = {'event_id': 'homeplus', 'status': 'unchanged',
            'transaction_parties': ['홈플러스'], 'material_facts': ['stage:ongoing'],
            'source_links': [{'url': 'https://example.test/666206'}]}
        check = lambda events: editorial_checks(golden, [], events, {}, {}, {})
        self.assertTrue(all(check([event]).values()))
        self.assertFalse(check([])['repeat:candidate_preserved'])
        self.assertFalse(check([dict(event, status='held')])['repeat:candidate_history_status'])
        self.assertFalse(check([dict(event, transaction_parties=['분리'])])['repeat:candidate_subject'])
        self.assertFalse(check([dict(event, material_facts=['status:failed'])])['repeat:candidate_supported_facts'])


if __name__ == '__main__':
    unittest.main()
