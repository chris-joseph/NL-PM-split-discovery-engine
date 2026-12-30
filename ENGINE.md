# Discovery engine

Collects public discussion about settling shared expenses, codes it record by record and shows the
patterns. Academic, non-commercial pilot. It replaces an earlier app; rows collected by that app are still read from `data/raw/`.

## See the results

```bash
pip install -r requirements.txt         # once, inside a virtual environment
.venv/bin/python engine_app.py          # http://127.0.0.1:8090
```

The server also has a **Records** page (`/records`: every collected record, with filters, search and CSV
download) and a **Sources** page (`/sources`: each app, video, thread and repository, with links). The **Ask** page (`/ask`) answers
questions from the relevant records and cites them.

Or open `data/engine/dashboard.html` in a browser (no Records, Sources or Ask pages). The full data set is
`data/engine/records.csv`; `gate` says what happened to each row (`pass`, `reject`, `unsure`, `not_read`).

## Pipeline

| Step | Command | Writes |
| :-- | :-- | :-- |
| Fetch from public APIs | `python engine.py collect [source ...]` | `data/engine/raw/` |
| Merge, redact, dedupe | `python engine.py corpus` | `data/engine/corpus.jsonl` |
| Sample batches to read | `python engine.py sample --name NAME [--unread ...]` | `data/engine/batches/` |
| Code the batches | written by the reader, format in `src/engine/tagging.py` | `data/engine/tags/` |
| Validate and import | `python engine.py tag-import --name NAME` | `data/engine/tags.jsonl` |
| Outputs | `python engine.py build` | CSV, SQLite, dashboard, review sheet |

Reading and coding is done by Claude in a session, not by a script. The key in `.env` is used only to
answer questions over the coded records. Codes are in `config/codebook.yaml`.

`--unread candidates` takes keyword matches not yet in any batch, and `--unread others --limit N` takes a
random sample of the rest, to see what the search terms miss. The samples read so far are `pilot`,
`round2`, `others`, `top`, `rest`, `rest2`, `rest3` and `rest4`; `build` reads all of them. `rest4` was
everything still unread, so every record in the current corpus is now coded.

A tag file can list recurring lines (`lim: 14,15`), which gives every listed record the same codes.

`build` writes two dashboards. `dashboard.html` holds everything. `dashboard_share.html` is a copy under
500,000 characters with fewer quotes, for showing inline; `build` fails if it cannot fit.

## Checking the codes

`data/engine/review_sheet.csv` holds 60 records (none from Stack Exchange) with blank columns for your own labels. Code meanings are in `review_legend.md`. My codes are in
`review_key.csv`; fill the sheet in before opening the key. `build` never overwrites the sheet.

## Source terms

- **YouTube:** the API terms require stored data to be refreshed or deleted within 30 days (by about
  25 January 2027 for this collection), and their rule on derived data may cover coding comments.
  `python engine.py purge youtube` lists what would go; add `--apply` to do it, then run `build`.
  It deletes `site_data/` too; after rebuilding, follow `DEPLOY.md` to remove the old copy from git history.
  It deletes every `.tar.gz` in `backups/` too, including `old-app-uncommitted-2026-12-28.tar.gz`, the only
  copy of the old app's `okf/` vault and `TAG_INDEX.md`. Files it lists under `check_by_hand_for_quotes`
  are not edited.
- **Google Play and Apple:** their terms restrict automated collection. Those rows come from the earlier
  project and are flagged `breach_risk`. Nothing new was fetched from either.
- **Stack Exchange:** CC BY-SA, so keep the source link with any quote. Left out of question answering.
- **GitHub:** publications built on this data need to be open access.
- **Reddit:** nothing collected.

`data/` and `backups/` are kept out of git. `site_data/`, the copy the site serves, is committed.
