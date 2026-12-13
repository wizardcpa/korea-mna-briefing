from __future__ import annotations

import http.client
import re
import time as clock
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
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
THEBELL_PAGE_SECONDS = 20.0
THEBELL_RETRY_DELAY = 0.5
THEBELL_MNA_PATH = "/front/newsview.asp"
THEBELL_MNA_CODE = "0103"
THEBELL_MNA_KEY_RE = re.compile(r"20\d{6,}")
THEBELL_LISTING_DATETIME_RE = re.compile(
    r"20\d{2}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}"
)


class DirectSourceClient:
    def __init__(self) -> None:
        self.last_fetch_status: dict[str, Any] = {}

    def fetch_all(self, source_configs: list[dict[str, Any]]) -> list[NewsItem]:
        items: list[NewsItem] = []
        for config in source_configs:
            if not config.get("enabled", True):
                continue
            items.extend(self.fetch(config))
        return items

    def fetch(self, config: dict[str, Any]) -> list[NewsItem]:
        # A client instance is reused across direct-source configs.  Never let
        # a prior TheBell partial failure leak into the next source's audit.
        self.last_fetch_status = {}
        url = str(config.get("url", ""))
        source_type = str(config.get("type", "generic"))
        max_items = int(config.get("max_items", 20))
        if source_type == "thebell_mna":
            return self._fetch_thebell_mna_pages(
                config,
                url=url,
                max_items=max_items,
            )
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

    def _fetch_thebell_mna_pages(
        self,
        config: dict[str, Any],
        *,
        url: str,
        max_items: int,
    ) -> list[NewsItem]:
        page_count = _bounded_thebell_page_count(config.get("page_count", 1))
        listing_date = _thebell_listing_date(config, url)
        np_value = _thebell_listing_query_value(config, url, "np")
        items: list[NewsItem] = []
        seen_keys: set[str] = set()
        pages_fetched = 0
        retry_stats: dict[str, int] = {}
        self.last_fetch_status = {
            "source_type": "thebell_mna",
            "status": "running",
            "pages_requested": page_count,
            "pages_fetched": 0,
            "max_items": max_items,
        }

        if max_items <= 0:
            self.last_fetch_status = {
                **self.last_fetch_status,
                "status": "ok",
            }
            return []

        for page_number in range(1, page_count + 1):
            page_url = _thebell_listing_page_url(
                url,
                page=page_number,
                sdate=listing_date,
                np_value=np_value,
            )
            try:
                html = _fetch_thebell_page(page_url, retry_stats)
            except Exception as exc:
                self.last_fetch_status = {
                    **retry_stats,
                    "source_type": "thebell_mna",
                    "status": "partial_failure" if pages_fetched else "failed",
                    "pages_requested": page_count,
                    "pages_fetched": pages_fetched,
                    "failed_page": page_number,
                    "failed_url": page_url,
                    "max_items": max_items,
                    "item_count": len(items),
                    "error": f"{type(exc).__name__}: {exc}",
                }
                if not pages_fetched:
                    raise
                for item in items:
                    item.metadata["direct_fetch_status"] = "partial_failure"
                    item.metadata["direct_failed_page"] = page_number
                # Match the DART pagination policy: preserve already verified
                # pages, record the incomplete fetch, and stop at the first
                # broken boundary instead of pretending a later page is
                # contiguous coverage.
                return items

            pages_fetched += 1
            remaining = max_items - len(items)
            page_items = _parse_thebell_mna(
                html,
                page_url,
                max_items=remaining,
            )
            added_count = 0
            for item in page_items:
                identity = _thebell_mna_article_identity(item.url, page_url)
                key = identity[0] if identity is not None else item.url
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                item.metadata["direct_source_page"] = page_number
                item.metadata["direct_source_page_url"] = page_url
                items.append(item)
                added_count += 1
                if len(items) >= max_items:
                    break
            if page_number > 1 and page_items and added_count == 0:
                self.last_fetch_status = {
                    **retry_stats,
                    "source_type": "thebell_mna",
                    "status": "partial_failure",
                    "reason": "pagination_stalled",
                    "pages_requested": page_count,
                    "pages_fetched": pages_fetched,
                    "stalled_page": page_number,
                    "stalled_url": page_url,
                    "max_items": max_items,
                    "item_count": len(items),
                }
                for item in items:
                    item.metadata["direct_fetch_status"] = "partial_failure"
                    item.metadata["direct_pagination_status"] = (
                        "pagination_stalled"
                    )
                    item.metadata["direct_stalled_page"] = page_number
                return items
            if len(items) >= max_items:
                break

        self.last_fetch_status = {
            **retry_stats,
            "source_type": "thebell_mna",
            "status": "ok",
            "pages_requested": page_count,
            "pages_fetched": pages_fetched,
            "max_items": max_items,
            "item_count": len(items),
        }
        return items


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


@dataclass(slots=True)
class _TheBellListingBlock:
    article_urls: dict[str, str] = field(default_factory=dict)
    titles: list[str] = field(default_factory=list)
    snippets: list[str] = field(default_factory=list)
    date_values: list[str] = field(default_factory=list)


class _TheBellMnaCollector(HTMLParser):
    """Collect only self-contained article cards from TheBell's M&A list."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.blocks: list[_TheBellListingBlock] = []
        self._dl_depth = 0
        self._block: _TheBellListingBlock | None = None
        self._anchor_stack: list[bool] = []
        self._capture_tag: str | None = None
        self._capture_kind: str | None = None
        self._capture_buffer: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        tag = tag.lower()
        attributes = dict(attrs)
        if tag == "dl":
            if self._dl_depth == 0:
                self._block = _TheBellListingBlock()
            self._dl_depth += 1
            return
        if self._block is None:
            return

        if tag == "a":
            identity = _thebell_mna_article_identity(
                attributes.get("href") or "",
                self.base_url,
            )
            is_article = identity is not None
            self._anchor_stack.append(is_article)
            if identity is not None:
                key, article_url = identity
                self._block.article_urls.setdefault(key, article_url)
            return

        inside_article = any(self._anchor_stack)
        if tag == "dt" and inside_article:
            classes = {
                value.casefold()
                for value in str(attributes.get("class") or "").split()
            }
            if "photo" not in classes:
                self._start_capture(tag, "title")
            return
        if tag == "dd" and inside_article:
            self._start_capture(tag, "snippet")
            return
        if tag == "span":
            classes = {
                value.casefold()
                for value in str(attributes.get("class") or "").split()
            }
            if "date" in classes:
                self._start_capture(tag, "date")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._capture_tag == tag:
            self._finish_capture()
        if tag == "a" and self._block is not None and self._anchor_stack:
            self._anchor_stack.pop()
        if tag != "dl" or self._dl_depth == 0:
            return
        self._dl_depth -= 1
        if self._dl_depth == 0 and self._block is not None:
            self.blocks.append(self._block)
            self._block = None
            self._anchor_stack = []
            self._reset_capture()

    def handle_data(self, data: str) -> None:
        if self._capture_tag is not None:
            self._capture_buffer.append(data)

    def _start_capture(self, tag: str, kind: str) -> None:
        # A malformed or unexpectedly nested listing block is ambiguous.  Do
        # not splice its text into a plausible-looking article card.
        if self._capture_tag is not None:
            return
        self._capture_tag = tag
        self._capture_kind = kind
        self._capture_buffer = []

    def _finish_capture(self) -> None:
        if self._block is None or self._capture_kind is None:
            self._reset_capture()
            return
        value = clean_html_text(" ".join(self._capture_buffer))
        if value:
            if self._capture_kind == "title":
                self._block.titles.append(value)
            elif self._capture_kind == "snippet":
                self._block.snippets.append(value)
            elif self._capture_kind == "date":
                self._block.date_values.append(value)
        self._reset_capture()

    def _reset_capture(self) -> None:
        self._capture_tag = None
        self._capture_kind = None
        self._capture_buffer = []


def _bounded_thebell_page_count(value: object) -> int:
    try:
        page_count = int(value)
    except (TypeError, ValueError):
        page_count = 1
    return max(1, min(page_count, 3))


def _thebell_listing_query_value(
    config: dict[str, Any],
    url: str,
    key: str,
) -> str:
    configured = config.get(key)
    if configured is not None:
        return str(configured).strip()
    parsed = urllib.parse.urlsplit(url)
    for raw_key, value in urllib.parse.parse_qsl(
        parsed.query,
        keep_blank_values=True,
    ):
        if raw_key.casefold() == key.casefold():
            return value.strip()
    return ""


def _thebell_listing_date(config: dict[str, Any], url: str) -> str:
    candidate = _thebell_listing_query_value(config, url, "sdate")
    if candidate:
        try:
            datetime.strptime(candidate, "%Y-%m-%d")
            return candidate
        except ValueError:
            pass
    return datetime.now(KST).date().isoformat()


def _thebell_listing_page_url(
    base_url: str,
    *,
    page: int,
    sdate: str,
    np_value: str = "",
) -> str:
    parsed = urllib.parse.urlsplit(base_url)
    if (
        parsed.scheme.casefold() not in {"http", "https"}
        or (parsed.hostname or "").casefold()
        not in {"thebell.co.kr", "www.thebell.co.kr"}
        or parsed.path.casefold() != "/front/newslist.asp"
    ):
        raise ValueError("invalid TheBell M&A listing URL")
    if page < 1 or page > 3:
        raise ValueError("TheBell M&A listing page must be between 1 and 3")
    try:
        datetime.strptime(sdate, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("invalid TheBell listing date") from exc

    reserved = {"page", "code", "sdate", "np"}
    query = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(
            parsed.query,
            keep_blank_values=True,
        )
        if key.casefold() not in reserved
    ]
    query.extend(
        (
            ("page", str(page)),
            ("Code", THEBELL_MNA_CODE),
            ("sdate", sdate),
            ("np", str(np_value or "")),
        )
    )
    return urllib.parse.urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urllib.parse.urlencode(query),
            "",
        )
    )


def _thebell_retry_delay(error: Exception) -> float | None:
    if isinstance(error, urllib.error.HTTPError):
        if error.code not in {408, 425, 429, 500, 502, 503, 504}:
            return None
        after = (error.headers or {}).get("Retry-After", "0").strip()
        # A non-numeric HTTP-date can require waiting beyond the collection window.
        if not after.isascii() or not after.isdecimal() or len(after) > 8:
            return float("inf")
        return max(THEBELL_RETRY_DELAY, int(after))
    if isinstance(error, urllib.error.URLError):
        error = error.reason
    if isinstance(error, (TimeoutError, ConnectionError, http.client.IncompleteRead)):
        return THEBELL_RETRY_DELAY
    return None


def _fetch_thebell_page(url: str, stats: dict[str, int]) -> str:
    # Both attempts share one page's original timeout. Retry only this listing
    # request, before parsing or adding any articles from it.
    deadline = clock.monotonic() + THEBELL_PAGE_SECONDS
    try:
        return _fetch_text(url, timeout=THEBELL_PAGE_SECONDS / 2)
    except (OSError, http.client.HTTPException) as error:
        delay = _thebell_retry_delay(error)
        if delay is None:
            raise
        if clock.monotonic() + delay >= deadline:
            stats["retry_budget_skipped"] = stats.get("retry_budget_skipped", 0) + 1
            raise
        clock.sleep(delay)
        remaining = deadline - clock.monotonic()
        if remaining <= 0:
            stats["retry_budget_skipped"] = stats.get("retry_budget_skipped", 0) + 1
            raise
    stats["retry_count"] = stats.get("retry_count", 0) + 1
    try:
        return _fetch_text(url, timeout=remaining)
    except (OSError, http.client.HTTPException):
        stats["retry_exhausted"] = stats.get("retry_exhausted", 0) + 1
        raise


def _fetch_text(url: str, *, timeout: float | None = None) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    deadline = clock.monotonic() + timeout if timeout is not None else None
    with urllib.request.urlopen(request, timeout=20 if timeout is None else timeout) as response:
        if deadline is None:
            return response.read().decode("utf-8", errors="replace")
        # Reading the entire body in one call would renew the socket timeout for
        # each incoming packet. Check elapsed time even while bytes keep arriving.
        payload = bytearray()
        while clock.monotonic() < deadline:
            chunk = response.read1(65536)
            if not chunk:
                if response.length:
                    raise http.client.IncompleteRead(bytes(payload), response.length)
                if clock.monotonic() >= deadline:
                    break
                return payload.decode("utf-8", errors="replace")
            payload.extend(chunk)
        raise TimeoutError("TheBell listing read timed out")


def _parse_thebell_mna(
    html: str,
    url: str,
    max_items: int = 20,
) -> list[NewsItem]:
    if max_items <= 0:
        return []
    collector = _TheBellMnaCollector(url)
    collector.feed(re.sub(r"(?is)<(script|style).*?</\1>", " ", html))
    collector.close()

    items: list[NewsItem] = []
    seen_keys: set[str] = set()
    for block in collector.blocks:
        # A normal M&A card contains exactly one article identity and one exact
        # publisher timestamp.  Ambiguous cards are skipped rather than
        # borrowing a title or date from a neighbouring/sidebar element.
        if len(block.article_urls) != 1:
            continue
        published_values = {
            parsed
            for value in block.date_values
            if (parsed := _parse_thebell_listing_datetime(value)) is not None
        }
        if len(published_values) != 1:
            continue
        titles = _distinct_clean_values(block.titles)
        if len(titles) != 1:
            continue

        key, article_url = next(iter(block.article_urls.items()))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        published_at = next(iter(published_values))
        snippets = _distinct_clean_values(block.snippets)
        snippet = snippets[0] if snippets else ""
        items.append(
            NewsItem(
                title=titles[0],
                url=article_url,
                source=source_from_url(article_url) or "thebell.co.kr",
                published_at=published_at,
                raw_snippet=snippet,
                origin=DIRECT_SOURCE_ORIGIN,
                metadata={
                    "direct_source": "thebell_mna",
                    "original_published_at": published_at.isoformat(),
                    "publication_clock_source": "thebell_mna_listing",
                },
            )
        )
        if len(items) >= max_items:
            break
    return items


def _thebell_mna_article_identity(
    href: str,
    base_url: str,
) -> tuple[str, str] | None:
    if not href.strip():
        return None
    absolute_url = urllib.parse.urljoin(base_url, href)
    try:
        parsed = urllib.parse.urlparse(absolute_url)
    except ValueError:
        return None
    if (parsed.hostname or "").casefold() not in {
        "thebell.co.kr",
        "www.thebell.co.kr",
    }:
        return None
    if parsed.path.casefold() != THEBELL_MNA_PATH:
        return None
    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    codes = query.get("code", [])
    keys = query.get("key", [])
    if codes != [THEBELL_MNA_CODE] or len(keys) != 1:
        return None
    key = str(keys[0]).strip()
    if not THEBELL_MNA_KEY_RE.fullmatch(key):
        return None
    canonical_url = (
        "https://www.thebell.co.kr/front/newsview.asp?"
        + urllib.parse.urlencode({"code": THEBELL_MNA_CODE, "key": key})
    )
    return key, canonical_url


def _parse_thebell_listing_datetime(value: str) -> datetime | None:
    normalized = _clean_line(value)
    if not THEBELL_LISTING_DATETIME_RE.fullmatch(normalized):
        return None
    try:
        parsed = datetime.strptime(normalized, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return parsed.replace(tzinfo=KST)


def _distinct_clean_values(values: list[str]) -> list[str]:
    distinct: list[str] = []
    for value in values:
        cleaned = clean_html_text(value)
        if cleaned and cleaned not in distinct:
            distinct.append(cleaned)
    return distinct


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
