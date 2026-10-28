from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import unittest

from newsclipper.company_extractor import portfolio_finance_rebuttal_evidence
from newsclipper.models import NewsItem
from newsclipper.pipeline import _coalesce_recent_canonical_items


class PortfolioResponseEvidenceTest(unittest.TestCase):
    def actual(self):
        raw=json.loads((Path(__file__).parent/'fixtures/oct28_portfolio_response_observations.json').read_text(encoding='utf-8'))['items']
        return _coalesce_recent_canonical_items([NewsItem(**{**row,'published_at':datetime.fromisoformat(row['published_at'])}) for row in raw])[0]

    def test_actual_response_has_named_subjects_and_same_explicit_finance_claim(self):
        count=0
        for item in self.actual():
            proof=portfolio_finance_rebuttal_evidence(item.title,item.raw_snippet)
            if 'kyeonggi' in item.url:
                self.assertFalse(proof)
                continue
            count+=1
            self.assertTrue(proof,item.title)
            self.assertEqual(proof['claim_signature'],'past-acquisition-actual-borrowing:10000억원')
            self.assertTrue(proof['targets'])
        self.assertEqual(count,4)

    def test_new_deal_or_new_financing_execution_is_not_a_past_response(self):
        snippet='공개매수 완료 후 실제 실행된 차입금은 1조원이라고 설명했다.'
        for title in (
            '하늘PE, 새빛소재 인수 완료…차입금 1조원',
            '하늘PE, 새빛소재 논란 반박…추가 지원 4000억원 집행',
            '하늘PE, 새빛소재 논란 반박…실사 완료',
            '하늘PE, 새빛소재 논란 반박…인수 계약 체결',
        ):
            self.assertFalse(portfolio_finance_rebuttal_evidence(title,snippet),title)
        self.assertFalse(portfolio_finance_rebuttal_evidence('하늘PE, 새빛소재 논란 반박','새빛소재 인수를 검토한다.'))
        self.assertFalse(portfolio_finance_rebuttal_evidence('하늘PE, 새빛소재 논란 반박',snippet+' 실제 차입금은 2조원이라고 밝혔다.'))


if __name__=='__main__':unittest.main()
