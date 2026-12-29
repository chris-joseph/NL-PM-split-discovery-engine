#!/usr/bin/env python3
"""Discovery pipeline: collect -> corpus -> sample -> (read and tag) -> tag-import -> build -> serve."""

from __future__ import annotations

import argparse
import json
import sys

from src.engine import BATCH_DIR


def _show(value: object) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    collect = commands.add_parser("collect", help="fetch from public APIs into data/engine/raw")
    collect.add_argument("sources", nargs="*", help="default: all")
    corpus = commands.add_parser("corpus", help="merge, redact and dedupe everything stored")
    corpus.add_argument("--force", action="store_true", help="rebuild even though tags refer to the current corpus")
    sample = commands.add_parser("sample", help="write numbered batches to read")
    sample.add_argument("--name", default="pilot")
    sample.add_argument("--unread", choices=["candidates", "others", "wider", "topup"],
                        help="batch records not yet in any batch instead of a quota sample")
    sample.add_argument("--limit", type=int, default=0, help="random sample size for --unread others/wider")
    imports = commands.add_parser("tag-import", help="validate and import tag files")
    imports.add_argument("--name", default="pilot")
    commands.add_parser("build", help="write records.csv, engine.db, dashboard.html and the review sheet")
    purge = commands.add_parser("purge", help="remove one source everywhere (dry run without --apply)")
    purge.add_argument("source")
    purge.add_argument("--apply", action="store_true")
    ask = commands.add_parser("ask", help="answer a question from the kept records")
    ask.add_argument("question")
    args = parser.parse_args()

    if args.command == "collect":
        from src.engine import collect as collector

        unknown = set(args.sources) - set(collector.COLLECTORS)
        if unknown:
            parser.error(f"unknown sources {sorted(unknown)}; choose from {sorted(collector.COLLECTORS)}")
        _show(collector.run(args.sources or None))
    elif args.command == "corpus":
        from src.engine import corpus as builder

        if any(BATCH_DIR.glob("*_manifest.json")) and not args.force:
            print("Tags are tied to the current corpus. Re-run with --force, then check `build` still succeeds.")
            return 1
        stats = builder.build_corpus()
        _show(stats)
    elif args.command == "sample":
        from src.engine import corpus as builder

        if (BATCH_DIR / f"{args.name}_manifest.json").exists():
            print(f"A sample named {args.name!r} already exists; pick another --name so its tags stay aligned.")
            return 1
        if args.unread:
            _show({"batched": builder.batch_rows(args.name, builder.unread(args.unread, args.limit))})
        else:
            _show({"sampled": builder.sample_batches(args.name)})
    elif args.command == "tag-import":
        from src.engine import tagging

        result = tagging.import_tags(args.name)
        _show(result)
        return 1 if result["errors"] else 0
    elif args.command == "build":
        from src.engine import build

        _show(build.build())
    elif args.command == "purge":
        from src.engine.purge import purge as run_purge

        _show(run_purge(args.source, args.apply))
        if args.apply:
            print("Done. Run `python engine.py build` to rebuild the outputs.")
    elif args.command == "ask":
        from src.engine import ask as asker

        _show(asker.answer(args.question))
    return 0


if __name__ == "__main__":
    sys.exit(main())
