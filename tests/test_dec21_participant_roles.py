"""A company joining a bid is not the company being acquired."""
from unittest import TestCase

from newsclipper.target_market import bind_named_cross_border_parties
from tests.test_dec21_cross_border import story


class CrossBorderParticipantRolesTest(TestCase):
    def test_issuer_response_does_not_assign_the_participant_as_target(self):
        rows = [
            story('위메이드, 중국 킹넷 경영권 인수 참여에 "차질없이 진행" 입장 밝혀',
                  '위메이드는 킹넷의 인수 참여와 관련해 입장문을 냈다.'),
            story('새빛게임, 중국 게임 플랫폼 ‘가온게임’ 100억원에 인수 합류에 "절차 지속" 입장',
                  '새빛게임은 가온게임의 합류에도 인수 절차가 예정대로 진행된다고 설명했다.', 2),
        ]
        bind_named_cross_border_parties(rows)
        for row in rows:
            self.assertNotIn("transaction_party_roles", row.item.metadata)

    def test_direct_acquisition_can_bind_a_missing_named_issuer(self):
        row = story("엔씨, 이탈리아 리워드 플랫폼 ‘스크램블리’ 1683억원에 인수",
                    "자회사를 통해 지분 70%를 확보한다. 스크램블리는 이탈리아 밀라노에서 설립됐다.")
        bind_named_cross_border_parties([row])
        self.assertEqual(row.item.metadata["transaction_party_roles"],
                         {"buyer": ["엔씨"], "target": ["스크램블리"]})
