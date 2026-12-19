from __future__ import annotations

import urllib.parse
from typing import Any, Dict


def _query(params: Dict[str, Any]) -> str:
    q = {k: v for k, v in params.items() if v is not None and v != ""}
    return "?" + urllib.parse.urlencode(q) if q else ""
