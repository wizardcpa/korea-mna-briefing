from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request


TELEGRAM_ENDPOINT = "https://api.telegram.org/bot{token}/sendMessage"
TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]+$")
MAX_MESSAGE_LENGTH = 3800


def send_telegram_message(text: str, token: str | None = None, chat_id: str | None = None) -> list[dict]:
    bot_token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
    target_chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    if not bot_token or not target_chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required.")
    if not TOKEN_RE.match(bot_token):
        raise RuntimeError("TELEGRAM_BOT_TOKEN must be the full token in 'bot_id:secret' format, not just the bot id.")

    responses = []
    chunks = _split_message(text)
    for index, chunk in enumerate(chunks, 1):
        if len(chunks) > 1:
            chunk = f"[{index}/{len(chunks)}]\n{chunk}"
        responses.append(_send_one_message(chunk, bot_token, target_chat_id))
    return responses


def _send_one_message(text: str, bot_token: str, target_chat_id: str) -> dict:
    data = urllib.parse.urlencode(
        {
            "chat_id": target_chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        TELEGRAM_ENDPOINT.format(token=bot_token),
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def _split_message(text: str) -> list[str]:
    if len(text) <= MAX_MESSAGE_LENGTH:
        return [text]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines():
        line_len = len(line) + 1
        if current and current_len + line_len > MAX_MESSAGE_LENGTH:
            chunks.append("\n".join(current).strip())
            current = []
            current_len = 0
        if line_len > MAX_MESSAGE_LENGTH:
            for start in range(0, len(line), MAX_MESSAGE_LENGTH):
                if current:
                    chunks.append("\n".join(current).strip())
                    current = []
                    current_len = 0
                chunks.append(line[start : start + MAX_MESSAGE_LENGTH])
            continue
        current.append(line)
        current_len += line_len
    if current:
        chunks.append("\n".join(current).strip())
    return [chunk for chunk in chunks if chunk]
