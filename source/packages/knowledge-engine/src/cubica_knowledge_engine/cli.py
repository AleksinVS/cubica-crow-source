"""Engineering-only CLI. Provider use requires an explicit configuration file."""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import asdict
from pathlib import Path

from llmw2.bundle.origin import Origin
from llmw2.bundle.store import WikiStore

from .engineering import document, erase_fragment_cache, open_wiki, patch, read, search_data, select
from .native_files import safe_root, snapshot
from .profile import check_profile
from .protocol import EngineError
from .providers import ExplicitProviders


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Engineering CROW Wiki (no server or automatic Git publication)")
    p.add_argument("--bundle", type=Path, required=True, help="Explicit engineering corpus working directory")
    p.add_argument("--config", type=Path, help="Explicit JSON provider configuration; environment profiles require explicit opt-in")
    p.add_argument("--json", action="store_true", help="Print structured result")
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Initialize an empty engineering corpus without a model")
    search = commands.add_parser("search", help="List articles or search with BM25 or a literal substring offline")
    search.add_argument("question", nargs="?")
    search.add_argument("--mode", choices=("ranked", "literal"), default="ranked")
    search.add_argument("--where", help="Exact values and numeric ranges in a JSON object")
    search.add_argument("--limit", type=int, default=8)
    search.add_argument("--offset", type=int, default=0)
    search.add_argument("--include-sources", action="store_true", help="Include raw Markdown when searching literally")
    for name in ("select", "ask"):
        commands.add_parser(name).add_argument("question")
    ingest = commands.add_parser("ingest")
    ingest.add_argument("text")
    ingest.add_argument("--title", required=True)
    ingest.add_argument("--source-id", required=True)
    ingest.add_argument("--source-version", required=True)
    file = commands.add_parser("ingest-file")
    file.add_argument("file", type=Path)
    file.add_argument("--source-id", required=True)
    file.add_argument("--source-version", required=True)
    read = commands.add_parser("read")
    read.add_argument("path")
    read.add_argument("--revision", dest="expected_revision")
    read.add_argument("--offset", type=int, default=0)
    read.add_argument("--limit", type=int, default=20000)
    read.add_argument("--question")
    patch = commands.add_parser("patch")
    patch.add_argument("path")
    patch.add_argument("old_text")
    patch.add_argument("new_text")
    patch.add_argument("--revision", dest="expected_revision", required=True)
    commands.add_parser("forget").add_argument("origin_key")
    for name in ("check", "health", "audit"):
        commands.add_parser(name)
    return p


def legacy_forget(root: Path, origin_key: str, provider: ExplicitProviders) -> dict:
    # Explicit compatibility only. Normal native engineering never imports the
    # product Engine or constructs its request/schema envelope.
    from .engine import Engine
    with erase_fragment_cache(root):
        engine = Engine({"version": 1, "kind": "request", "id": "engineering-cli", "space_id": "engineering",
                         "revision": "working-copy", "bundle": str(root), "operation": "forget",
                         "args": {"origin_key": origin_key}}, provider, engineering=True)
        try:
            return engine.execute()
        finally:
            engine.close()


def main() -> None:
    args = parser().parse_args()
    logging.disable(logging.CRITICAL)
    wiki = None
    try:
        root = args.bundle.absolute()
        if args.command == "init":
            if root.is_symlink() or any(p.is_symlink() for p in root.parents):
                raise EngineError("invalid_bundle")
            root.mkdir(parents=True, exist_ok=True)
            snapshot(safe_root(str(root)), max_bytes=None)
            WikiStore(root, actor="cubica-crow/0.1.0").init()
            print("Engineering corpus initialized")
            return
        operation = args.command.replace("-", "_")
        root = safe_root(str(root))
        before = snapshot(root, max_bytes=None)
        # Local reads work even when configured credentials cannot be resolved.
        provider = ExplicitProviders(None if operation in ("search", "read") else args.config)
        if operation == "forget":
            result = legacy_forget(root, args.origin_key, provider)
        else:
            wiki = open_wiki(root, provider)
            if operation in ("ingest", "ingest_file"):
                origin = Origin("engineering", "local", args.source_id, version=args.source_version)
                if operation == "ingest":
                    ingested = wiki.ingest(args.text, title=args.title, origin=origin)
                else:
                    ingested = wiki.ingest_file(args.file.read_bytes(), args.file.name, origin=origin)
                data = {"action": ingested.action, "note": document(wiki, ingested.note),
                        "parts": [document(wiki, part.note) for part in ingested.parts]}
            elif operation == "search":
                filters = {}
                if args.where is not None:
                    try:
                        filters["where"] = json.loads(args.where)
                    except ValueError:
                        raise EngineError("invalid_request") from None
                data = search_data(wiki, {"mode": args.mode, "limit": args.limit, "offset": args.offset,
                                         "include_sources": args.include_sources, **filters,
                                         **({"question": args.question} if args.question is not None else {})}, before)
            elif operation == "select":
                data = {"notes": select(wiki, args.question)}
            elif operation == "ask":
                data = {"text": wiki.ask(args.question).text}
            elif operation == "read":
                data = read(wiki, args.path, expected_revision=args.expected_revision,
                            offset=args.offset, limit=args.limit, question=args.question)
            elif operation == "patch":
                data = {"note": patch(wiki, args.path, args.old_text, args.new_text,
                                      expected_revision=args.expected_revision)}
            elif operation == "check":
                data = {"problems": [asdict(p) for p in wiki.check()], "profile_problems": check_profile(root)}
            elif operation == "health":
                data = {"folders": [asdict(p) for p in wiki.taxonomy_health()]}
            elif operation == "audit":
                data = {"proposals": [asdict(p) for p in wiki.audit_routes(apply=False)]}
            else:
                raise EngineError("invalid_request")
            after = snapshot(root, max_bytes=None)
            changes = [{"path": p, "action": "added" if p not in before else "deleted" if p not in after else "modified",
                        **({"sha256": after[p]} if p in after else {})}
                       for p in sorted(before.keys() | after.keys()) if before.get(p) != after.get(p)]
            if operation in ("search", "select", "read", "check", "health", "audit", "ask") and changes:
                raise EngineError("operation_failed")
            if operation in ("ingest", "ingest_file", "patch") and check_profile(root, [c["path"] for c in changes if c["action"] != "deleted"]):
                raise EngineError("invalid_bundle")
            # Preserve CLI output compatibility; this is not a product request.
            result = {"version": 1, "kind": "result", "id": "engineering-cli", "ok": True,
                      "space_id": "engineering", "revision": "working-copy", "operation": operation,
                      "data": data, "changes": changes}
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        elif operation == "read":
            print(result["data"]["document"]["body"])
            print("Revision:", result["data"]["document"]["revision"])
            if result["data"]["next_offset"] is not None:
                print("Continue at offset:", result["data"]["next_offset"])
            if result["data"].get("rows"):
                print(result["data"]["rows"])
        elif operation == "ask":
            print(result["data"]["text"])
        elif operation == "search":
            for note in result["data"]["notes"]:
                offset = f" at character {note['match_offset']}" if "match_offset" in note else ""
                print(f"{note['path']} [{note['id']}] {note['revision']}{offset}\n{note['description']}\n")
            if "next_offset" in result["data"]:
                print("Continue at offset:", result["data"]["next_offset"])
        elif operation == "select":
            for note in result["data"]["notes"]:
                print(f"{note['path']} [{note['id']}] {note['revision']}\n{note['body']}\n")
        else:
            print(json.dumps(result["data"], indent=2, ensure_ascii=False, allow_nan=False))
    except EngineError as exc:
        print("Knowledge operation failed:", exc.code)
        raise SystemExit(1) from None
    except Exception:
        print("Knowledge operation failed: operation_failed")
        raise SystemExit(1) from None
    finally:
        if wiki:
            wiki.close()


if __name__ == "__main__":
    main()
