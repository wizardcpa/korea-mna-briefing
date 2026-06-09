from __future__ import annotations

import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def load_json(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    if not target.is_absolute():
        target = ROOT / target
    with target.open("r", encoding="utf-8") as file:
        return json.load(file)


def load_queries() -> dict[str, Any]:
    return load_json("config/queries.json")


def load_sources() -> dict[str, Any]:
    return load_json("config/sources.json")

