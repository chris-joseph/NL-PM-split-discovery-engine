"""Turn the corpus and tags into records.csv, engine.db, the dashboard and a review sheet.

Reads the existing corpus and tags. It never rebuilds or resamples the corpus, because tags are
tied to its record ids.
"""

from __future__ import annotations

import base64
import csv
import json
import random
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from src.engine import ENGINE_DIR, ROOT
from src.engine.corpus import load_corpus
from src.engine.redact import redact_pii
from src.engine.tagging import load_codebook, load_tags

TEMPLATE = ROOT / "web" / "engine_template.html"
FONT_DIR = ROOT / "web" / "fonts"
CSV_PATH = ENGINE_DIR / "records.csv"
DB_PATH = ENGINE_DIR / "engine.db"
DASHBOARD = ENGINE_DIR / "dashboard.html"
SHARE_COPY = ENGINE_DIR / "dashboard_share.html"  # trimmed to fit an inline preview
REVIEW_SHEET = ENGINE_DIR / "review_sheet.csv"
REVIEW_KEY = ENGINE_DIR / "review_key.csv"
REVIEW_LEGEND = ENGINE_DIR / "review_legend.md"
# The copy that is committed to git and built into the Docker image. Everything here is public.
SITE_DIR = ROOT / "site_data"
SITE_DB = SITE_DIR / "engine.db"
SITE_DASHBOARD = SITE_DIR / "dashboard.html"
# Bookkeeping about how the study was run, left out of what the site publishes.
PRIVATE_COLUMNS = ("terms_risk", "delete_by", "is_candidate", "tagger", "codebook_version")

BASE_COLUMNS = [
    "record_id", "source", "community", "record_type", "app", "url", "direct_link", "posted_at", "title",
    "parent_text", "text", "country", "country_evidence", "language", "terms_risk", "delete_by", "is_candidate",
]
SHARE_BUDGET = 500_000  # bytes
APP_NAMES = {"Gpay In": "Google Pay", "Phonepe": "PhonePe", "Settleup": "Settle Up", "Splitkaro": "SplitKaro"}

SOURCE_TYPES = ["App reviews", "Comments and forums", "GitHub requests"]
SOURCES = {  # source -> (label, type index)
    "play_store": ("Google Play", 0), "app_store": ("App Store", 0),
    "youtube": ("YouTube comments", 1), "hackernews": ("Hacker News", 1), "stackexchange": ("Stack Exchange", 1),
    "lemmy": ("Lemmy", 1), "mastodon": ("Mastodon", 1), "blog_comment": ("Blog comments", 1), "devto": ("DEV", 1),
    "github": ("GitHub", 2),
}
FIRST_YEAR = 2017  # earlier years are too thin to chart and are pooled
YEAR_BASE = 1999  # packed years count from here; 0 means unknown
STAGES = ["spl", "log", "chk", "pay", "rec", "col", "aft"]
SUBSETS = {
    "latin": "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, "
             "U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215",
    "latin-ext": "U+0100-02BA, U+02BD-02C5, U+1E00-1E9F, U+1EF2-1EFF, U+20A0-20AB, U+20AD-20C0",
    "cyrillic": "U+0301, U+0400-045F, U+0490-0491, U+04B0-04B1, U+2116",
    "vietnamese": "U+0102-0103, U+0110-0111, U+0128-0129, U+0168-0169, U+01A0-01A1, U+01AF-01B0, U+1EA0-1EF9, U+20AB",
}
FAMILIES = {"Franklin": ("libre-franklin", "100 900"), "Serif4": ("source-serif-4", "200 900")}


def _safe_cell(value: Any) -> Any:
    """Stop spreadsheet programs from running user text as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t"):
        return "'" + value
    return value


def _rows(corpus: list[dict[str, Any]], tags: dict[str, dict[str, Any]],
          columns: list[str]) -> list[dict[str, Any]]:
    rows = []
    for record in corpus:
        record_id = record["record_id"]
        tag = tags.get(record_id, {})
        row = {c: record.get(c, "") for c in BASE_COLUMNS}
        row.update({c: tag.get(c, "") for c in columns if c not in row})
        row["gate"] = tag.get("gate") or "not_read"
        # Again at build time, so a better rule reaches records collected before it.
        for column in ("title", "parent_text", "text", "translation", "evidence"):
            if row.get(column):
                row[column] = redact_pii(str(row[column]))[0]
        rows.append(row)
    return rows


def write_csv(rows: list[dict[str, Any]], columns: list[str]) -> None:
    with CSV_PATH.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({c: _safe_cell(row.get(c, "")) for c in columns} for row in rows)


def write_db(rows: list[dict[str, Any]], columns: list[str], path: Path = DB_PATH) -> None:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.execute(f"CREATE TABLE records ({', '.join(f'{c} TEXT' for c in columns)})")
    db.executemany(
        f"INSERT INTO records VALUES ({', '.join('?' * len(columns))})",
        ([str(row.get(c, "")) for c in columns] for row in rows),
    )
    db.execute("CREATE UNIQUE INDEX records_id ON records(record_id)")
    db.execute("CREATE VIRTUAL TABLE records_fts USING fts5(record_id UNINDEXED, title, text, translation)")
    db.execute("INSERT INTO records_fts SELECT record_id, title, text, translation FROM records WHERE gate='pass'")
    db.commit()
    db.close()


def write_site_data(rows: list[dict[str, Any]], columns: list[str], dashboard: str) -> None:
    """A fresh database that never held the private columns, and the dashboard beside it."""
    SITE_DIR.mkdir(exist_ok=True)
    write_db(rows, [c for c in columns if c not in PRIVATE_COLUMNS], SITE_DB)
    SITE_DASHBOARD.write_text(dashboard, encoding="utf-8")


def _link(url: str) -> str:
    return url if str(url).startswith(("https://", "http://")) else ""


def quote_window(text: str, evidence: str, limit: int = 300) -> tuple[str, str, str]:
    """The sentence around the evidence, split into (before, quoted words, after)."""
    text = re.sub(r"\s+", " ", text).strip()
    words = evidence.split("...")[0].split()
    pattern = r"\s+".join(re.sub(r"['’‘]", "['’‘]", re.escape(w).replace("\\'", "'")) for w in words)
    hit = re.search(pattern, text, re.I) if words else None
    if not hit:
        return "", "", text[:limit] + ("…" if len(text) > limit else "")
    start, end = hit.span()
    left = max((m.end() for m in re.finditer(r"[.!?।]\s+", text[:start])), default=0)
    stop = re.search(r"[.!?।](\s|$)", text[max(end - 1, 0):])
    right = end - 1 + stop.start() + 1 if stop else len(text)
    spare = max(limit - (end - start), 0)
    if start - left > spare * 2 // 3:
        left = text.find(" ", start - spare * 2 // 3) + 1
    if right - end > spare - (start - left):
        cut = text.rfind(" ", end, end + max(spare - (start - left), 1))
        right = cut if cut > end else end
    before = ("… " if left else "") + text[left:start]
    after = text[end:right] + (" …" if right < len(text) and not text[:right].rstrip().endswith((".", "!", "?", "।")) else "")
    return before, text[start:end], after


def _year(value: Any) -> int:
    head = str(value)[:4]
    return int(head) if head.isdigit() else 0


def pack_rows(rows: list[list[int]]) -> str:
    """One base-36 digit per column, so a row costs 12 bytes instead of about 30 as JSON."""
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    return "".join(
        "".join(digits[max(1, v - YEAR_BASE) if i == 2 and v else v] for i, v in enumerate(row))
        for row in rows
    )


def dashboard_payload(rows: list[dict[str, Any]]) -> dict[str, Any]:
    fields = load_codebook()["fields"]
    codes = {f: list(fields[f]["codes"]) for f in ("driver", "setting", "workaround", "need", "outcome", "channel")}
    codes["stage"] = STAGES
    source_keys = list(SOURCES)
    posts = [r for r in rows if r["source"] in SOURCES]
    kept = [r for r in posts if r["gate"] == "pass"]
    data, quotes = [], []
    for i, r in enumerate(kept):
        data.append([
            SOURCES[r["source"]][1], source_keys.index(r["source"]), _year(r["posted_at"]),
            STAGES.index(r["stage"]), codes["driver"].index(r["driver"]), codes["setting"].index(r["setting"]),
            codes["workaround"].index(r["workaround"]), codes["need"].index(r["need"]),
            int(r["money"] == "loan"), "fns".index(r["polarity"]),
            codes["outcome"].index(r["outcome"]), codes["channel"].index(r["channel"]),
        ])
        body = r["text"]
        if r["evidence"] and not quote_window(body, r["evidence"])[1] and r["title"]:
            body = f"{r['title']} {body}"
        before, hit, after = quote_window(body, r["evidence"])
        app = str(r["app"] or "").replace("_", " ").title() if r["source"] in ("play_store", "app_store") else ""
        quotes.append([
            i, before, hit, after, r["translation"], _link(r["url"]), str(r["posted_at"])[:10], app,
            {"high": 2, "medium": 1}.get(str(r["confidence"]), 0), r["record_id"],
        ])
    sources = []
    for key, (label, kind) in SOURCES.items():
        group = [r for r in posts if r["source"] == key]
        if not group:
            continue
        years: dict[int, list[int]] = {}
        for r in group:
            year = _year(r["posted_at"])
            if year:
                cell = years.setdefault(max(year, FIRST_YEAR - 1), [0, 0, 0])
                cell[0] += 1
                cell[1] += r["gate"] == "pass"
                cell[2] += r["gate"] != "not_read"
        sources.append({
            "key": key, "index": source_keys.index(key), "label": label, "type": kind, "collected": len(group),
            "read": sum(r["gate"] != "not_read" for r in group),
            "kept": sum(r["gate"] == "pass" for r in group), "years": years,
        })
    dates = sorted(str(r["posted_at"])[:10] for r in kept if r["posted_at"])
    labels = {f: [fields[f]["codes"][c] for c in codes[f]] for f in codes}
    limit_apps = Counter(str(r["app"]).replace("_", " ").title() for r in kept if r["driver"] == "lim" and r["app"])
    top_app, top_count = limit_apps.most_common(1)[0] if limit_apps else ("", 0)
    limit_app = [APP_NAMES.get(top_app, top_app), top_count, sum(limit_apps.values())]
    return {
        "codes": codes, "labels": labels, "types": SOURCE_TYPES, "firstYear": FIRST_YEAR,
        "sourceLabels": [label for label, _ in SOURCES.values()],
        "meta": {"collected": len(posts), "read": sum(r["gate"] != "not_read" for r in posts),
                 "relevant": len(kept), "limitApp": limit_app, "listings": len(rows) - len(posts), "from": dates[0][:4] if dates else "", "to": dates[-1] if dates else ""},
        "sources": sorted(sources, key=lambda s: -s["collected"]), "rows": data, "quotes": quotes,
    }


def pick_quotes(payload: dict[str, Any], per_facet: int, seed: int = 5) -> list[list[Any]]:
    """A spread of quotes so that most marks on the trimmed copy still have something to show."""
    order = list(payload["quotes"])
    random.Random(seed).shuffle(order)
    order.sort(key=lambda q: -q[8])  # the clearest first
    counts: Counter = Counter()
    chosen = []
    for quote in order:
        row = payload["rows"][quote[0]]
        driver, outcome, channel = row[4], row[10], row[11]
        if not (driver or outcome or channel):
            continue
        keys = [("s", driver, row[3]), ("g", driver, row[5]), ("t", driver, row[0]), ("w", driver, row[6] > 0),
                ("n", driver, row[7] > 0), ("o", outcome), ("c", channel), ("y", driver, row[2])]
        if any(counts[k] < per_facet for k in keys):
            counts.update(keys)
            chosen.append(quote)
    return chosen


def font_css(subsets: list[str]) -> str:
    faces = []
    for family, (stem, weights) in FAMILIES.items():
        for subset in subsets:
            path = FONT_DIR / f"{stem}-{subset}-wght-normal.woff2"
            if path.exists():
                data = base64.b64encode(path.read_bytes()).decode("ascii")
                faces.append(
                    f"@font-face{{font-family:{family};font-style:normal;font-display:swap;font-weight:{weights};"
                    f"src:url(data:font/woff2;base64,{data}) format('woff2');unicode-range:{SUBSETS[subset]}}}"
                )
    return "".join(faces)


def render(payload: dict[str, Any], embed: bool = False, subsets: list[str] | None = None) -> str:
    # "<" is escaped so that no record text can close the script element.
    if "rows" in payload:
        payload = {**payload, "rows": pack_rows(payload["rows"]), "yearBase": YEAR_BASE}
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html = TEMPLATE.read_text(encoding="utf-8")
    if embed:
        html = html.replace('<html lang="en">', '<html lang="en" class="embed">')
    html = html.replace("/*__FONTS__*/", font_css(list(SUBSETS) if subsets is None else subsets))
    return html.replace("/*__DATA__*/null", data)


def render_share(payload: dict[str, Any]) -> str:
    """The same page with fewer quotes and fonts, kept under the inline preview limit."""
    html = ""
    for per_facet in (8, 6, 5, 4, 3, 2, 1):
        html = render({**payload, "quotes": pick_quotes(payload, per_facet)}, embed=True, subsets=["latin"])
        size = len(html.encode("utf-8"))
        if size <= SHARE_BUDGET:
            return html
    raise RuntimeError(f"the inline copy is {size} bytes with one quote per mark; the limit is {SHARE_BUDGET}")

def write_review(rows: list[dict[str, Any]], fields: list[str], n_pass: int = 40, n_reject: int = 20, seed: int = 7) -> int:
    """A blind sheet for the user to label, with my tags in a separate key file."""
    if REVIEW_SHEET.exists():  # never overwrite labels the user may have filled in
        return 0
    rng = random.Random(seed)
    picked: list[dict[str, Any]] = []
    for gate, total in (("pass", n_pass), ("reject", n_reject)):
        by_source: dict[str, list[dict[str, Any]]] = {}
        usable = (r for r in rows if r["gate"] == gate and r["source"] != "stackexchange")
        for row in sorted(usable, key=lambda r: r["record_id"]):
            by_source.setdefault(row["source"], []).append(row)
        for group in by_source.values():
            rng.shuffle(group)
        chosen: list[dict[str, Any]] = []
        while len(chosen) < total and any(by_source.values()):
            for group in by_source.values():
                if group and len(chosen) < total:
                    chosen.append(group.pop())
        picked += chosen
    rng.shuffle(picked)
    blank = ["your_keep_yes_no", "your_setting", "your_stage", "your_driver", "your_need", "your_money", "your_notes"]
    with REVIEW_SHEET.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["record_id", "source", "title", "parent_text", "text", "url", *blank])
        for r in picked:
            writer.writerow([_safe_cell(r[c]) for c in ("record_id", "source", "title", "parent_text", "text", "url")])
    with REVIEW_KEY.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["record_id", "gate", *fields], extrasaction="ignore")
        writer.writeheader()
        writer.writerows(picked)
    return len(picked)


def write_legend(book: dict[str, Any]) -> None:
    """What each code means, for filling in the review sheet."""
    lines = ["# Codes for review_sheet.csv", "", "Keep rule: " + " ".join(book["gate_rule"].split())]
    for column, field in (("your_setting", "setting"), ("your_stage", "stage"), ("your_driver", "driver"),
                          ("your_need", "need"), ("your_money", "money")):
        spec = book["fields"][field]
        lines += ["", f"## {column}: {spec['label']}", "", "| Code | Meaning |", "| :-- | :-- |"]
        lines += [f"| `{code}` | {meaning} |" for code, meaning in spec["codes"].items()]
    REVIEW_LEGEND.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build() -> dict[str, Any]:
    book = load_codebook()
    corpus = load_corpus()
    tags = load_tags()
    missing = set(tags) - {r["record_id"] for r in corpus}
    if missing:
        raise RuntimeError(f"{len(missing)} tagged records are not in the corpus; tags would be misaligned")
    fields = list(book["fields"])
    columns = [*BASE_COLUMNS, "gate", *fields, "translation", "confidence", "evidence", "tagger",
               "codebook_version"]
    rows = _rows(corpus, tags, columns)
    write_csv(rows, columns)
    write_db(rows, columns)
    payload = dashboard_payload(rows)
    page = render(payload)
    DASHBOARD.write_text(page, encoding="utf-8")
    write_site_data(rows, columns, page)
    SHARE_COPY.write_text(render_share(payload), encoding="utf-8")
    reviewed = write_review(rows, fields)
    write_legend(book)
    return {
        "records": len(rows), "gates": dict(Counter(r["gate"] for r in rows)), "review_rows_written": reviewed,
        "dashboard_bytes": DASHBOARD.stat().st_size, "share_bytes": SHARE_COPY.stat().st_size,
    }
