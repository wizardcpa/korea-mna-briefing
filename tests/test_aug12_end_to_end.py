from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from newsclipper.models import NewsItem
from newsclipper.pipeline import run_pipeline


KST = timezone(timedelta(hours=9))
FIXED_NOW = datetime(2026, 8, 12, 8, 10, tzinfo=KST)


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz: timezone | None = None) -> datetime:
        if tz is None:
            return FIXED_NOW.replace(tzinfo=None)
        return FIXED_NOW.astimezone(tz)


def _article(title: str, snippet: str, suffix: str) -> NewsItem:
    return NewsItem(
        title=title,
        url=f"https://example.com/aug12-e2e-{suffix}",
        source="example.com",
        published_at=datetime(2026, 8, 12, 8, 2, tzinfo=KST),
        raw_snippet=snippet,
        origin="naver_news",
    )


class August12EndToEndTest(unittest.TestCase):
    def test_recovered_deals_render_while_non_deals_stay_out(self) -> None:
        items = [
            _article(
                "한국투자금융지주, '카디프생명' 품는다",
                "카디프생명 인수를 위한 SPA 체결을 앞두고 있다.",
                "cardif",
            ),
            _article(
                "노랑통닭 재매각 시동…BDA파트너스 주관사 선정",
                "노랑푸드는 매각 주관사로 BDA파트너스를 선정했다.",
                "norang",
            ),
            _article(
                "'8300억 빅딜' 에이치라인해운, SW해운에 석탄 수송 사업부 넘긴다",
                "석탄 수송 사업부를 8291억원에 포괄 양도한다.",
                "hline",
            ),
            _article(
                "오픈AI, IPO 본격 시동…70억달러 규모 지분 매각 완료",
                "임직원 보유 구주를 투자자에게 매각한 세컨더리 거래다.",
                "openai",
            ),
            _article(
                "보험사 M&A 판 커졌다…KDB·예별·롯데 '결국 자본 싸움'",
                "여러 보험사 매각 후보를 묶어 분석했다.",
                "roundup",
            ),
            _article(
                "페트리코, 커피베이 상표권 인수",
                "커피베이 상표권만 양수했다.",
                "trademark",
            ),
        ]

        with (
            tempfile.TemporaryDirectory() as directory,
            patch(
                "newsclipper.pipeline.collect_live_items",
                return_value=items,
            ),
            patch("newsclipper.pipeline.datetime", _FixedDatetime),
        ):
            briefing, outputs = run_pipeline(
                "live",
                Path(directory),
                # Freeze the collection clock at the fixture date so this
                # recovery/rendering regression never depends on the date the
                # suite happens to run.
                since_hours=24,
            )
            telegram = outputs["telegram"].read_text(encoding="utf-8")

        self.assertIn("카디프생명", telegram)
        self.assertIn("노랑통닭", telegram)
        self.assertIn("에이치라인해운", telegram)
        self.assertIn("8300억", telegram.replace(",", ""))
        self.assertNotIn("aug12-e2e-openai", telegram)
        self.assertNotIn("aug12-e2e-roundup", telegram)
        self.assertNotIn("aug12-e2e-trademark", telegram)
        self.assertEqual(len(briefing.items), 3)


if __name__ == "__main__":
    unittest.main()
