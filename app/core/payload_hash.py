from __future__ import annotations

import hashlib
import json


def hash_payload(payload: object) -> str:
    data = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()
