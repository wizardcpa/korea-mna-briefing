"""Exchange data with the morning reviewer without checking out its branch."""
from __future__ import annotations

import json
import os
import re
import subprocess

_REF = "refs/heads/briefing-review"
_MAX_RESULT_BYTES = 64 * 1024


def _git(*args: str, data: bytes = b"") -> bytes:
    # Use the existing checkout's authentication. Never log subprocess output,
    # which may include credential-bearing remote URLs or untrusted payloads.
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", *args],
            input=data, capture_output=True, timeout=12,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("Review exchange unavailable") from None
    if result.returncode:
        raise RuntimeError("Review exchange failed")
    return result.stdout


def _remote_tip() -> str | None:
    ref = _git("ls-remote", "--refs", "origin", _REF)
    if not ref:
        return None
    match = re.fullmatch(rb"([0-9a-f]{40}|[0-9a-f]{64})\t" + _REF.encode() + rb"\n", ref)
    if not match:
        raise RuntimeError("Invalid review branch reference")
    tip = match[1].decode("ascii")
    # Fetch only the advertised snapshot. Leave FETCH_HEAD and main alone.
    _git("fetch", "--quiet", "--no-write-fetch-head", "--no-tags",
         "--no-recurse-submodules", "--refmap=", "origin", tip)
    return tip


def publish_request(payload: dict) -> None:
    """Append a request to a separate, data-only branch (or create its root)."""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    parent = _remote_tip()
    entries = []
    if parent:
        for entry in _git("ls-tree", "-z", parent).split(b"\0"):
            if not entry or entry.endswith(b"\trequest.json"):
                continue
            if not re.fullmatch(rb"040000 tree [0-9a-f]+\tresults", entry):
                raise RuntimeError("Unexpected content on review branch")
            entries.append(entry)
    blob = _git("hash-object", "-w", "--stdin", data=body).strip()
    entries.append(b"100644 blob " + blob + b"\trequest.json")
    tree = _git("mktree", "-z", data=b"\0".join(entries) + b"\0").strip().decode("ascii")
    commit = _git(
        "-c", "user.name=github-actions[bot]",
        "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit-tree", tree, *(["-p", parent] if parent else []),
        "-m", "Publish morning briefing review request",
    ).strip().decode("ascii")
    # A concurrent result must never be overwritten. Let the caller fall back.
    _git("-c", "push.followTags=false", "push", "--quiet", "origin", f"{commit}:{_REF}")


def read_result(path: str) -> bytes | None:
    """Read only the requested regular JSON blob from a fresh remote snapshot."""
    if not re.fullmatch(r"results/[0-9]+-[0-9]+\.json", path):
        raise ValueError("Invalid review result path")
    tip = _remote_tip()
    if not tip:
        return None
    entry = _git("ls-tree", "-z", tip, "--", path)
    if not entry:
        return None
    match = re.fullmatch(rb"100644 blob ([0-9a-f]+)\t" + re.escape(path.encode()) + rb"\0", entry)
    if not match:
        raise ValueError("Expected a regular review result file")
    oid = match[1].decode("ascii")
    if int(_git("cat-file", "-s", oid)) > _MAX_RESULT_BYTES:
        raise ValueError("Review result too large")
    return _git("cat-file", "blob", oid)
