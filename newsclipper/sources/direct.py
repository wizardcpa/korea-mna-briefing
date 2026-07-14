from __future__ import annotations

import re
import urllib.parse
import urllib.request
from datetime import datetime, time, timedelta, timezone
from html.parser import HTMLParser
from typing import Any

from newsclipper.models import NewsItem
from newsclipper.text import clean_html_text, source_from_url


KST = timezone(timedelta(hours=9))
DIRECT_SOURCE_ORIGIN = "direct_source"
STARTUP_INVESTMENT_TERMS = {
    "투자유치",
    "투자 유치",
    "시드",
    "프리A",
    "프리 A",
    "시리즈",
    "Series",
    "M&A",
    "인수",
    "합병",
    "피인수",
    "품고",
    "벤처캐피탈",
    "VC",
    "펀드 결성",
    "프리IPO",
    "프리 IPO",
}
VENTURESQUARE_EXCLUDE_TERMS = {
    "Venturesquare 투자",
    "투자포트폴리오",
    "관련기사",
    "모집",
    "지원사업",
    "지원 사업",
    "공고",
    "세미나",
    "강연",
    "설명회",
    "아이디어톤",
    "데모데이",
    "교두보",
    "개최",
    "협회",
    "투자 연계",
    "투자기업",
}
THEVC_STAGE_TERMS = {
    "Seed",
    "Pre-A",
    "Series A",
    "Series B",
    "Series C",
    "Series D",
    "Series E",
    "Series F",
    "Series G",
    "Pre-IPO",
    "M&A",
}


class DirectSourceClient:
    def fetch_all(self, source_configs: list[dict[str, Any]]) -> list[NewsItem]:
        items: list[NewsItem] = []
        for config in source_configs:
            if not config.get("enabled", True):
                continue
            items.extend(self.fetch(config))
        return items

    def fetch(self, config: dict[str, Any]) -> list[NewsItem]:
        url = str(config.get("url", ""))
        source_type = str(config.get("type", "generic"))
        max_items = int(config.get("max_items", 20))
        html = _fetch_text(url)
        if source_type == "thevc":
            return _parse_thevc(html, url, max_items=max_items)
        if source_type == "venturesquare":
            items = _parse_venturesquare(html, url, max_items=max_items)
            for item in items:
                try:
                    item.published_at = _parse_page_published_at(_fetch_text(item.url))
                except Exception:
                    item.published_at = None
            return items
        return []


class _HTMLCollector(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.lines: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._href_stack: list[str | None] = []
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        href = dict(attrs).get("href")
        self._href_stack.append(urllib.parse.urljoin(self.base_url, href or ""))
        self._link_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() != "a" or not self._href_stack:
            return
        href = self._href_stack.pop()
        text = _clean_line(" ".join(self._link_text))
        if href and text:
            self.links.append((text, href))
        self._link_text = []

    def handle_data(self, data: str) -> None:
        text = _clean_line(data)
        if not text:
            return
        self.lines.append(text)
        if self._href_stack:
            self._link_text.append(text)


def _fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read().decode("utf-8", errors="replace")


def _parse_venturesquare(html: str, url: str, max_items: int = 20) -> list[NewsItem]:
    collector = _collect(html, url)
    items: list[NewsItem] = []
    seen_titles: set[str] = set()
    for title, href in collector.links:
        cleaned = clean_html_text(title)
        if cleaned in seen_titles or not _is_venturesquare_candidate(cleaned):
            continue
        seen_titles.add(cleaned)
        items.append(
            NewsItem(
                title=cleaned,
                url=href,
                source=source_from_url(href) or "venturesquare.net",
                published_at=None,
                raw_snippet="VentureSquare 직접 수집 스타트업/VC 후보",
                origin=DIRECT_SOURCE_ORIGIN,
                metadata={"direct_source": "venturesquare"},
            )
        )
        if len(items) >= max_items:
            break
    return items


def _parse_thevc(html: str, url: str, max_items: int = 20) -> list[NewsItem]:
    collector = _collect(html, url)
    lines = [_clean_line(line) for line in collector.lines if _clean_line(line)]
    items: list[NewsItem] = []
    seen_titles: set[str] = set()
    for index, line in enumerate(lines):
        published_at = _parse_thevc_date(line)
        if not published_at:
            continue
        window = lines[index + 1 : index + 42]
        stage = _find_after_label(window, "투자단계") or _find_stage(window)
        if not stage:
            continue
        company = _find_thevc_company(window)
        if not company:
            continue
        investor = _find_after_label(window, "투자자")
        title = _thevc_title(company, stage, investor)
        if title in seen_titles:
            continue
        seen_titles.add(title)
        snippet_parts = [f"투자단계 {stage}"]
        if investor:
            snippet_parts.append(f"투자자 {investor}")
        product = _find_product_line(window, company)
        if product:
            snippet_parts.append(product)
        items.append(
            NewsItem(
                title=title,
                url=url,
                source="thevc.kr",
                published_at=published_at,
                raw_snippet=" / ".join(snippet_parts),
                origin=DIRECT_SOURCE_ORIGIN,
                metadata={"direct_source": "thevc", "stage": stage, "investor": investor or ""},
            )
        )
        if len(items) >= max_items:
            break
    return items


def _collect(html: str, url: str) -> _HTMLCollector:
    collector = _HTMLCollector(url)
    collector.feed(re.sub(r"(?is)<(script|style).*?</\1>", " ", html))
    return collector


def _is_venturesquare_candidate(title: str) -> bool:
    lowered = title.lower()
    if not any(term.lower() in lowered for term in STARTUP_INVESTMENT_TERMS):
        return False
    if any(term in title for term in VENTURESQUARE_EXCLUDE_TERMS):
        return any(term in title for term in {"투자유치", "투자 유치", "펀드 결성", "인수", "피인수", "합병"})
    return len(title) >= 8


def _parse_thevc_date(text: str) -> datetime | None:
    match = re.search(r"(20\d{2}-\d{2}-\d{2})", text)
    if not match:
        return None
    try:
        value = datetime.strptime(match.group(1), "%Y-%m-%d").date()
    except ValueError:
        return None
    return datetime.combine(value, time(hour=12), tzinfo=KST)


def _parse_page_published_at(html: str) -> datetime | None:
    patterns = [
        r'<meta[^>]+property=["\']article:published_time["\'][^>]+content=["\']([^"\']+)',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']article:published_time["\']',
        r'<time[^>]+datetime=["\']([^"\']+)',
        r'["\']datePublished["\']\s*:\s*["\']([^"\']+)',
    ]
    for pattern in patterns:
        match = re.search(pattern, html, flags=re.IGNORECASE)
        if not match:
            continue
        value = match.group(1).strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=KST)
        return parsed
    return None


def _find_after_label(lines: list[str], label: str) -> str | None:
    for index, line in enumerate(lines[:-1]):
        if line == label:
            return _clean_thevc_value(lines[index + 1])
    return None


def _find_stage(lines: list[str]) -> str | None:
    for line in lines:
        value = _clean_thevc_value(line)
        if value in THEVC_STAGE_TERMS:
            return value
    return None


def _find_thevc_company(lines: list[str]) -> str | None:
    skip = {
        "보도자료",
        "투자대상분야",
        "투자단계",
        "투자금액",
        "투자자",
        "프로필 확인",
        "알 수 없음",
        "로그인 필요",
    } | THEVC_STAGE_TERMS
    for line in lines:
        value = _clean_thevc_value(line)
        if not value or value in skip or value.startswith("Image:"):
            continue
        if len(value) > 45:
            continue
        return _dedupe_adjacent_words(value)
    return None


def _find_product_line(lines: list[str], company: str) -> str | None:
    company_prefix = company.split()[0]
    for line in lines:
        value = _clean_thevc_value(line)
        if not value or value.startswith("Image:") or value.startswith(company_prefix):
            continue
        if value in THEVC_STAGE_TERMS or value in {"투자대상분야", "투자단계", "투자금액", "투자자", "프로필 확인"}:
            continue
        if 8 <= len(value) <= 80:
            return value
    return None


def _thevc_title(company: str, stage: str, investor: str | None) -> str:
    if stage == "M&A":
        if investor:
            return f"{company}, {investor}{_josa_with(investor)} 스타트업 M&A"
        return f"{company}, 스타트업 M&A"
    return f"{company}, {stage} 투자유치"


def _josa_with(value: str) -> str:
    last = value.strip()[-1:] if value.strip() else ""
    if not last:
        return "와"
    code = ord(last)
    if 0xAC00 <= code <= 0xD7A3 and (code - 0xAC00) % 28:
        return "과"
    return "와"


def _clean_thevc_value(value: str) -> str:
    value = _clean_line(value)
    value = re.sub(r"\s*·\s*20\d{2}-\d{2}-\d{2}.*$", "", value)
    return value.strip()


def _dedupe_adjacent_words(value: str) -> str:
    parts = value.split()
    if len(parts) == 2 and parts[0] == parts[1]:
        return parts[0]
    return value


def _clean_line(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()
