"""Every collected record and where it came from, for the Records, Sources and Ask pages."""

from __future__ import annotations

import csv
import io
import sqlite3
from collections import Counter
from typing import Any

from src.engine import ROOT, build

TEMPLATE = ROOT / "web" / "engine_records.html"
PAGE_SIZE = 50
# Bookkeeping about how the study was run, left out of the download.
PRIVATE_COLUMNS = ("terms_risk", "delete_by", "is_candidate", "tagger", "codebook_version")
LABELS = {**{key: label for key, (label, _) in build.SOURCES.items()}, "product_listing": "Product listings"}
STATUSES = ("pass", "reject", "unsure", "not_read")
# query parameter -> record field it must equal
FILTERS = {"source": "source", "place": "place", "setting": "setting", "stage": "stage", "reason": "driver",
           "year": "year"}

_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])


def place_of(row: dict[str, Any]) -> str:
    """The app, repository or thread a record was found in."""
    if row["source"] in ("play_store", "app_store"):
        app = str(row["app"]).replace("_", " ").title()
        return build.APP_NAMES.get(app, app)
    if row["source"] == "github":
        return str(row["community"]).removeprefix("github:").removeprefix("GitHub Issues: ")
    return " ".join(str(row["title"] or row["community"]).split())


def place_link(row: dict[str, Any]) -> str:
    if row["source"] == "github" and "/" in place_of(row):
        return f"https://github.com/{place_of(row)}"
    return build._link(str(row["url"]).split("&lc=")[0].split("#")[0])


def prepare(row: dict[str, Any]) -> dict[str, Any]:
    row["place"] = place_of(row)
    row["year"] = str(row["posted_at"])[:4]
    row["haystack"] = f"{row['title']} {row['text']} {row['translation']} {row['place']}".casefold()
    return row


def load() -> list[dict[str, Any]]:
    """All records, newest first; read again only when the database has been rebuilt."""
    global _cache
    stamp = build.DB_PATH.stat().st_mtime
    if stamp != _cache[0]:
        db = sqlite3.connect(f"file:{build.DB_PATH}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        rows = [prepare(dict(r)) for r in db.execute("SELECT * FROM records")]
        db.close()
        rows.sort(key=lambda r: (str(r["posted_at"]), r["record_id"]), reverse=True)
        _cache = (stamp, rows)
    return _cache[1]


def select(rows: list[dict[str, Any]], query: dict[str, str]) -> list[dict[str, Any]]:
    """Rows matching every filter in the query. Status is left to the caller, which counts by it."""
    wanted = [(field, query[name]) for name, field in FILTERS.items() if query.get(name)]
    words = query.get("q", "").casefold().split()
    return [r for r in rows
            if all(r[field] == value for field, value in wanted) and all(w in r["haystack"] for w in words)]


def shape(r: dict[str, Any]) -> dict[str, Any]:
    """A record as the pages show it."""
    return {
        "source": LABELS.get(r["source"], r["source"]), "place": r["place"], "date": str(r["posted_at"])[:10],
        "url": build._link(r["url"]), "status": r["gate"], "title": r["title"], "text": r["text"],
        "translation": r["translation"], "evidence": r["evidence"], "setting": r["setting"], "stage": r["stage"],
        "reason": r["driver"], "workaround": r["workaround"], "need": r["need"], "outcome": r["outcome"],
        "money": r["money"],
    }


def by_ids(ids: list[str]) -> list[dict[str, Any]]:
    """The named records, in the order asked for, for the answers on the Ask page."""
    index = {r["record_id"]: r for r in load()}
    return [{"id": i, **shape(index[i])} for i in ids if i in index]


def records(query: dict[str, str]) -> dict[str, Any]:
    everything = load()
    found = select(everything, query)
    counts = Counter(r["gate"] for r in found)
    if query.get("status") in STATUSES:
        found = [r for r in found if r["gate"] == query["status"]]
    pages = max(1, -(-len(found) // PAGE_SIZE))
    page = min(max(1, int(query["page"])) if query.get("page", "").isdigit() else 1, pages)
    shown = [shape(r) for r in found[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]]
    return {
        "total": len(found), "page": page, "pages": pages, "counts": {s: counts[s] for s in STATUSES},
        "sources": [[k, v] for k, v in LABELS.items() if any(r["source"] == k for r in everything)],
        "years": sorted({r["year"] for r in everything if r["year"]}, reverse=True), "rows": shown,
    }


def sources() -> dict[str, Any]:
    rows = load()
    out = []
    for key, label in LABELS.items():
        group = [r for r in rows if r["source"] == key]
        if not group:
            continue
        places: dict[str, dict[str, Any]] = {}
        for r in group:
            entry = places.setdefault(r["place"], {"name": r["place"], "url": place_link(r), "collected": 0, "relevant": 0})
            entry["collected"] += 1
            entry["relevant"] += r["gate"] == "pass"
        dates = [str(r["posted_at"])[:10] for r in group if r["posted_at"]]
        out.append({
            "key": key, "label": label, "collected": len(group), "read": sum(r["gate"] != "not_read" for r in group),
            "relevant": sum(r["gate"] == "pass" for r in group),
            "from": min(dates, default=""), "to": max(dates, default=""),
            "places": sorted(places.values(), key=lambda p: (-p["relevant"], -p["collected"], p["name"])),
        })
    return {"sources": sorted(out, key=lambda s: -s["collected"])}


def export_csv(query: dict[str, str]) -> str:
    rows = load()
    found = select(rows, query)
    if query.get("status") in STATUSES:
        found = [r for r in found if r["gate"] == query["status"]]
    columns = [c for c in (rows[0] if rows else []) if c not in ("place", "year", "haystack", *PRIVATE_COLUMNS)]
    handle = io.StringIO()
    writer = csv.writer(handle)
    writer.writerow(columns)
    writer.writerows([build._safe_cell(r[c]) for c in columns] for r in found)
    return handle.getvalue()


def page() -> str:
    """The Records, Sources and Ask page, sharing the dashboard's fonts, colours and code names."""
    dashboard = build.TEMPLATE.read_text(encoding="utf-8")
    base_css = dashboard[dashboard.index("/* Layout"):dashboard.index("/* collected */")]
    names = dashboard[dashboard.index("const NAMES"):dashboard.index("const name =")]
    html = TEMPLATE.read_text(encoding="utf-8")
    html = html.replace("/*__BASE_CSS__*/", base_css.replace("/*__FONTS__*/", ""))
    html = html.replace("/*__NAMES__*/", names)
    return html.replace("/*__FONTS__*/", build.font_css(list(build.SUBSETS)))
