"""Collectors that use official public APIs only. No HTML scraping, no logins.

Author names are never stored. Each run merges into data/engine/raw/<source>.jsonl,
so re-running adds new records without duplicating old ones.
"""

from __future__ import annotations

import gzip
import hashlib
import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Iterable

import yaml

from src.engine.env import load_env_file
from src.engine import RAW_DIR, ROOT

USER_AGENT = "expense-settlement-research/0.1 (academic, non-commercial)"
QUERIES = ROOT / "config" / "engine_queries.yaml"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def strip_html(text: str) -> str:
    text = re.sub(r"(?i)<(br|/p|/li)\s*/?>", " ", text or "")
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def get_json(url: str, params: dict[str, Any] | None = None, retries: int = 2) -> tuple[Any, dict[str, str]]:
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Encoding": "gzip"})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return json.loads(body.decode("utf-8")), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 429) or attempt == retries:
                # A refusal is a refusal: do not hammer or work around it.
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries:
                raise
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("unreachable")


def record(source: str, native_id: str, *, url: str, text: str, record_type: str, posted_at: str = "",
           title: str = "", parent_text: str = "", setting_query: str = "", query: str = "",
           community: str = "") -> dict[str, Any]:
    digest = hashlib.sha256(f"{source}:{native_id}".encode()).hexdigest()[:14]
    return {
        "record_id": f"{source[:3]}_{digest}",
        "source": source,
        "community": community or source,
        "record_type": record_type,
        "url": url,
        "title": strip_html(title),
        "parent_text": strip_html(parent_text)[:600],
        "text": strip_html(text),
        "posted_at": posted_at,
        "fetched_at": now_iso(),
        "setting_query": setting_query,
        "query": query,
    }


def merge_write(source: str, rows: Iterable[dict[str, Any]]) -> int:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / f"{source}.jsonl"
    merged: dict[str, dict[str, Any]] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                merged[row["record_id"]] = row
    for row in rows:
        if row["text"]:
            merged[row["record_id"]] = row
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in merged.values()), encoding="utf-8")
    return len(merged)


def _iso(ts: int | float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def hackernews(cfg: dict[str, Any]) -> int:
    rows = []
    for setting, queries in cfg.items():
        for q in queries:
            for tag, kind in (("comment", "discussion"), ("story", "discussion")):
                data, _ = get_json("https://hn.algolia.com/api/v1/search",
                                   {"query": q, "tags": tag, "hitsPerPage": 60 if tag == "comment" else 20})
                for h in data.get("hits", []):
                    text = h.get("comment_text") or h.get("story_text") or h.get("title") or ""
                    rows.append(record("hackernews", h["objectID"], url=f"https://news.ycombinator.com/item?id={h['objectID']}",
                                       text=text, record_type=kind, posted_at=h.get("created_at", ""),
                                       title=h.get("story_title") or h.get("title") or "", setting_query=setting, query=q))
                time.sleep(1)
    return merge_write("hackernews", rows)


def stackexchange(cfg: dict[str, Any]) -> int:
    rows = []
    key = os.environ.get("STACKEXCHANGE_KEY", "")
    try:
        for site in cfg["sites"]:
            for setting, queries in cfg["queries"].items():
                for q in queries:
                    params = {"q": q, "site": site, "pagesize": 30, "sort": "relevance", "order": "desc", "filter": "withbody"}
                    if key:
                        params["key"] = key
                    data, _ = get_json("https://api.stackexchange.com/2.3/search/advanced", params)
                    for it in data.get("items", []):
                        rows.append(record("stackexchange", f"{site}:{it['question_id']}", url=it["link"],
                                           text=f"{it.get('title', '')}. {strip_html(it.get('body', ''))}",
                                           record_type="discussion", posted_at=_iso(it["creation_date"]),
                                           title=it.get("title", ""), setting_query=setting, query=q,
                                           community=f"stackexchange:{site}"))
                    if data.get("quota_remaining", 99) < 5:
                        return merge_write("stackexchange", rows)
                    time.sleep(max(1, int(data.get("backoff", 0))))
    except urllib.error.HTTPError as exc:
        print(f"  stackexchange stopped: HTTP {exc.code}")
    return merge_write("stackexchange", rows)


def github(cfg: dict[str, Any]) -> int:
    rows: list[dict[str, Any]] = []
    titles: dict[str, str] = {}
    headers_left = 60

    def pages(url: str, params: dict[str, Any], max_pages: int):
        nonlocal headers_left
        for page in range(1, max_pages + 1):
            if headers_left <= 2:
                return
            data, headers = get_json(url, {**params, "per_page": 100, "page": page})
            headers_left = int(headers.get("X-RateLimit-Remaining", headers.get("x-ratelimit-remaining", 0)))
            yield from data
            time.sleep(2)
            if len(data) < 100:
                return

    try:
        for repo in cfg["repos"]:
            base = f"https://api.github.com/repos/{repo}"
            for it in pages(f"{base}/issues", {"state": "all"}, 6):
                titles[it["url"]] = it["title"]
                if "pull_request" in it or (it.get("user") or {}).get("type") == "Bot":
                    continue
                labels = " ".join(l["name"] for l in it.get("labels", []))
                kind = "bug_report" if "bug" in labels.lower() else "feature_request"
                rows.append(record("github", str(it["id"]), url=it["html_url"], text=f"{it['title']}. {(it.get('body') or '')[:2000]}",
                                   record_type=kind, posted_at=it["created_at"], title=it["title"],
                                   setting_query="apps", query=repo, community=f"github:{repo}"))
            for c in pages(f"{base}/issues/comments", {"sort": "created", "direction": "desc"}, 4):
                if (c.get("user") or {}).get("type") == "Bot" or "/pull/" in c["html_url"]:
                    continue
                rows.append(record("github", f"c{c['id']}", url=c["html_url"], text=(c.get("body") or "")[:1500],
                                   record_type="comment", posted_at=c["created_at"], title=titles.get(c["issue_url"], ""),
                                   setting_query="apps", query=repo, community=f"github:{repo}"))
    except urllib.error.HTTPError as exc:
        print(f"  github stopped: HTTP {exc.code}")
    return merge_write("github", rows)


def lemmy(cfg: dict[str, Any]) -> int:
    rows = []
    base = cfg["instance"]
    try:
        for setting, queries in cfg["queries"].items():
            for q in queries:
                data, _ = get_json(f"{base}/api/v3/search", {"q": q, "type_": "All", "limit": 40, "sort": "TopAll"})
                for p in data.get("posts", []):
                    post = p["post"]
                    rows.append(record("lemmy", post["ap_id"], url=post["ap_id"], text=f"{post['name']}. {post.get('body') or ''}",
                                       record_type="discussion", posted_at=post.get("published", ""), title=post["name"],
                                       setting_query=setting, query=q))
                for c in data.get("comments", []):
                    com = c["comment"]
                    rows.append(record("lemmy", com["ap_id"], url=com["ap_id"], text=com.get("content", ""),
                                       record_type="comment", posted_at=com.get("published", ""),
                                       title=(c.get("post") or {}).get("name", ""), setting_query=setting, query=q))
                merge_write("lemmy", rows)
                time.sleep(cfg["delay_seconds"])
    except urllib.error.HTTPError as exc:
        print(f"  lemmy stopped: HTTP {exc.code}")
    return merge_write("lemmy", rows)


def mastodon(cfg: dict[str, Any]) -> int:
    rows = []
    for tag in cfg["tags"]:
        try:
            data, _ = get_json(f"{cfg['instance']}/api/v1/timelines/tag/{tag}", {"limit": 40})
        except urllib.error.HTTPError as exc:
            print(f"  mastodon #{tag}: HTTP {exc.code}")
            continue
        for s in data:
            rows.append(record("mastodon", s["id"], url=s.get("url") or s.get("uri"), text=s.get("content", ""),
                               record_type="discussion", posted_at=s.get("created_at", ""), title=f"#{tag}",
                               setting_query="apps", query=tag))
        time.sleep(2)
    return merge_write("mastodon", rows)


def blog_comments(cfg: dict[str, Any]) -> int:
    rows = []
    for site in cfg["sites"]:
        titles: dict[int, str] = {}
        for q in cfg["queries"]:
            try:
                data, _ = get_json(f"{site}/wp-json/wp/v2/comments", {"search": q, "per_page": 50})
                need = sorted({c["post"] for c in data} - titles.keys())
                if need:
                    time.sleep(3)
                    posts, _ = get_json(f"{site}/wp-json/wp/v2/posts",
                                        {"include": ",".join(map(str, need[:100])), "per_page": 100, "_fields": "id,title"})
                    titles.update({p["id"]: p["title"]["rendered"] for p in posts})
            except (urllib.error.URLError, ValueError) as exc:
                print(f"  {site} '{q}': {exc}")
                continue
            host = urllib.parse.urlparse(site).netloc.removeprefix("www.")
            for c in data:
                rows.append(record("blog_comment", f"{host}:{c['id']}", url=c["link"], text=c["content"]["rendered"],
                                   record_type="comment", posted_at=c.get("date", ""), title=titles.get(c["post"], ""),
                                   setting_query="", query=q, community=host))
            time.sleep(5)
    return merge_write("blog_comment", rows)


def youtube(cfg: dict[str, Any]) -> int:
    """YouTube Data API v3. Stored text must be refreshed or deleted within 30 days (see `engine.py purge`)."""
    key = os.environ.get("YOUTUBE_API_KEY", "")
    if not key:
        print("  youtube: no YOUTUBE_API_KEY, skipped")
        return 0
    api = "https://www.googleapis.com/youtube/v3"
    rows: list[dict[str, Any]] = []
    seen_videos: set[str] = set()
    try:
        for setting, queries in cfg["queries"].items():
            for q in queries:
                found, _ = get_json(f"{api}/search", {"part": "snippet", "q": q, "type": "video", "regionCode": "IN",
                                                      "maxResults": cfg["videos_per_query"], "key": key})
                for item in found.get("items", []):
                    vid = item["id"]["videoId"]
                    if vid in seen_videos:
                        continue
                    seen_videos.add(vid)
                    title = item["snippet"]["title"]
                    token = ""
                    for _ in range(cfg["comment_pages"]):
                        params = {"part": "snippet,replies", "videoId": vid, "maxResults": 100, "order": "relevance",
                                  "textFormat": "plainText", "key": key}
                        if token:
                            params["pageToken"] = token
                        try:
                            data, _h = get_json(f"{api}/commentThreads", params)
                        except urllib.error.HTTPError:
                            break  # comments disabled on this video
                        for thread in data.get("items", []):
                            top = thread["snippet"]["topLevelComment"]
                            comments = [(top, "")]
                            parent = top["snippet"].get("textDisplay", "")
                            comments += [(r, parent) for r in (thread.get("replies") or {}).get("comments", [])]
                            for com, parent_text in comments:
                                rows.append(record("youtube", com["id"], url=f"https://www.youtube.com/watch?v={vid}&lc={com['id']}",
                                                   text=com["snippet"].get("textDisplay", ""), record_type="comment",
                                                   posted_at=com["snippet"].get("publishedAt", ""), title=title,
                                                   parent_text=parent_text, setting_query=setting, query=q))
                        token = data.get("nextPageToken", "")
                        if not token:
                            break
                merge_write("youtube", rows)
    except urllib.error.HTTPError as exc:
        # Never print the URL: it carries the API key.
        print(f"  youtube stopped: HTTP {exc.code}")
    return merge_write("youtube", rows)


COLLECTORS = {
    "hackernews": hackernews,
    "stackexchange": stackexchange,
    "github": github,
    "lemmy": lemmy,
    "mastodon": mastodon,
    "blog_comments": blog_comments,
    "youtube": youtube,
}


def run(names: list[str] | None = None) -> None:
    load_env_file()
    cfg = yaml.safe_load(QUERIES.read_text(encoding="utf-8"))
    for name in names or list(COLLECTORS):
        try:
            total = COLLECTORS[name](cfg[name])
            print(f"[collect] {name}: {total} records on disk", flush=True)
        except Exception as exc:  # one source failing must not stop the others
            print(f"[collect] {name} FAILED: {type(exc).__name__}: {getattr(exc, 'code', '') or exc}", flush=True)
