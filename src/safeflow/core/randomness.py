"""Versioned event-key randomness, independent of container and call order."""

import hashlib
import json


def event_priority(seed: int, step: int, event: str, agent_id: str, cell_index: int) -> int:
    key = json.dumps(["blake2b-v1", seed, step, event, agent_id, cell_index], ensure_ascii=True, separators=(",", ":"))
    return int.from_bytes(hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest(), "big")
