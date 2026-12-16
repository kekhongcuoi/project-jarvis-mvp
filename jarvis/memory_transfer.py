"""Portable export format for local CLI memories."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .memory import DB

FORMAT = "jarvis-cli-memories"
MAX_EXPORT_BYTES = 1024 * 1024
MAX_EXPORT_ROWS = 512
MAX_CONTENT_CHARS = 32 * 1024


def validate_export(document):
    if (not isinstance(document, dict)
            or set(document) != {"format", "version", "memories"}
            or document["format"] != FORMAT
            or type(document["version"]) is not int or document["version"] != 1
            or not isinstance(document["memories"], list)
            or len(document["memories"]) > MAX_EXPORT_ROWS):
        raise ValueError("Expected a version 1 JARVIS CLI export with up to 512 memories.")

    seen = set()
    records = []
    for row in document["memories"]:
        if not isinstance(row, dict) or set(row) != {"id", "content", "created_at"}:
            raise ValueError("Invalid memory fields in the CLI export.")
        source_id, content, created_at = (row[key] for key in ("id", "content", "created_at"))
        if (not isinstance(source_id, str) or not source_id.isascii() or not source_id.isdecimal()
                or len(source_id) > 19 or source_id.startswith("0")):
            raise ValueError("Invalid memory ID in the CLI export.")
        identifier = int(source_id)
        if identifier >= 2**63 or identifier in seen:
            raise ValueError("Invalid or repeated memory ID in the CLI export.")
        if not isinstance(content, str) or not content.strip() or len(content) > MAX_CONTENT_CHARS:
            raise ValueError("Each memory must contain 1 to 32768 characters.")
        content.encode("utf-8")
        try:
            parsed = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid memory timestamp in the CLI export.") from exc
        if parsed.isoformat(sep=" ") != created_at:
            raise ValueError("Invalid memory timestamp in the CLI export.")
        records.append((identifier, content, created_at))
        seen.add(identifier)
    return sorted(records)


def export_memories(destination, source=DB):
    uri = Path(source).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT CAST(id AS TEXT) AS id, content, created_at FROM memories "
            "ORDER BY memories.id LIMIT ?", (MAX_EXPORT_ROWS + 1,)
        )
        document = {"format": FORMAT, "version": 1, "memories": [dict(row) for row in rows]}
    validate_export(document)
    payload = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_EXPORT_BYTES:
        raise ValueError("The exported memories exceed 1 MiB.")
    with Path(destination).open("xb") as output:
        output.write(payload)
    return len(document["memories"])
