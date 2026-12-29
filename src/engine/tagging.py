"""Import tags written after reading each record, and validate them against the codebook.

Tag line formats (one per record, number refers to the batch manifest):
    read: 1-150               records in this range that have no line of their own are rejected
    12|n                      not about people sharing / recovering a cost
    n: 12,13                  the same for several records
    13|u                      unsure
    lim: 14,15                lines that recur hundreds of times have a list form (see SHORTHAND);
    limswi: 16                the quote is the record's own sentence about the limit or the failure
    rel: 17
    14|setting|stage|kind|driver|channel|role|workaround|need|outcome|polarity|money|conf|evidence[|english translation]
Every coded value must exist in config/codebook.yaml and the evidence must be quoted from the record.
"""

from __future__ import annotations

import json
import re
from typing import Any

import yaml

from src.engine import BATCH_DIR, ENGINE_DIR, ROOT, TAG_DIR
from src.engine.corpus import load_corpus

CODEBOOK = ROOT / "config" / "codebook.yaml"
TAGS = ENGINE_DIR / "tags.jsonl"
TAGGER = "claude-sonnet-5-6 (single pass, not human-validated)"


_LIMIT = {"setting": "uns", "stage": "log", "kind": "opn", "driver": "lim", "channel": "-", "role": "-",
          "workaround": "-", "need": "fre", "outcome": "-", "polarity": "f", "money": "unclear"}
_LIMIT_WORDS = (r"limit|per day|a day|daily|restrict|paywall", r"\d+ (expense|transaction|entr)|premium|subscri|\bpro\b|paid|pay\b|free")
_PRAISE = {"stage": "log", "kind": "prs", "driver": "-", "channel": "-", "role": "-", "workaround": "-", "need": "-",
           "outcome": "-", "polarity": "s", "money": "shared"}
SHORTHAND = {
    "trip": ({"setting": "trp", **_PRAISE}, (r"\btrips?\b|travel|holiday|vacation|\btour|getaway",)),
    "flat": ({"setting": "flt", **_PRAISE}, (r"flat ?mate|room ?mate|house ?mate|\brooms?\b|roomie|rommie|\bflat\b|household|hostel",)),
    "lim": (_LIMIT, _LIMIT_WORDS),
    "limswi": ({**_LIMIT, "workaround": "swi"}, _LIMIT_WORDS),
    "rel": ({**_LIMIT, "kind": "bug", "driver": "rel", "need": "-"},
            (r"crash|sync|lost|\bloss\b|eras|disappear|missing|vanish|gone|freez|hang|not (working|loading|opening|saving)",
             r"error|bug|delet|log[ -]?(in|out)|sign[ -]?(in|up)|otp|connect|register|not work|doesn'?t (work|load|open)|unable|can'?t|server|stuck|slow|fails|not (been )?(working|showing|updat)|blank|took time|didn'?t")),
}


def sentence_with(text: str, patterns: tuple[str, ...], limit: int = 160) -> str:
    """The first sentence that matches the strongest pattern, copied from the text."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+|\n+", text) if s.strip()]
    for pattern in patterns:
        for sentence in sentences:
            hit = re.search(pattern, sentence, re.I)
            if not hit:
                continue
            if len(sentence) <= limit:
                return sentence
            start = max(0, min(hit.start() - limit // 2, len(sentence) - limit))
            piece = sentence[start:start + limit]
            if start:
                piece = piece.partition(" ")[2]
            if start + limit < len(sentence):
                piece = piece.rpartition(" ")[0]
            return piece
    return ""


def load_codebook() -> dict[str, Any]:
    return yaml.safe_load(CODEBOOK.read_text(encoding="utf-8"))


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace("’", "'").replace("‘", "'")).strip()


def evidence_ok(evidence: str, text: str) -> bool:
    hay = _squash(text)
    parts = [p for p in (_squash(x) for x in evidence.split("...")) if p]
    return bool(parts) and all(p in hay for p in parts)


def import_tags(name: str = "pilot") -> dict[str, Any]:
    book = load_codebook()
    fields: list[str] = list(book["fields"])
    manifest = json.loads((BATCH_DIR / f"{name}_manifest.json").read_text(encoding="utf-8"))
    corpus = {r["record_id"]: r for r in load_corpus()}
    existing: dict[str, dict[str, Any]] = {}
    if TAGS.exists():
        for line in TAGS.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            existing[row["record_id"]] = row

    errors: list[str] = []
    seen: set[str] = set()
    ranges: list[tuple[int, int]] = []
    for path in sorted(TAG_DIR.glob(f"{name}_*.tags")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            if line.startswith("read:"):
                low, _, high = line[5:].strip().partition("-")
                ranges.append((int(low), int(high)))
                continue
            key, _, rest = line.partition(":")
            if key in SHORTHAND:
                codes, patterns = SHORTHAND[key]
                for num in (x.strip() for x in rest.split(",") if x.strip()):
                    record_id = manifest.get(num)
                    if record_id not in corpus or num in seen:
                        errors.append(f"{num}: bad or repeated number in {key}")
                        continue
                    seen.add(num)
                    evidence = sentence_with(corpus[record_id]["text"], patterns)
                    if not evidence:
                        errors.append(f"{num}: no sentence for {key}; write a full line")
                        continue
                    existing[record_id] = {
                        "record_id": record_id, "gate": "pass", **codes, "confidence": "medium",
                        "evidence": evidence, "translation": "", "tagger": TAGGER, "codebook_version": book["version"],
                    }
                continue
            if line.startswith("n:"):  # compact list of rejected record numbers
                for num in (x.strip() for x in line[2:].split(",") if x.strip()):
                    record_id = manifest.get(num)
                    if record_id is None or num in seen:
                        errors.append(f"{num}: bad or repeated reject")
                        continue
                    seen.add(num)
                    existing[record_id] = {"record_id": record_id, "gate": "reject"}
                continue
            parts = [p.strip() for p in line.split("|")]
            num = parts[0]
            record_id = manifest.get(num)
            if record_id is None or record_id not in corpus:
                errors.append(f"{num}: not in manifest")
                continue
            if num in seen:
                errors.append(f"{num}: tagged twice")
                continue
            seen.add(num)
            if parts[1] in ("n", "u"):
                existing[record_id] = {"record_id": record_id, "gate": {"n": "reject", "u": "unsure"}[parts[1]]}
                continue
            if len(parts) < len(fields) + 3:
                errors.append(f"{num}: expected {len(fields) + 3} columns, got {len(parts)}")
                continue
            codes = dict(zip(fields, parts[1 : 1 + len(fields)]))
            bad = [f"{f}={v}" for f, v in codes.items() if v not in book["fields"][f]["codes"]]
            conf, evidence = parts[1 + len(fields)], parts[2 + len(fields)]
            translation = parts[3 + len(fields)] if len(parts) > 3 + len(fields) else ""
            record = corpus[record_id]
            if bad:
                errors.append(f"{num}: unknown code {bad}")
            elif conf not in ("h", "m", "l"):
                errors.append(f"{num}: confidence {conf!r}")
            elif not evidence_ok(evidence, f"{record['text']} {record['title']}"):
                errors.append(f"{num}: evidence not found in record: {evidence!r}")
            else:
                existing[record_id] = {
                    "record_id": record_id, "gate": "pass", **codes,
                    "confidence": {"h": "high", "m": "medium", "l": "low"}[conf],
                    "evidence": evidence, "translation": translation,
                    "tagger": TAGGER, "codebook_version": book["version"],
                }
    for low, high in ranges:
        for num in map(str, range(low, high + 1)):
            if num in manifest and num not in seen:
                seen.add(num)
                existing[manifest[num]] = {"record_id": manifest[num], "gate": "reject"}
    TAGS.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in existing.values()), encoding="utf-8")
    untagged = sorted(set(manifest) - seen, key=int)
    gates: dict[str, int] = {}
    for row in existing.values():
        gates[row["gate"]] = gates.get(row["gate"], 0) + 1
    return {"imported": len(seen), "gates": gates, "errors": errors, "untagged": len(untagged), "first_untagged": untagged[:5]}


def load_tags() -> dict[str, dict[str, Any]]:
    if not TAGS.exists():
        return {}
    rows = [json.loads(line) for line in TAGS.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {r["record_id"]: r for r in rows}
