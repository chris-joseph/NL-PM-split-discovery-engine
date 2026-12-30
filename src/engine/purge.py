"""Remove one source from every place this project stores it.

Used for the YouTube API rule that stored data be refreshed or deleted within 30 days.
Without --apply nothing changes; the files that would be touched are listed.
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from src.engine import BATCH_DIR, CORPUS, ENGINE_DIR, RAW_DIR, ROOT, TAG_DIR

TOKENS = {"youtube": ("youtube",), "play_store": ("playstore", "play_store"), "app_store": ("appstore", "app_store")}
LEGACY_DIRS = ("data/raw", "data/processed", "data/exports")
TAGS = ENGINE_DIR / "tags.jsonl"


def _mentions(path: Path, tokens: tuple[str, ...]) -> bool:
    if any(t in path.name.lower() for t in tokens):
        return True
    data = path.read_bytes().lower()
    return any(t.encode() in data for t in tokens)


def _from_source(row: dict[str, Any], tokens: tuple[str, ...], ids: set[str]) -> bool:
    platform = str(row.get("platform") or row.get("source") or "").lower()
    return row.get("record_id") in ids or any(t in platform for t in tokens)


def _legacy_ids(tokens: tuple[str, ...]) -> set[str]:
    """Record ids the earlier app gave to this source, so derived rows can be found too."""
    found: set[str] = set()
    for folder in LEGACY_DIRS:
        for path in (ROOT / folder).glob("*.jsonl"):
            for line in path.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                if _from_source(row, tokens, set()):
                    found.add(row["record_id"])
    for path in (ROOT / "data/processed").glob("*.sqlite"):
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        found |= {r for r, platform in db.execute("SELECT record_id, platform FROM raw_records")
                  if any(t in platform.lower() for t in tokens)}
        db.close()
    return found


def _legacy_jsonl(path: Path, tokens: tuple[str, ...], ids: set[str], apply: bool) -> int:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    kept = [ln for ln in lines if not _from_source(json.loads(ln), tokens, ids)]
    if apply and len(kept) < len(lines):
        path.write_text("".join(ln + "\n" for ln in kept), encoding="utf-8")
    return len(lines) - len(kept)


def _legacy_csv(path: Path, tokens: tuple[str, ...], ids: set[str], apply: bool) -> int:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        rows = list(reader)
    kept = [r for r in rows if not _from_source(r, tokens, ids)]
    if apply and len(kept) < len(rows):
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(kept)
    return len(rows) - len(kept)


def _legacy_sqlite(path: Path, ids: set[str], apply: bool) -> int:
    db = sqlite3.connect(path if apply else f"file:{path}?mode=ro", uri=not apply)
    tables = [
        name for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")
        if not name.startswith("raw_fts_") and "record_id" in [c[1] for c in db.execute(f'PRAGMA table_info("{name}")')]
    ]
    removed = 0
    for table in tables:
        hits = [(i,) for (i,) in db.execute(f'SELECT record_id FROM "{table}"') if i in ids]
        removed += len(hits)
        if apply:
            db.executemany(f'DELETE FROM "{table}" WHERE record_id = ?', hits)
    if apply:
        db.commit()
        db.execute("VACUUM")  # deleted text must not stay in free pages
    db.close()
    return removed


def _drop_numbers(text: str, numbers: set[str]) -> str:
    """Remove tag, reject-list and overlay entries for the given manifest numbers."""
    out = []
    for line in text.splitlines():
        if line.startswith("#") or line.startswith("default:"):
            out.append(line)
        elif re.match(r"^[a-z_]+:", line):  # "n: 1,2" or "loan: 1,2"
            key, _, rest = line.partition(":")
            kept = [n.strip() for n in rest.split(",") if n.strip() and n.strip() not in numbers]
            out.append(f"{key}: {','.join(kept)}")
        elif line.split("|")[0] not in numbers:
            out.append(line)
    return "\n".join(out) + "\n"


def _filter_csv(path: Path, ids: set[str]) -> None:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        rows = [r for r in reader if r["record_id"] not in ids]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def purge(source: str, apply: bool = False) -> dict[str, Any]:
    tokens = TOKENS.get(source, (source,))
    ids: set[str] = set()
    kept_lines: list[str] = []
    if CORPUS.exists():
        with CORPUS.open(encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                if row["source"] == source:
                    ids.add(row["record_id"])
                else:
                    kept_lines.append(line)

    delete = [p for p in RAW_DIR.glob("*.jsonl") if any(t in p.name.lower() for t in tokens)]
    old_ids = ids | _legacy_ids(tokens)
    edit: list[tuple[Path, Any]] = []
    for folder in LEGACY_DIRS:
        for path in sorted((ROOT / folder).glob("*")):
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix in (".jsonl", ".csv") and any(t in path.name.lower() for t in tokens):
                delete.append(path)
            elif suffix == ".jsonl":
                edit.append((path, _legacy_jsonl))
            elif suffix == ".csv":
                edit.append((path, _legacy_csv))
            elif suffix in (".npy",) or path.name == "embeddings_ids.json":
                delete.append(path)  # vectors are derived from the text and can be rebuilt
            elif suffix == ".json" and any(i.encode() in path.read_bytes() for i in old_ids):
                delete.append(path)  # summaries that quote or list these records
    delete += sorted((ROOT / "backups").glob("*.tar.gz"))  # archives hold copies of everything
    delete += [p for p in (ENGINE_DIR / n for n in ("records.csv", "engine.db", "dashboard.html", "dashboard_share.html")) if p.exists()]
    delete += [p for p in (ROOT / "site_data" / n for n in ("engine.db", "dashboard.html")) if p.exists()]

    edits = {str(p.relative_to(ROOT)): f(p, tokens, old_ids, False) for p, f in edit}
    for path in sorted((ROOT / "data/processed").glob("*.sqlite")):
        edits[str(path.relative_to(ROOT))] = _legacy_sqlite(path, old_ids, False)

    by_hand = [
        str(p.relative_to(ROOT))
        for pattern in ("*.md", "reports/*.md", "research_notes/**/*.md")
        for p in ROOT.glob(pattern)
        if _mentions(p, tokens)
    ]
    report = {
        "source": source, "applied": apply, "corpus_records": len(ids),
        "delete_files": [str(p.relative_to(ROOT)) for p in delete],
        "remove_rows_from": {name: n for name, n in edits.items() if n},
        "check_by_hand_for_quotes": by_hand,
    }
    if not apply:
        return report

    if CORPUS.exists():
        CORPUS.write_text("".join(kept_lines), encoding="utf-8")
    for manifest_path in BATCH_DIR.glob("*_manifest.json"):
        name = manifest_path.name.removesuffix("_manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        numbers = {n for n, record_id in manifest.items() if record_id in ids}
        manifest_path.write_text(
            json.dumps({n: i for n, i in manifest.items() if n not in numbers}), encoding="utf-8"
        )
        for path in [*TAG_DIR.glob(f"{name}_*.tags"), *TAG_DIR.glob(f"{name}_*.overlay")]:
            path.write_text(_drop_numbers(path.read_text(encoding="utf-8"), numbers), encoding="utf-8")
        for path in BATCH_DIR.glob(f"{name}_*.txt"):
            blocks = re.split(r"(?m)^(?=\d+ \[)", path.read_text(encoding="utf-8"))
            kept_blocks = [b for b in blocks if b.split(" ", 1)[0] not in numbers]
            if any(re.match(r"\d+ \[", b) for b in kept_blocks):
                path.write_text("".join(kept_blocks), encoding="utf-8")
            else:
                path.unlink()  # nothing left but group headings from the purged source
    if TAGS.exists():
        rows = [ln for ln in TAGS.read_text(encoding="utf-8").splitlines() if json.loads(ln)["record_id"] not in ids]
        TAGS.write_text("".join(ln + "\n" for ln in rows), encoding="utf-8")
    for name in ("review_sheet.csv", "review_key.csv", "label_sheet.csv", "label_key.csv"):
        if (ENGINE_DIR / name).exists():
            _filter_csv(ENGINE_DIR / name, ids)
    for path, rewrite in edit:
        rewrite(path, tokens, old_ids, True)
    for path in sorted((ROOT / "data/processed").glob("*.sqlite")):
        _legacy_sqlite(path, old_ids, True)
    for path in delete:
        path.unlink(missing_ok=True)
    return report
