from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException
from html.parser import HTMLParser


TELEGRAM_ENDPOINT = "https://api.telegram.org/bot{token}/sendMessage"
TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]+$")
MAX_MESSAGE_LENGTH = 3800
MULTIPART_PREFIX_RESERVE = 24
NAKED_URL_RE = re.compile(r"^\s*(?:https?://|www\.)", flags=re.IGNORECASE)
SECTION_HEADING_RE = re.compile(r"^<b>\[[^\r\n]+\]</b>$")
HTML_TAG_RE = re.compile(
    r"<(?P<closing>/)?(?P<tag>a|b|strong|i|em|u|ins|s|strike|del|code|pre|blockquote)(?:\s[^>]*)?>",
    flags=re.IGNORECASE,
)


class _VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _telegram_credentials(token: str | None, chat_id: str | None) -> tuple[str, str]:
    bot_token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
    target_chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    if not bot_token or not target_chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required.")
    if not TOKEN_RE.match(bot_token):
        raise RuntimeError("TELEGRAM_BOT_TOKEN must be the full token in 'bot_id:secret' format, not just the bot id.")
    return bot_token, target_chat_id


def check_telegram_chat_access(token: str | None = None, chat_id: str | None = None) -> bool:
    """Retry read-only getChat; defer transient failures to the actual sender.

    False means connectivity is unverified, never that delivery succeeded.
    Do not reuse this retry policy for sendMessage: a lost response there
    can mean the message was accepted, so replaying it could duplicate a send.
    """
    bot_token, target_chat_id = _telegram_credentials(token, chat_id)
    url = "https://api.telegram.org/bot{token}/getChat?{params}".format(
        token=bot_token, params=urllib.parse.urlencode({"chat_id": target_chat_id}),
    )
    for attempt in range(1, 4):
        retry_after = 0
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                payload = json.loads(response.read(65536).decode("utf-8"))
        except urllib.error.HTTPError as error:
            if not _transient_chat_status(error.code):
                error.close()
                raise RuntimeError(
                    f"Telegram channel access check failed: HTTP {error.code}. "
                    "Check the bot token and channel access."
                ) from None
            reason = f"HTTP {error.code}"
            try:
                retry_after = _chat_retry_after(json.loads(error.read(65536).decode("utf-8")))
            except (OSError, HTTPException, ValueError, UnicodeError):
                pass
            finally:
                error.close()
        except (urllib.error.URLError, TimeoutError, ConnectionError, HTTPException,
                json.JSONDecodeError, UnicodeDecodeError) as error:
            # Exception messages/response bodies may contain the token URL.
            reason = type(error).__name__
        else:
            if isinstance(payload, dict) and payload.get("ok") is False:
                code = payload.get("error_code")
                if not _transient_chat_status(code):
                    safe_code = str(code) if type(code) is int else "unknown"
                    raise RuntimeError(
                        f"Telegram channel access check failed: API error {safe_code}. "
                        "Check the bot token and channel access."
                    )
                reason = f"API error {code}"
                retry_after = _chat_retry_after(payload)
            elif (isinstance(payload, dict) and payload.get("ok") is True
                  and isinstance(payload.get("result"), dict)
                  and type(payload["result"].get("id")) is int):
                print("Telegram channel access check passed.")
                return True
            else:
                reason = "invalid response"

        if attempt == 3 or retry_after > 10:
            print(
                f"::warning::Telegram getChat check deferred after {attempt} attempt(s) "
                f"({reason}); connectivity is unverified. Continuing to briefing generation; "
                "only a successful send can record delivery."
            )
            return False
        delay = max(2 ** attempt, retry_after)
        print(
            f"::warning::Telegram getChat attempt {attempt}/3 unavailable ({reason}); "
            f"retrying read-only check in {delay}s."
        )
        time.sleep(delay)
    return False


def _transient_chat_status(code: object) -> bool:
    return type(code) is int and (code in {408, 425, 429} or 500 <= code < 600)


def _chat_retry_after(payload: object) -> int:
    parameters = payload.get("parameters") if isinstance(payload, dict) else None
    value = parameters.get("retry_after") if isinstance(parameters, dict) else None
    return value if type(value) is int and value > 0 else 0


def send_telegram_message(text: str, token: str | None = None, chat_id: str | None = None) -> list[dict]:
    bot_token, target_chat_id = _telegram_credentials(token, chat_id)

    responses = []
    for message in prepare_telegram_messages(text):
        if visible_utf16_length(message) > MAX_MESSAGE_LENGTH:
            raise RuntimeError("Telegram message chunk exceeds the configured safety limit.")
        if not _html_is_balanced(message):
            raise RuntimeError("Telegram message chunk contains unbalanced HTML.")
        responses.append(_send_one_message(message, bot_token, target_chat_id))
    return responses


def prepare_telegram_messages(text: str) -> list[str]:
    """Return the exact payload text sent for each Telegram message."""

    chunks = _split_message(text)
    if len(chunks) <= 1:
        return chunks
    return [
        f"[{index}/{len(chunks)}]\n{chunk}"
        for index, chunk in enumerate(chunks, 1)
    ]


def visible_utf16_length(text: str) -> int:
    """Return Telegram's visible UTF-16 length for receipt verification."""

    return _visible_utf16_length(text)


def _send_one_message(text: str, bot_token: str, target_chat_id: str) -> dict:
    data = urllib.parse.urlencode(
        {
            "chat_id": target_chat_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": json.dumps({"is_disabled": True}, separators=(",", ":")),
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        TELEGRAM_ENDPOINT.format(token=bot_token),
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        description = payload.get("description") if isinstance(payload, dict) else "invalid response"
        raise RuntimeError(f"Telegram rejected the message: {description}")
    return payload


def _split_message(text: str) -> list[str]:
    if _visible_utf16_length(text) <= MAX_MESSAGE_LENGTH:
        return [text]

    content_limit = MAX_MESSAGE_LENGTH - MULTIPART_PREFIX_RESERVE
    continuation_context = _continuation_context(text)
    blocks = _semantic_blocks(text)
    bounded_blocks: list[tuple[str, str]] = []
    for block, section_heading in blocks:
        maximum_preamble = _continuation_preamble(
            continuation_context,
            section_heading,
            "",
        )
        continuation_overhead = _visible_utf16_length(maximum_preamble) + (2 if maximum_preamble else 0)
        block_limit = max(1, content_limit - continuation_overhead)
        if _visible_utf16_length(block) <= block_limit:
            bounded_blocks.append((block, section_heading))
        else:
            bounded_blocks.extend(
                (piece, section_heading)
                for piece in _split_oversized_block(block, block_limit)
            )

    chunks: list[str] = []
    current = ""
    for block, section_heading in bounded_blocks:
        candidate = block if not current else f"{current}\n\n{block}"
        if current and _visible_utf16_length(candidate) > content_limit:
            chunks.append(current.strip())
            preamble = _continuation_preamble(
                continuation_context,
                section_heading,
                block,
            )
            current = f"{preamble}\n\n{block}" if preamble else block
            if _visible_utf16_length(current) > content_limit:
                raise ValueError("A Telegram block is too long after adding continuation context.")
        else:
            current = candidate
    if current:
        chunks.append(current.strip())
    return [chunk for chunk in chunks if chunk]


def _semantic_blocks(text: str) -> list[tuple[str, str]]:
    raw_blocks = [block.strip() for block in re.split(r"\n[ \t]*\n+", text.strip()) if block.strip()]
    blocks: list[tuple[str, str]] = []
    active_section = ""
    index = 0
    while index < len(raw_blocks):
        block = raw_blocks[index]
        section_heading = next(
            (
                line.strip()
                for line in block.splitlines()
                if SECTION_HEADING_RE.fullmatch(line.strip())
            ),
            "",
        )
        if section_heading:
            active_section = section_heading
        if SECTION_HEADING_RE.fullmatch(block):
            if index + 1 < len(raw_blocks):
                block = f"{block}\n{raw_blocks[index + 1]}"
                index += 1
        if NAKED_URL_RE.match(block) and blocks:
            previous, previous_section = blocks[-1]
            blocks[-1] = (f"{previous}\n{block}", previous_section)
        else:
            blocks.append((block, active_section))
        index += 1
    return blocks


def _split_oversized_block(block: str, limit: int) -> list[str]:
    units = _line_units(block)
    chunks: list[str] = []
    current = ""
    for unit in units:
        if _visible_utf16_length(unit) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(_split_oversized_unit(unit, limit))
            continue
        candidate = unit if not current else f"{current}\n{unit}"
        if current and _visible_utf16_length(candidate) > limit:
            chunks.append(current)
            current = unit
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def _line_units(block: str) -> list[str]:
    units: list[str] = []
    pending: list[str] = []
    for line in block.splitlines():
        if NAKED_URL_RE.match(line) and units and not pending:
            units[-1] = f"{units[-1]}\n{line}"
            continue
        pending.append(line)
        fragment = "\n".join(pending)
        if _html_is_balanced(fragment):
            units.append(fragment)
            pending = []
    if pending:
        units.append("\n".join(pending))
    return units


def _split_oversized_unit(unit: str, limit: int) -> list[str]:
    if NAKED_URL_RE.match(unit):
        raise ValueError("A standalone URL is too long to fit in a Telegram message.")
    if HTML_TAG_RE.search(unit):
        raise ValueError("A single HTML fragment is too long to fit in a Telegram message safely.")
    return _split_plain_text_utf16(unit, limit)


def _split_plain_text_utf16(text: str, limit: int) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_length = 0
    for character in text:
        character_length = 2 if ord(character) > 0xFFFF else 1
        if current and current_length + character_length > limit:
            chunks.append("".join(current))
            current = []
            current_length = 0
        current.append(character)
        current_length += character_length
    if current:
        chunks.append("".join(current))
    return chunks


def _visible_utf16_length(value: str) -> int:
    parser = _VisibleTextParser()
    parser.feed(value)
    parser.close()
    visible = "".join(parser.parts)
    return len(visible.encode("utf-16-le")) // 2


def _continuation_context(text: str) -> str:
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        return ""
    title = lines[0]
    compact_header = re.fullmatch(
        r"(?P<title>.+?)\s*·\s*(?P<date>\d{4}\.\d{2}\.\d{2})\s+\d{2}:\d{2}\s+기준",
        title,
    )
    if compact_header:
        return f"{compact_header.group('title')} · {compact_header.group('date')} · 계속"
    date = ""
    for line in lines[1:5]:
        match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", line)
        if match:
            date = match.group(0)
            break
    if date:
        return f"{title} · {date} · 계속"
    return "메시지 계속"


def _continuation_preamble(context: str, section_heading: str, block: str) -> str:
    parts = [context] if context else []
    if section_heading and not block.lstrip().startswith(section_heading):
        parts.append(_continued_section_heading(section_heading))
    return "\n".join(part for part in parts if part)


def _continued_section_heading(section_heading: str) -> str:
    match = re.fullmatch(r"<b>\[([^\r\n]+)\]</b>", section_heading)
    if not match:
        return section_heading
    return f"<b>[{match.group(1)} · 계속]</b>"


def _html_is_balanced(fragment: str) -> bool:
    stack: list[str] = []
    for match in HTML_TAG_RE.finditer(fragment):
        tag = match.group("tag").lower()
        if match.group("closing"):
            if not stack or stack[-1] != tag:
                return False
            stack.pop()
        else:
            stack.append(tag)
    return not stack
