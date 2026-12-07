"""Append-only JSONL audit trace persistence."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

_WRITE_LOCK = threading.Lock()


def append_trace(trace_path: Path, record: dict[str, Any]) -> None:
    """Append one JSON line, creating the parent directory when needed.

    A process-level lock serializes writes so concurrent requests cannot
    interleave partial lines.
    """

    line = json.dumps(record, ensure_ascii=False, default=str)
    with _WRITE_LOCK:
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        with trace_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()


def find_approval_in_trace(trace_path: Path, approval_id: str) -> dict[str, Any] | None:
    """Look up an approval record by approval_id in the JSONL trace file."""

    if not trace_path.is_file():
        return None
    with _WRITE_LOCK:
        with trace_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                output = record.get("output_payload")
                if isinstance(output, dict) and output.get("approval_id") == approval_id:
                    return record
    return None
