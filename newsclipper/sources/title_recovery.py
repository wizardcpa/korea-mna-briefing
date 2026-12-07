from __future__ import annotations

import html
import codecs
import ipaddress
import re
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from typing import Any

from newsclipper.dedupe import canonical_article_url_key
from newsclipper.models import NewsItem


_TRUNCATED_END = re.compile(r"(?:\.{3,}|…+|⋯+|‥+)\s*(?:[\"'”’])?\s*(?:[-|]\s*[^|]{1,45})?$")
_SPECIALIST_DOMAINS = ("biz.chosun.com", "thebell.co.kr", "investchosun.com", "dealsite.co.kr")
_MAX_TITLE_LENGTH = 500
_TRANSACTION_HEADLINE = re.compile(
    r"인수(?!위|위원)|매각|합병|공개\s*매수|지분\s*투자|경영권"
    r"|(?:투자(?:금|액)?|자금)\s*유치"
)


def recover_article_titles(
    items: list[NewsItem],
    *,
    evidence_items: list[NewsItem] | None = None,
    allow_network: bool = True,
    max_fetches: int = 40,
    timeout_seconds: float = 4.0,
    total_budget_seconds: float = 40.0,
    max_response_bytes: int = 524288,
    priority_urls: set[str] | None = None,
    max_workers: int = 4,
) -> dict[str, Any]:
    """Restore truncated titles only from matching, publicly observed text.

    Items retain their order and URLs. Same-article collector observations are
    preferred and need no network; publisher pages are read at most once per
    canonical article during this invocation. No title is generated or guessed.
    """

    started = time.monotonic()
    stats: dict[str, Any] = {
        "status": "ok", "examined_items": len(items), "truncated_items": 0,
        "unique_truncated_articles": 0, "recovered_items": 0,
        "observation_recovered_items": 0, "publisher_recovered_items": 0,
        "requests": 0, "fetch_failures": 0, "no_acceptable_title": 0,
        "budget_skipped": 0, "network_disabled": 0, "unsafe_url_skipped": 0,
        "bytes_read": 0,
    }
    groups: dict[str, list[NewsItem]] = {}
    for item in items:
        if item.origin == "system_error":
            continue
        key = canonical_article_url_key(item.url)
        if key:
            groups.setdefault(key, []).append(item)

    # TheBell syndicates a later portal URL for the same earlier publisher
    # article. The original observation may supply a title, never freshness.
    publisher_titles: dict[str, list[NewsItem]] = {}
    for source in evidence_items or []:
        if source.origin == "direct_source" and not _looks_truncated(source.title):
            key = _thebell_observation_key(source.url)
            if key:
                publisher_titles.setdefault(key, []).append(source)

    pending: list[tuple[str, list[NewsItem]]] = []
    for key, members in groups.items():
        truncated = [item for item in members if _looks_truncated(item.title)]
        stats["truncated_items"] += len(truncated)
        if not truncated:
            continue
        stats["unique_truncated_articles"] += 1
        complete = [item for item in members if not _looks_truncated(item.title)]
        unresolved = []
        for item in truncated:
            candidates = [other for other in complete if _is_completion(item.title, other.title)]
            if candidates:
                evidence = max(candidates, key=lambda other: len(other.title))
                _apply_recovery(item, evidence.title, "same_url_observation", "title", evidence.url)
                stats["observation_recovered_items"] += 1
                stats["recovered_items"] += 1
                continue
            publisher = publisher_titles.get(_thebell_observation_key(item.url), [])
            prefix = re.sub(r"^\s*\[더벨\](?:\[Deal Done\])?\s*", "", item.title, flags=re.I)
            alternatives = {source.title: source for source in publisher
                            if item.published_at is not None and source.published_at is not None
                            and item.published_at.tzinfo is not None and source.published_at.tzinfo is not None
                            and source.published_at <= item.published_at and _is_completion(prefix, source.title)}
            if len(alternatives) == 1:
                source = next(iter(alternatives.values()))
                _apply_recovery(item, source.title, "publisher_article_key", "title", source.url)
                stats["observation_recovered_items"] += 1
                stats["recovered_items"] += 1
                continue
            unresolved.append(item)
        if unresolved:
            pending.append((key, unresolved))

    # Prioritize transaction headlines before publisher/recentness. Otherwise
    # recent interviews and market features from specialist publishers exhaust
    # the budget before an older, truncated current-deal article is reached.
    priority_keys = {canonical_article_url_key(url) for url in (priority_urls or ())}
    pending.sort(
        key=lambda group: (group[0] in priority_keys, *_fetch_priority(group[1])),
        reverse=True,
    )
    stats["priority_articles"] = sum(key in priority_keys for key, _ in pending)
    failures: Counter[str] = Counter()
    deadline = started + max(0.0, total_budget_seconds)
    fetch_queue: list[tuple[str, list[NewsItem]]] = []
    for key, members in pending:
        if not allow_network:
            stats["network_disabled"] += 1
            continue
        if len(fetch_queue) >= max(0, max_fetches) or time.monotonic() >= deadline:
            stats["budget_skipped"] += 1
            continue
        url = members[0].url
        if not _is_public_article_url(url):
            stats["unsafe_url_skipped"] += 1
            continue
        fetch_queue.append((key, members))

    # A slow publisher must not consume the entire shared budget before the
    # other selected candidates get a chance. Submit bounded batches in the
    # existing priority order, and apply results on this thread deterministically.
    def fetch_one(key: str, members: list[NewsItem]) -> tuple:
        if time.monotonic() >= deadline:
            return ("budget_skipped", None)
        try:
            markup, final_url, byte_count = _fetch_page(
                members[0].url, timeout=min(timeout_seconds, max(0.001, deadline - time.monotonic())),
                deadline=deadline, max_bytes=max(1, max_response_bytes),
            )
            candidates = _page_titles(markup, final_url, key)
        except Exception as error:
            return ("fetch_failure", type(error).__name__)
        return ("fetched", (candidates, final_url, byte_count))

    stats["article_outcomes"] = []
    workers = max(1, min(4, max_workers))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for start in range(0, len(fetch_queue), workers):
            batch = fetch_queue[start:start + workers]
            futures = [executor.submit(fetch_one, key, members) for key, members in batch]
            for (key, members), future in zip(batch, futures):
                outcome, result = future.result()
                audit = {"url": members[0].url, "priority": key in priority_keys, "status": outcome}
                stats["article_outcomes"].append(audit)
                if outcome == "budget_skipped":
                    stats["budget_skipped"] += 1
                    continue
                stats["requests"] += 1
                if outcome == "fetch_failure":
                    stats["fetch_failures"] += 1
                    failures[result] += 1
                    audit["error_type"] = result
                    continue
                candidates, final_url, byte_count = result
                stats["bytes_read"] += byte_count
                recovered = False
                for item in members:
                    for source_field, title in candidates:
                        if _is_completion(item.title, title):
                            _apply_recovery(item, title, "publisher_page", source_field, final_url)
                            stats["publisher_recovered_items"] += 1
                            stats["recovered_items"] += 1
                            recovered = True
                            break
                audit["status"] = "recovered" if recovered else "no_acceptable_title"
                if not recovered:
                    stats["no_acceptable_title"] += 1
    if stats["fetch_failures"] or stats["budget_skipped"]:
        stats["status"] = "partial"
    stats["failure_types"] = dict(sorted(failures.items()))
    stats["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return stats


def _looks_truncated(value: str) -> bool:
    return bool(_TRUNCATED_END.search(value.strip()))


def _thebell_observation_key(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
        if (parts.hostname not in {"thebell.co.kr", "www.thebell.co.kr"}
                or parts.path.lower() not in {"/front/newsview.asp", "/free/content/articleview.asp"}):
            return ""
        keys = urllib.parse.parse_qs(parts.query).get("key", [])
        return keys[0] if len(keys) == 1 and re.fullmatch(r"\d{20,32}", keys[0]) else ""
    except ValueError:
        return ""


def is_truncated_title(value: str) -> bool:
    return _looks_truncated(value)


def complete_headline_prefix(value: str, *, source_url: str = "") -> str:
    """Return only a complete, already-observed clause from a clipped title.

    This is display shortening, never source-title recovery. Prefer a verified
    complete title for the same event first. Keep the original text in audit.
    Missing core words and later denials cannot be safely shortened.
    """
    title = _title_text(value)
    if not _looks_truncated(title):
        return ""
    # Incomplete trailing series labels do not change a complete headline.
    badge = re.search(r"\s+\[[^\]]*(?:\.{3,}|…+|‥+)\s*$", title)
    known_badge = bool(badge and re.match(
        r"\s+\[(?:회계법|마켓인|시그(?:널)?|인터뷰|기업분석|딜\s*인사이드|IB\s*토마토|취재기)",
        badge.group(), flags=re.IGNORECASE,
    ))
    if badge and not known_badge:
        try:
            host = (urllib.parse.urlsplit(source_url).hostname or "").lower()
        except ValueError:
            host = ""
        # The publisher uses the [fn마켓워치] series label. A single clipped
        # letter is not enough evidence on any other publisher.
        known_badge = (
            (host == "fnnews.com" or host.endswith(".fnnews.com"))
            and bool(re.fullmatch(r"\s+\[fn?(?:마켓워치)?(?:\.{3,}|…+|‥+)\s*", badge.group(), re.I))
        )
    if badge and known_badge and not re.search(
        r"부인|철회|무산|취소|정정|검토|우려|가능성|사실무근|거절|불발|보류|중단|철수|포기|실패|불허",
        badge.group(),
    ):
        prefix = title[:badge.start()].rstrip()
        if len(_comparison_text(prefix)) >= 12 and not _looks_truncated(prefix):
            return prefix
    parts = re.split(r"\s*(?:…+|⋯+|\.{3,})\s*", title)
    if len(parts) < 3:
        return ""
    prefix, rest = parts[0].rstrip(), " ".join(parts[1:])
    if re.search(
        r"아니|부인|사실무근|오보|정정|취소|철회|무산|없다|불확실|우려|가능성"
        r"|거절|불발|보류|중단|철수|포기|실패|불허",
        rest,
    ):
        return ""
    complete_action_clause = (
        len(_comparison_text(prefix)) >= 10
        and re.search(r"[,，]", prefix)
        and re.search(
            r"(?:추진|검토|완료|체결|승인|마침표|확대|축소|선정|인수|매각|합병|변경|사임|연기|통과|불발|나서|나선다)$",
            prefix,
        )
    )
    complete_financing_clause = (
        len(_comparison_text(prefix)) >= 14
        and re.search(r"(?:인수|매각)\s+자금\s+공백$", prefix)
    )
    if complete_action_clause or complete_financing_clause:
        return prefix
    return ""


def _title_text(value: str) -> str:
    # Metadata values can contain escaped markup; preserve the actual words.
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def _comparison_text(value: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", html.unescape(value).lower())


def _is_completion(original: str, candidate: str, *, archived_publisher_title: bool = False) -> bool:
    title = _title_text(candidate)
    if not title or len(title) > _MAX_TITLE_LENGTH or _looks_truncated(title):
        return False
    if re.search(r"<[^>]+>", title) or any(ord(char) < 32 for char in title):
        return False
    prefix = _comparison_text(_TRUNCATED_END.sub("", original.strip()))
    complete = _comparison_text(title)
    # A long exact headline prefix is stronger evidence than fuzzy similarity,
    # and retains qualifiers such as '우려' in the publisher's continuation.
    if len(prefix) < 12 or not complete.startswith(prefix):
        return False
    if len(complete) > len(prefix):
        return True
    # Publisher metadata may have been validated with a site suffix that was
    # then stripped before storage. Replay can verify the retained closing
    # quote against the original headline without guessing any missing words.
    return archived_publisher_title and _closes_truncated_headline(original, title)


def _closes_truncated_headline(original: str, title: str) -> bool:
    raw_prefix = _TRUNCATED_END.sub("", original.strip()).strip()
    if not title.startswith(raw_prefix):
        return False
    return bool(re.fullmatch(r"""['"’”』」)\]]+""", title[len(raw_prefix):].strip()))


# Publisher page metadata often appends the site name ("… - 더투데이") or a
# CMS breadcrumb ("… < 금융 < 기사본문 - 블로터") to the headline.
_CMS_SUFFIX = re.compile(r"\s+<\s+[^<>]{1,40}(?:\s+<\s+[^<>]{1,40})*\s+<\s+기사본문\s*-\s*[^<>]{1,40}$")
_SITE_SUFFIX = re.compile(r"\s+[-|–—]\s+([^\s\-|–—][^\-|–—]{0,23})$")


def strip_publisher_suffix(title: str, original: str) -> str:
    """Remove a site label that page metadata appended after the headline.

    Only text after the truncated original headline can be removed, so a
    separator that belongs to the headline itself is never touched. A label
    is short, has at most three words, and carries no headline punctuation.
    """
    title = _title_text(title)
    prefix = _comparison_text(_TRUNCATED_END.sub("", original.strip()))
    for pattern in (_CMS_SUFFIX, _SITE_SUFFIX):
        match = pattern.search(title)
        if not match:
            continue
        if pattern is _SITE_SUFFIX:
            label = match.group(1).strip()
            words = label.split()
            if len(words) > 3 or re.search(r"[…?!'\"‘’“”,·]", label) or (re.search(r"\d", label) and len(words) > 1):
                continue
        head = title[:match.start()].rstrip()
        remaining = _comparison_text(head)
        # When only punctuation follows the truncated original ("…'맞손..." ->
        # "…'맞손' - 딜사이트"), the closing quote shows the headline had already
        # ended before the label. Text that stops exactly at the truncation
        # point may still continue the headline, so it is kept.
        if len(prefix) >= 12 and remaining.startswith(prefix) and (
            len(remaining) > len(prefix) or _closes_truncated_headline(original, head)
        ):
            title = head
    return title


def _apply_recovery(item: NewsItem, title: str, method: str, field: str, url: str) -> None:
    original = item.title
    item.title = strip_publisher_suffix(title, original) if method == "publisher_page" else _title_text(title)
    item.metadata["title_recovery"] = {
        "status": "recovered", "original_title": original,
        "recovered_title": item.title, "method": method,
        "source_field": field, "evidence_url": url,
    }


def _fetch_priority(members: list[NewsItem]) -> tuple[int, int, float]:
    try:
        host = (urllib.parse.urlsplit(members[0].url).hostname or "").lower()
    except ValueError:
        host = ""
    specialist = int(any(host == domain or host.endswith("." + domain) for domain in _SPECIALIST_DOMAINS))
    transaction_headline = int(any(_TRANSACTION_HEADLINE.search(item.title) for item in members))
    published = max((item.published_at.timestamp() for item in members if item.published_at), default=0.0)
    return transaction_headline, specialist, published


def _is_public_article_url(value: str) -> bool:
    try:
        url = urllib.parse.urlsplit(value)
        host = (url.hostname or "").lower().rstrip(".")
        if url.scheme.lower() not in {"http", "https"} or not host or url.username or url.password:
            return False
        if url.port not in {None, 80, 443} or host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return "." in host and not any(character.isspace() for character in host)
    except ValueError:
        return False


class _SameArticleRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_public_article_url(newurl) or canonical_article_url_key(newurl) != canonical_article_url_key(req.full_url):
            raise ValueError("Publisher redirect changed the article URL")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_page(url: str, *, timeout: float, deadline: float, max_bytes: int) -> tuple[str, str, int]:
    request = urllib.request.Request(
        url, headers={"User-Agent": "Korea-MNA-Briefing/1.0", "Accept": "text/html,application/xhtml+xml", "Accept-Encoding": "identity"},
    )
    opener = urllib.request.build_opener(_SameArticleRedirect())
    with opener.open(request, timeout=max(0.001, timeout)) as response:
        final_url = response.geturl()
        if not _is_public_article_url(final_url) or canonical_article_url_key(final_url) != canonical_article_url_key(url):
            raise ValueError("Publisher response changed the article URL")
        content_type = response.headers.get_content_type()
        if content_type not in {"text/html", "application/xhtml+xml"}:
            raise ValueError("Publisher did not return an HTML page")
        chunks: list[bytes] = []
        remaining = max_bytes
        reader = getattr(response, "read1", response.read)
        while remaining > 0:
            if time.monotonic() >= deadline:
                raise TimeoutError("Title recovery budget exhausted")
            chunk = reader(min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
            if b"</head>" in b"".join(chunks).lower():
                break
        payload = b"".join(chunks)
        byte_count = len(payload)
        head_end = payload.lower().find(b"</head>")
        if head_end >= 0:
            # read1 may include the beginning of the body and end midway
            # through a multibyte character. Only the complete head is needed.
            payload = payload[:head_end + len(b"</head>")]
        encoding = response.headers.get_content_charset()
    for candidate in dict.fromkeys([encoding or "utf-8", "utf-8", "cp949"]):
        try:
            decoder = codecs.getincrementaldecoder(candidate)(errors="strict")
            # A byte-limited response may end before </head>. In that case an
            # incomplete final codepoint is buffered, never fabricated/replaced.
            return decoder.decode(payload, final=False), final_url, byte_count
        except (LookupError, UnicodeDecodeError):
            continue
    raise ValueError("Publisher title encoding could not be decoded")


class _HeadTitles(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values: dict[str, list[str]] = {"og:title": [], "twitter:title": [], "title": []}
        self.article_urls: list[str] = []
        self.in_title = False
        self.title_parts: list[str] = []
        self.head_ended = False

    def handle_starttag(self, tag, attrs):
        if self.head_ended:
            return
        attrs = {key.lower(): value or "" for key, value in attrs}
        if tag == "title":
            self.in_title = True
            self.title_parts = []
        if tag == "meta":
            field = (attrs.get("property") or attrs.get("name") or "").lower()
            if field in {"og:title", "twitter:title"}:
                self.values[field].append(attrs.get("content", ""))
            if field == "og:url":
                self.article_urls.append(attrs.get("content", ""))
        if tag == "link" and "canonical" in attrs.get("rel", "").lower().split():
            self.article_urls.append(attrs.get("href", ""))

    def handle_endtag(self, tag):
        if tag == "title" and self.in_title:
            self.values["title"].append("".join(self.title_parts))
            self.in_title = False
        if tag == "head":
            self.head_ended = True

    def handle_data(self, data):
        if self.in_title and not self.head_ended:
            self.title_parts.append(data)


def _page_titles(markup: str, final_url: str, article_key: str) -> list[tuple[str, str]]:
    parser = _HeadTitles()
    parser.feed(markup)
    parser.close()
    # A redirect or reused publisher template must not turn another article's
    # headline into the collected article, even if their opening words match.
    if any(
        canonical_article_url_key(urllib.parse.urljoin(final_url, value)) != article_key
        for value in parser.article_urls if value.strip()
    ):
        return []
    return [(field, _title_text(value)) for field in ("og:title", "twitter:title", "title") for value in parser.values[field]]
