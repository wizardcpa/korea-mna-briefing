from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import datetime
from email.utils import parsedate_to_datetime

from newsclipper.models import NewsItem
from newsclipper.text import clean_html_text, source_from_url


NAVER_ENDPOINT = "https://openapi.naver.com/v1/search/news.json"


class NaverNewsClient:
    def __init__(self, client_id: str | None = None, client_secret: str | None = None) -> None:
        self.client_id = client_id or os.environ.get("NAVER_CLIENT_ID")
        self.client_secret = client_secret or os.environ.get("NAVER_CLIENT_SECRET")

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def fetch(self, query: str, display: int = 100, start: int = 1, sort: str = "date") -> list[NewsItem]:
        if not self.configured:
            raise RuntimeError("NAVER_CLIENT_ID and NAVER_CLIENT_SECRET are required for live mode.")

        params = urllib.parse.urlencode(
            {
                "query": query,
                "display": min(display, 100),
                "start": start,
                "sort": sort,
            }
        )
        request = urllib.request.Request(
            f"{NAVER_ENDPOINT}?{params}",
            headers={
                "X-Naver-Client-Id": self.client_id or "",
                "X-Naver-Client-Secret": self.client_secret or "",
            },
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))

        items: list[NewsItem] = []
        for row in payload.get("items", []):
            original = row.get("originallink") or row.get("link") or ""
            link = row.get("link") or original
            published_at = _parse_pubdate(row.get("pubDate"))
            title = clean_html_text(row.get("title", ""))
            snippet = clean_html_text(row.get("description", ""))
            items.append(
                NewsItem(
                    title=title,
                    url=original or link,
                    source=source_from_url(original or link),
                    published_at=published_at,
                    raw_snippet=snippet,
                    origin="naver_news",
                    metadata={"query": query, "naver_link": link},
                )
            )
        return items


def _parse_pubdate(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None

