from __future__ import annotations

import html
import re
from urllib.parse import urlparse


TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"\s+")


def clean_html_text(value: str) -> str:
    text = TAG_RE.sub("", value or "")
    text = html.unescape(text)
    return SPACE_RE.sub(" ", text).strip()


def source_from_url(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host or "unknown"


def normalize_key(value: str) -> str:
    value = clean_html_text(value).lower()
    value = re.sub(r"[\[\](){},.'\"“”‘’<>]", "", value)
    value = re.sub(r"\s+", "", value)
    return value

