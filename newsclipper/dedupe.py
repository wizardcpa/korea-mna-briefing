from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from newsclipper.models import NewsItem
from newsclipper.text import normalize_key


GLOBAL_TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "nclick",
    "referrer",
    "rss",
    "wlog_tag3",
}
DOMAIN_TRACKING_QUERY_KEYS = {
    "yna.co.kr": {"input"},
    "hankyung.com": {"ref"},
    "sedaily.com": {"ref"},
    "heraldcorp.com": {"ref"},
    "sbs.co.kr": {"division"},
    "hankookilbo.com": {"did"},
}
VALUE_BASED_TRACKING_QUERY_KEYS = {"campaign", "from", "ref", "source"}
OBVIOUS_TRACKING_VALUES = {
    "",
    "facebook",
    "feed",
    "google",
    "naver",
    "news",
    "original",
    "rss",
    "social",
}


def dedupe_items(items: list[NewsItem]) -> list[NewsItem]:
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    result: list[NewsItem] = []

    for item in items:
        url_key = canonical_article_url_key(item.url)
        title_key = normalize_key(item.title)
        if url_key and url_key in seen_urls:
            continue
        if title_key and title_key in seen_titles:
            continue
        if url_key:
            seen_urls.add(url_key)
        if title_key:
            seen_titles.add(title_key)
        result.append(item)
    return result


def canonical_article_url_key(url: str) -> str:
    """Return a comparison key that ignores publisher tracking parameters.

    Article identifiers such as ``newsid`` and ``idxno`` remain part of the
    key.  Only known referral/analytics parameters are removed, so two
    different stories on a query-based publisher cannot collapse together.
    """

    text = str(url or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return text.lower()
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return text.lower()

    hostname = (parts.hostname or "").lower()
    if hostname.startswith("www."):
        hostname = hostname[4:]
    try:
        parsed_port = parts.port
    except ValueError:
        return text.lower()
    port = ""
    if parsed_port and not (
        (parts.scheme.lower() == "http" and parsed_port == 80)
        or (parts.scheme.lower() == "https" and parsed_port == 443)
    ):
        port = f":{parsed_port}"
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query_pairs = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not _is_tracking_query_parameter(hostname, key, value)
    ]
    query = urlencode(
        sorted(query_pairs, key=lambda pair: (pair[0].lower(), pair[1])),
        doseq=True,
    )
    return f"{hostname}{port}{path}" + (f"?{query}" if query else "")


def _is_tracking_query_parameter(hostname: str, key: str, value: str) -> bool:
    normalized_key = key.lower()
    if normalized_key.startswith("utm_") or normalized_key in GLOBAL_TRACKING_QUERY_KEYS:
        return True
    for domain, domain_keys in DOMAIN_TRACKING_QUERY_KEYS.items():
        if (hostname == domain or hostname.endswith("." + domain)) and normalized_key in domain_keys:
            return True
    return (
        normalized_key in VALUE_BASED_TRACKING_QUERY_KEYS
        and value.strip().lower() in OBVIOUS_TRACKING_VALUES
    )



def publisher_domain(url: str) -> str:
    """Subdomains belong to one publisher. Portal mirrors do not add sources."""
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    labels = host.split(".")
    if len(labels) < 2 or host.endswith(("naver.com", "daum.net")):
        return ""
    suffix = ".".join(labels[-2:])
    compound = {"co.kr", "or.kr", "co.uk", "com.au", "co.jp", "com.cn", "com.hk", "com.sg"}
    return ".".join(labels[-3:]) if suffix in compound else suffix


def independent_publisher_count(items) -> int:
    """Count publisher domains, excluding query repeats, subdomains and portal mirrors."""
    return len({publisher_domain(item.item.url) for item in items} - {""})
