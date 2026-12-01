"""Native Wiki operations on one host-supplied staging bundle."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import stat
from dataclasses import asdict, replace
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from llmw2 import __version__
from llmw2.agents.steps import CROW, StepContext
from llmw2.bundle.document import OKFDocument
from llmw2.bundle.origin import Origin
from llmw2.bundle.sheets import rows_for
from llmw2.bundle.store import WikiStore, body_hash, now_iso, write_atomic
from llmw2.bundle.tree import Note, _LINK, drop_links, join_see_also, link_target, split_see_also
from llmw2.config import ClassifierConfig, CrowConfig, EmbedderConfig, LLMConfig, WikiConfig
from llmw2.models.usage import UsageTracker
from llmw2.wiki import Wiki

from .models import Callback, CallbackClassifier, CallbackLLM
from .profile import check_profile
from .protocol import EngineError, validate
from .retrieval import search_page, select_notes

from .native_files import (
    MAX_BUNDLE_BYTES, PreservingStore, attach_original, deep_overlay, digest,
    document_path, guarded_merge, invalidate_verification, original_refs,
    read_document, retain_original, safe_root, snapshot,
)


class Engine:
    def __init__(self, request: dict[str, Any], callback: Callback, *, engineering: bool = False) -> None:
        self.request = validate(request, "request")
        self.callback = callback
        self.root = safe_root(request["bundle"])
        config = request.get("config", {})
        self.max_bundle_bytes = config.get("max_bundle_bytes", MAX_BUNDLE_BYTES)
        self.max_upload_bytes = config.get("max_upload_bytes", 25 * 1024 * 1024)
        self.before = snapshot(self.root, self.max_bundle_bytes)
        self.tombstone_path = self.root / ".llmw2/cubica-tombstones.json"
        self.tombstones = validate(json.loads(self.tombstone_path.read_text(encoding="utf-8")), "tombstones")["origin_keys"] if self.tombstone_path.exists() else []
        if __version__ != "1.0.5":
            raise EngineError("operation_failed")
        llm_cfg = LLMConfig(provider="custom", base_url="https://host.invalid/v1",
                            model=config.get("llm_model", "host-configured"), read_chars=config.get("read_chars", 100000))
        classifier_cfg = ClassifierConfig(provider="custom", base_url="https://host.invalid/v1", model="typesafe/jev-1.13")
        cfg = WikiConfig(bundle=self.root, mode="crow", revisions="merge", concurrency=1,
                         actor="cubica-crow/0.1.0", llm=llm_cfg, classifier=classifier_cfg,
                         crow=CrowConfig(), embedder=EmbedderConfig(), note_chars=config.get("note_chars"))
        usage = UsageTracker()
        llm = CallbackLLM(llm_cfg, usage, callback)
        classifier = CallbackClassifier(classifier_cfg, usage, callback, allow_fallback=config.get("allow_classifier_fallback", False))
        self.wiki = Wiki(cfg, llm=llm, classifier=classifier, steps=replace(CROW, merge=guarded_merge))
        self.wiki.store = PreservingStore(self.root, actor=cfg.actor, host_fields=request["args"].get("fields", {}))
        self.engineering = engineering

    def close(self) -> None:
        self.wiki.close()

    def document(self, path: str, *, body: str | None = None) -> dict[str, Any]:
        rel = document_path(self.root, path)
        note, encoding = self._read_document(rel)
        if note.frontmatter.get("removed"):
            raise EngineError("invalid_path")
        if isinstance(note.frontmatter.get("origin"), dict) and self._forgotten(Origin.from_dict(note.frontmatter["origin"]).key):
            raise EngineError("invalid_path")
        sources = []
        for ref in note.frontmatter.get("sources", []):
            if not isinstance(ref, dict):
                continue
            entry = copy.deepcopy(ref)
            entry["id"] = entry.get("source_id", entry.get("id"))
            resource = entry.get("resource")
            if isinstance(resource, str) and resource.startswith("/raw/"):
                raw_path = document_path(self.root, resource)
                raw, _ = self._read_document(raw_path)
                if raw.frontmatter.get("removed"):
                    entry["removed"] = True
                else:
                    entry["revision"] = digest((self.root / raw_path).read_bytes())
            if isinstance(entry.get("origin"), dict):
                entry["origin_key"] = Origin.from_dict(entry["origin"]).key
                if self._forgotten(entry["origin_key"]):
                    raise EngineError("invalid_path")
            sources.append(entry)
        return {"space_id": self.request["space_id"], "id": note.frontmatter.get("cubica_id") or note.id,
                "path": rel, "revision": digest((self.root / rel).read_bytes()),
                "body": note.body if body is None else body, "encoding": encoding,
                "metadata": copy.deepcopy(note.frontmatter), "sources": sources,
                "disputed": note.frontmatter.get("status") == "disputed" or bool(note.frontmatter.get("disputed", False))}

    def _read_document(self, rel: str) -> tuple[Note, str]:
        return read_document(self.root, rel)

    def execute(self) -> dict[str, Any]:
        op, args = self.request["operation"], self.request["args"]
        if op == "ingest" or op == "ingest_file":
            origin = Origin.from_dict(args["origin"])
            if self._forgotten(origin.key):
                raise EngineError("revision_conflict")
            record = self.wiki.origin(origin.key)
            # A delayed replay may not resurrect a tombstoned origin.
            if record and record.removed:
                raise EngineError("revision_conflict")
            common = {k: args[k] for k in ("resource", "fields") if k in args}
            common["origin"] = origin
            if op == "ingest":
                result = self.wiki.ingest(args["text"], title=args.get("title"), **common)
                self._retain_original(origin, args["text"].encode("utf-8"), "source.txt")
            else:
                filename = args["filename"]
                if filename != PurePosixPath(filename).name or "\\" in filename or filename in (".", ".."):
                    raise EngineError("invalid_path")
                try:
                    data = base64.b64decode(args["data_base64"], validate=True)
                except ValueError:
                    raise EngineError("invalid_request") from None
                if len(data) > self.max_upload_bytes:
                    raise EngineError("invalid_request")
                result = self.wiki.ingest_file(data, filename, **common)
                # Keep the actual uploaded bytes as well as upstream extracted raw.
                self._retain_original(origin, data, filename)
            data = {"action": result.action, "note": self.document(result.note),
                    "parts": [self.document(p.note) for p in result.parts]}
        elif op == "select":
            config = self.request.get("config", {})
            options = {key: int(config[key]) for key in ("candidate_limit", "passage_chars") if key in config}
            semantic = None
            if model := config.get("embedding_model"):
                from .semantic import FragmentCache, make_semantic_ranker
                cache = None
                if cache_root := config.get("embedding_cache_root"):
                    cache = FragmentCache(cache_root, config["embedding_cache_scope"],
                                          config["embedding_cache_provider"], model, self.root)
                semantic = make_semantic_ranker(model, self.wiki.tracker, self.callback,
                                                fragments=config.get("embedding_fragments", False), cache=cache)
            try:
                notes = select_notes(self.wiki, args["question"], forgotten=self._forgotten,
                                     ranker=semantic.rank if semantic else None,
                                     embedding_only=config.get("embedding_only", False), **options)
            finally:
                if semantic is not None:
                    semantic.close()
            data = {"notes": [self.document(n.rel) for n in notes]}
        elif op == "search":
            page, next_offset = search_page(self.root, self.before, args, self._forgotten)
            data = {"hits": [
                {"path": note.rel, "title": note.title[:512], "revision": self.before[note.rel],
                 **({"match_offset": offset} if offset is not None else {})}
                for note, offset in page
            ]}
            if next_offset is not None:
                data["next_offset"] = next_offset
        elif op == "read":
            rel = document_path(self.root, args["path"])
            revision = digest((self.root / rel).read_bytes())
            if args.get("expected_revision", revision) != revision:
                raise EngineError("revision_conflict")
            if args.get("offset", 0) and "expected_revision" not in args:
                raise EngineError("revision_conflict")
            note, _ = self._read_document(rel)
            start, limit = args.get("offset", 0), args.get("limit", 20000)
            end = min(len(note.body), start + limit)
            if start > len(note.body):
                raise EngineError("invalid_request")
            data = {"document": self.document(rel, body=note.body[start:end]), "offset": start,
                    "next_offset": end if end < len(note.body) else None, "total_chars": len(note.body)}
            if "question" in args:
                data["rows"] = rows_for(args["question"], note.body, budget=limit)
        elif op == "patch":
            rel = document_path(self.root, args["path"])
            if digest((self.root / rel).read_bytes()) != args["expected_revision"]:
                raise EngineError("revision_conflict")
            note = self.wiki.store.read(rel)
            if rel.startswith("raw/") or rel.startswith(".") or note.frontmatter.get("type") != "Note" or note.body.count(args["old_text"]) != 1:
                raise EngineError("invalid_request")
            note.body = note.body.replace(args["old_text"], args["new_text"], 1)
            invalidate_verification(note.frontmatter)
            old_generated = note.frontmatter.get("generated", {})
            note.frontmatter["generated"] = {**(old_generated if isinstance(old_generated, dict) else {}),
                                             "by": "cubica-local-patch", "at": now_iso(),
                                             "body_hash": body_hash(split_see_also(note.body)[0])}
            self.wiki.store._save(note)
            data = {"note": self.document(rel)}
        elif op == "forget":
            data = self._forget(args["origin_key"])
        elif op == "check":
            data = {"problems": [asdict(p) for p in self.wiki.check()], "profile_problems": check_profile(self.root)}
        elif op == "health":
            data = {"folders": [asdict(p) for p in self.wiki.taxonomy_health()]}
        elif op == "audit":
            data = {"proposals": [asdict(p) for p in self.wiki.audit_routes(apply=False)]}
        elif op == "ask" and self.engineering:
            answer = self.wiki.ask(args["question"])
            data = {"text": answer.text}
        else:
            raise EngineError("invalid_request")
        after = snapshot(self.root, self.max_bundle_bytes)
        changes = [{"path": p, "action": "added" if p not in self.before else "deleted" if p not in after else "modified",
                    **({"sha256": after[p]} if p in after else {})}
                   for p in sorted(self.before.keys() | after.keys()) if self.before.get(p) != after.get(p)]
        if op in ("select", "search", "read", "check", "health", "audit", "ask") and changes:
            raise EngineError("operation_failed")
        if op in ("ingest", "ingest_file", "patch", "forget"):
            if check_profile(self.root, [c["path"] for c in changes if c["action"] != "deleted"]):
                raise EngineError("invalid_bundle")
        return {"version": 1, "kind": "result", "id": self.request["id"], "ok": True,
                "space_id": self.request["space_id"], "revision": self.request["revision"], "operation": op, "data": data, "changes": changes}

    def _forgotten(self, key: str) -> bool:
        return any(key == k or key.startswith(k + "#") for k in self.tombstones)

    def _retain_original(self, origin: Origin, data: bytes, filename: str) -> None:
        retain_original(self.wiki, origin, data, filename)

    def _attach_original(self, origin: Origin, rel: str, revision: str, filename: str) -> None:
        attach_original(self.wiki, origin, rel, revision, filename)

    def _forget(self, key: str) -> dict[str, Any]:
        # A synthesized note cannot be reliably separated into facts by origin.
        # Remove the whole citing note with native cleanup, never regenerate it.
        self.tombstones = list(dict.fromkeys([*self.tombstones, key]))
        raw_paths: set[str] = set()
        originals: set[str] = set()
        for path in (self.root / "raw").glob("*.md"):
            doc = OKFDocument.parse(path.read_text(encoding="utf-8"))
            origin = doc.frontmatter.get("origin")
            if isinstance(origin, dict) and self._forgotten(Origin.from_dict(origin).key):
                raw_paths.add("/" + path.relative_to(self.root).as_posix())
                originals.update(attachment["path"] for attachment in original_refs(doc.frontmatter))
        notes = self.wiki.tree().all_notes()
        erased_notes = []
        for note in notes:
            refs = note.frontmatter.get("sources", [])
            if any(isinstance(r, dict) and (r.get("resource") in raw_paths or
                   isinstance(r.get("origin"), dict) and self._forgotten(Origin.from_dict(r["origin"]).key)) for r in refs):
                erased_notes.append(note)
        erased_paths = {n.rel for n in erased_notes} | {p.lstrip("/") for p in raw_paths} | originals
        for note in notes:
            if note in erased_notes:
                continue
            main, entries = split_see_also(note.body)
            # Native drop_links retains inline labels. On forgetting those
            # labels can themselves contain the erased fact; remove the whole
            # bound link before native cleanup loses its target identity.
            cleaned = _LINK.sub(lambda match: "" if link_target(note.rel, match["link"]) in erased_paths else match[0], main)
            linked = join_see_also(cleaned, entries) if cleaned != main else note.body
            body = drop_links(linked, note.rel, lambda target: target in erased_paths)
            if body != note.body:
                self._save_derived_note(note, body)
        for note in erased_notes:
            self.wiki.delete_note(note.rel)
        for rel in raw_paths:
            (self.root / rel.lstrip("/")).unlink(missing_ok=True)
        # Keep an attachment still cited by an independent remaining origin.
        used_originals: set[str] = set()
        for path in (self.root / "raw").glob("*.md"):
            metadata = OKFDocument.parse(path.read_text(encoding="utf-8")).frontmatter
            used_originals.update(attachment["path"] for attachment in original_refs(metadata))
        for rel in originals - used_originals:
            # Metadata is untrusted too: it may never choose arbitrary deletion.
            if rel.startswith("raw/files/") and ".." not in PurePosixPath(rel).parts:
                (self.root / rel).unlink(missing_ok=True)
        self.tombstone_path.parent.mkdir(exist_ok=True)
        write_atomic(self.tombstone_path, json.dumps({"origin_keys": self.tombstones}) + "\n")
        # Model-derived folder labels/descriptions have no source lineage.
        # Neutralize all current labels, including nonempty shared folders,
        # rather than guessing which words came from the erased source.
        self._neutralize_folders()
        tree = self.wiki.tree()
        folders = list(tree.walk())
        for folder in folders:
            folder.description = "Knowledge folder." if not folder.is_root else ""
        for folder in reversed(folders):
            self.wiki.store.write_index(folder)
        log = self.root / "log.md"
        if log.exists():
            write_atomic(log, "# Wiki log\n")
        after = snapshot(self.root, self.max_bundle_bytes)
        deleted_paths = sorted(self.before.keys() - after.keys())
        return {"removed": bool(raw_paths), "origin_key": key, "deleted_paths": deleted_paths}

    def _save_derived_note(self, note: Note, body: str) -> None:
        note.body = body
        invalidate_verification(note.frontmatter)
        generated = note.frontmatter.get("generated", {})
        note.frontmatter["generated"] = {**(generated if isinstance(generated, dict) else {}),
                                         "by": self.wiki.cfg.actor, "at": now_iso(),
                                         "body_hash": body_hash(split_see_also(body)[0])}
        self.wiki.store._save(note)

    def _neutralize_folders(self) -> None:
        tree = self.wiki.tree()
        mapping: dict[str, str] = {}
        sequence = 0

        def plan(folder: Any, parent: str) -> None:
            nonlocal sequence
            occupied_files = {p.name for p in folder.path.iterdir() if not p.is_dir()}
            for child in sorted(folder.subfolders, key=lambda f: f.name):
                while True:
                    sequence += 1
                    name = f"folder-{sequence:04d}"
                    if name not in occupied_files:
                        break
                target = f"{parent}/{name}" if parent else name
                mapping[child.rel] = target
                plan(child, target)

        plan(tree, "")
        prefixes = sorted(mapping, key=lambda path: len(path), reverse=True)

        def remap(path: str) -> str:
            for old in prefixes:
                if path == old or path.startswith(old + "/"):
                    return mapping[old] + path[len(old):]
            return path

        def rename_children(folder: Any, current: Path) -> None:
            pending = []
            # Two phases prevent target collisions with original sibling names.
            # Only the private host staging copy is ever changed here.
            for child in sorted(folder.subfolders, key=lambda f: f.name):
                temporary = current / (".crow-forget-" + uuid4().hex)
                (current / child.name).rename(temporary)
                pending.append((child, temporary, current / Path(mapping[child.rel]).name))
            for _, temporary, target in pending:
                temporary.rename(target)
            for child, _, target in pending:
                rename_children(child, target)

        notes = tree.all_notes()
        rename_children(tree, self.root)
        for note in notes:
            target = remap(note.rel)
            moved = Note(self.root / target, target, copy.deepcopy(note.frontmatter), note.body)
            # Use the pinned store's link/hash handling, including See-also,
            # anchors and relative links to notes/raw/other retained artifacts.
            self.wiki.store._relink(moved, note.rel, target, remap)
            if moved.body != note.body:
                self._save_derived_note(moved, moved.body)
            self.wiki.store._rehome_archive(note.rel, target)
