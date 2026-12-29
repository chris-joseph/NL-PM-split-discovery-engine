"""Merge legacy and new raw files into one redacted, de-duplicated corpus, then sample batches to read.

Keyword patterns here only PRE-SELECT what is worth reading. They never tag anything.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Iterator

from src.engine import BATCH_DIR, CORPUS, LEGACY_RAW_DIR, RAW_DIR
from src.engine.collect import strip_html
from src.engine.redact import redact_pii

# Terms position per source; see reports/Expense settlement source plan.md
TERMS_RISK = {"play_store": "breach_risk", "app_store": "breach_risk", "youtube": "breach_risk_30day"}
LEGACY_SOURCE = {"playstore": "play_store", "appstore": "app_store", "fdroid": "product_listing"}

BEHAVIOUR = re.compile(
    r"\b(owe[sd]?|owing|pa(?:y|id|ying|ys) (?:me |us |him |her |them |it )?back|repa(?:y|id)|reimburs\w*|"
    r"settl(?:e|ed|es|ing|ement)s?|chip(?:ped|ping)? in|go(?:ing)? dutch|fair share|(?:my|his|her|their|our) share|"
    r"remind\w*|iou|borrow\w*|lend\w*|lent|udhaa?r|hisaa?b|khata|paise|paisa|wapas|kharch\w*|chanda)\b|उधार|पैसे|पैसा|हिसाब",
    re.I,
)
SPLIT = re.compile(r"\b(split\w*|shar(?:e|ed|ing) (?:the )?(?:cost|bill|rent|expense)s?)\b", re.I)
MONEY_OR_PEOPLE = re.compile(
    r"\b(money|bills?|rent|expenses?|costs?|cash|pay\w*|paid|spent|amounts?|dollars?|euros?|rs|rupee\w*|friend\w*|"
    r"roommate\w*|flatmate\w*|groups?|trips?|dinners?|partner\w*|colleague\w*|paise|paisa|dost\w*)\b|[$₹€£]",
    re.I,
)
INDIA = re.compile(
    r"₹|\brupees?\b|\brs\.? ?\d|\bupi\b|paytm|phonepe|\blakh\b|\bindia\w*\b|\b(mumbai|delhi|bangalore|bengaluru|pune|"
    r"hyderabad|chennai|kolkata|gurgaon|noida|goa)\b|\b(hai|nahi|nahin|paise|paisa|dost|yaar|bhai|udhaa?r|hisaa?b|wapas|kaise)\b",
    re.I,
)
HINGLISH = re.compile(r"\b(hai|nahi|nahin|kya|paise|paisa|dost|yaar|bhai|mera|mere|kaise|karna|wala|udhaa?r|hisaa?b|wapas)\b", re.I)


def _lines(path) -> Iterator[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            yield json.loads(line)


def _legacy() -> Iterator[dict[str, Any]]:
    for path in sorted(LEGACY_RAW_DIR.glob("*.jsonl")):
        for r in _lines(path):
            platform = r.get("platform") or "unknown"
            source = LEGACY_SOURCE.get(platform, platform)
            record_type = {"play_store": "review", "app_store": "review", "youtube": "comment"}.get(source, "discussion")
            community = r.get("community_or_source") or source
            if "alt_github_repos" in path.name or "fdroid" in path.name:
                source, record_type = "product_listing", "product_listing"
            elif "show_hn" in path.name:
                record_type = "product_pitch"
            elif source == "github":
                record_type = "feature_request"
            title = strip_html(r.get("title") or "")
            text = strip_html(r.get("text") or "")
            if source == "youtube":
                community = "youtube"
            yield {
                "record_id": r["record_id"], "source": source, "community": community, "record_type": record_type,
                "app": r.get("app_key") or "", "url": r.get("url") or "", "title": title, "parent_text": "",
                "text": text, "posted_at": r.get("posted_at") or "", "fetched_at": r.get("fetched_at") or "",
                "rating": r.get("rating"), "storefront": r.get("country") if source in ("play_store", "app_store") else "",
                "setting_query": "",
            }


def _fresh() -> Iterator[dict[str, Any]]:
    for path in sorted(RAW_DIR.glob("*.jsonl")):
        for r in _lines(path):
            yield {**r, "app": "", "rating": None, "storefront": ""}


def _enrich(r: dict[str, Any]) -> dict[str, Any]:
    r["text"], _ = redact_pii(r["text"])
    r["title"], _ = redact_pii(r["title"])
    r["parent_text"], _ = redact_pii(r.get("parent_text") or "")
    hit = INDIA.search(r["text"])
    r["country"] = "in" if hit else "unknown"
    r["country_evidence"] = hit.group(0) if hit else ""
    if re.search(r"[ऀ-ॿ]", r["text"]):
        r["language"] = "hi"
    elif len(HINGLISH.findall(r["text"])) >= 2:
        r["language"] = "hinglish"
    elif sum(c.isascii() for c in r["text"]) >= 0.85 * max(1, len(r["text"])):
        r["language"] = "en"
    else:
        r["language"] = "other"
    r["terms_risk"] = TERMS_RISK.get(r["source"], "")
    r["direct_link"] = bool(r["url"]) and r["source"] not in ("app_store", "product_listing")
    r["delete_by"] = ""
    if r["source"] == "youtube" and r["fetched_at"]:
        fetched = datetime.fromisoformat(r["fetched_at"].replace("Z", "+00:00"))
        r["delete_by"] = (fetched + timedelta(days=30)).date().isoformat()
    text = r["text"]
    behaviour = len(BEHAVIOUR.findall(text))
    r["behaviour_hits"] = behaviour
    r["is_candidate"] = (
        r["record_type"] not in ("product_listing", "product_pitch")
        and len(text) >= 25
        and (behaviour > 0 or bool(SPLIT.search(text)))
        and bool(MONEY_OR_PEOPLE.search(text))
    )
    return r


def build_corpus() -> dict[str, Any]:
    by_id: dict[str, dict[str, Any]] = {}
    seen_text: set[str] = set()
    duplicates = 0
    # Fresh records first: they carry parent context that legacy rows lack.
    for row in [*_fresh(), *_legacy()]:
        if not row["text"] or row["record_id"] in by_id:
            duplicates += bool(row["text"])
            continue
        norm = re.sub(r"\W+", "", row["text"].lower())
        if len(norm) < 30:
            norm = f"{norm}|{row['url']}"
        key = hashlib.sha256(norm.encode()).hexdigest()
        url_key = row["url"] if row["source"] in ("youtube", "hackernews", "github") else ""
        if key in seen_text or (url_key and url_key in seen_text):
            duplicates += 1
            continue
        seen_text.add(key)
        if url_key:
            seen_text.add(url_key)
        by_id[row["record_id"]] = _enrich(row)
    CORPUS.parent.mkdir(parents=True, exist_ok=True)
    CORPUS.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in by_id.values()), encoding="utf-8")
    rows = list(by_id.values())
    return {
        "records": len(rows),
        "duplicates_removed": duplicates,
        "candidates": sum(r["is_candidate"] for r in rows),
        "by_source": dict(Counter(r["source"] for r in rows)),
        "candidates_by_source": dict(Counter(r["source"] for r in rows if r["is_candidate"])),
    }


def load_corpus() -> list[dict[str, Any]]:
    return list(_lines(CORPUS))


def manifest_ids() -> set[str]:
    """Every record already placed in a batch to be read."""
    ids: set[str] = set()
    for path in BATCH_DIR.glob("*_manifest.json"):
        ids |= set(json.loads(path.read_text(encoding="utf-8")).values())
    return ids


def excerpt(text: str, full_to: int = 600, head: int = 220, side: int = 130, limit: int = 900) -> str:
    """The whole text if short; otherwise the opening and the passages around each keyword match."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= full_to:
        return text
    spans = [[0, head]]
    for hit in sorted([*BEHAVIOUR.finditer(text), *SPLIT.finditer(text)], key=lambda m: m.start()):
        start, end = max(0, hit.start() - side), min(len(text), hit.end() + side)
        if start <= spans[-1][1]:
            spans[-1][1] = max(end, spans[-1][1])
        else:
            spans.append([start, end])
        if sum(b - a for a, b in spans) >= limit:
            break
    return " … ".join(text[a:b] for a, b in spans)[:limit + 60]


# Terms for a second look at records the first keywords skipped.
WIDER = re.compile(
    r"\b(balances?|debts?|calculat\w*|roommates?|flatmates?|trips?|partial\w*|expenses?|subscription|remind\w*)\b", re.I
)


# The second read: reviews of splitting apps that the first keywords skipped but that are often relevant.
SPLIT_APPS = {"splitwise", "tricount", "splid", "settleup", "splitkaro", "splitser", "kittysplit", "hisaab"}
TOPUP = re.compile(
    r"\b(balances?|debts?|calculat\w*|roommates?|flatmates?|flatting|trips?|partial\w*|expenses?|subscri\w*|remind\w*|"
    r"edit\w*|sync\w*|transactions?|entr(?:y|ies)|per day|a day|daily|currenc\w*|owes?|bills?)\b", re.I
)


def batch_rows(name: str, rows: list[dict[str, Any]], max_chars: int = 45_000) -> int:
    """Write every given record into numbered batches, grouped by source, plus the manifest."""
    order = {"play_store": 0, "app_store": 1, "mastodon": 2, "devto": 3, "blog_comment": 4, "stackexchange": 5,
             "youtube": 6, "lemmy": 7, "github": 8, "hackernews": 9}
    stores = ("play_store", "app_store")

    def group(r: dict[str, Any]) -> str:
        return (r["app"] or "") if r["source"] in stores else re.sub(r"\s+", " ", r["title"])[:80]

    rows = sorted(rows, key=lambda r: (order.get(r["source"], 99), r["source"], group(r), r["record_id"]))
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, str] = {}
    lines: list[str] = []
    size, part, previous = 0, 1, None

    def flush() -> None:
        nonlocal lines, size, part, previous
        if lines:
            (BATCH_DIR / f"{name}_{part:02d}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
            part += 1
        lines, size, previous = [], 0, None

    for i, r in enumerate(rows, 1):
        if lines and (size > max_chars or r["source"] != rows[i - 2]["source"]):
            flush()
        manifest[str(i)] = r["record_id"]
        head = (r["source"], group(r))
        if head != previous:
            lines.append(f"## {head[0]} | {head[1]}")
            size += len(lines[-1])
            previous = head
        parent = f"(re: {excerpt(r['parent_text'])[:90]}) " if r.get("parent_text") else ""
        lines.append(f"{i} [] {parent}{excerpt(r['text'])}")
        size += len(lines[-1])
    flush()
    (BATCH_DIR / f"{name}_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return len(manifest)


def unread(kind: str, limit: int = 0, seed: int = 23) -> list[dict[str, Any]]:
    """Records not in any batch yet: keyword matches, a random sample of the rest, or wider-term matches."""
    done = manifest_ids()
    rows = [r for r in load_corpus() if r["record_id"] not in done]
    if kind == "candidates":
        return [r for r in rows if r["is_candidate"]]
    rows = [r for r in rows if not r["is_candidate"] and len(r["text"]) >= 40
            and r["record_type"] not in ("product_listing", "product_pitch")]
    if kind == "wider":
        rows = [r for r in rows if WIDER.search(r["text"])]
    if kind == "topup":
        rows = [r for r in rows
                if BEHAVIOUR.search(r["text"]) or SPLIT.search(r["text"])
                or (r["source"] in ("play_store", "app_store") and r["app"] in SPLIT_APPS and TOPUP.search(r["text"]))]
    if limit:
        rows = random.Random(seed).sample(sorted(rows, key=lambda r: r["record_id"]), min(limit, len(rows)))
    return rows


# Records to READ per source in the pilot (not all will pass the relevance gate).
PILOT_QUOTA = {"play_store": 150, "youtube": 170, "hackernews": 90, "stackexchange": 90, "github": 80,
               "blog_comment": 50, "lemmy": 40, "app_store": 30, "mastodon": 10, "devto": 3}


def sample_batches(name: str = "pilot", quota: dict[str, int] | None = None, batch_size: int = 70, seed: int = 11) -> int:
    """Write numbered text batches for reading plus a manifest mapping number -> record_id."""
    quota = quota or PILOT_QUOTA
    rng = random.Random(seed)
    pool = [r for r in load_corpus() if r["is_candidate"]]
    picked: list[dict[str, Any]] = []
    for source, n in quota.items():
        rows = sorted((r for r in pool if r["source"] == source), key=lambda r: r["record_id"])
        rng.shuffle(rows)
        # Half the slots go to text with settlement behaviour words, half are random candidates.
        rich = [r for r in rows if r["behaviour_hits"] >= 2 and len(r["text"]) >= 80][: n // 2]
        chosen = {r["record_id"] for r in rich}
        rest = [r for r in rows if r["record_id"] not in chosen][: n - len(rich)]
        picked.extend(rich + rest)
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for i, r in enumerate(picked, 1):
        manifest[str(i)] = r["record_id"]
    for b in range(0, len(picked), batch_size):
        lines = []
        for i, r in enumerate(picked[b : b + batch_size], b + 1):
            context = r["title"][:70] if r["source"] not in ("play_store", "app_store") else (r["app"] or r["title"][:30])
            parent = f" (reply to: {r['parent_text'][:100]})" if r.get("parent_text") else ""
            lines.append(f"{i} [{r['source']}|{context}]{parent} {r['text'][:520]}")
        (BATCH_DIR / f"{name}_{b // batch_size + 1:02d}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (BATCH_DIR / f"{name}_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return len(picked)
