"""Native engineering Wiki: no product Engine, request envelope or publication host.

Only demonstrated provider/preservation seams surround upstream algorithms.
The caller owns the permitted worktree and ordinary Git review/publication.
"""
from __future__ import annotations

import copy
import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from functools import cache, partial
from pathlib import Path
from typing import Any

from llmw2.agents.steps import CROW
from llmw2.bundle.origin import Origin
from llmw2.bundle.store import body_hash, now_iso
from llmw2.bundle.tree import split_see_also
from llmw2.config import ClassifierConfig, CrowConfig, EmbedderConfig, LLMConfig, WikiConfig
from llmw2.models.usage import UsageTracker
from llmw2.wiki import Wiki

from .language import russian_answer
from .models import CallbackClassifier, CallbackLLM
from .native_files import (
    PreservingStore, digest, document_path, guarded_merge,
    invalidate_verification, read_document, retain_original, safe_root, snapshot,
)
from .protocol import EngineError, validate
from .providers import ExplicitProviders
from .retrieval import SearchArgs, search_page, select_notes

def fragment_cache_location(root: Path) -> tuple[Path, str, Path]:
    canonical = safe_root(str(root.absolute())).resolve(strict=True)
    home = Path(os.environ.get("XDG_CACHE_HOME", ""))
    if not home.is_absolute():
        home = Path.home() / ".cache"
    scope = digest(f"engineering\0{canonical}".encode()).removeprefix("sha256:")
    return home / "cubica" / "knowledge-fragments", scope, canonical


@contextmanager
def erase_fragment_cache(root: Path) -> Iterator[None]:
    from .semantic import FragmentCacheScope

    cache_root, scope, canonical = fragment_cache_location(root)
    # CROW takes its own lock on the bundle inode when deleting a note.
    # Use the independent cache lock even before the first fragment fill.
    with FragmentCacheScope(cache_root, scope, canonical, create_root=True).erasing():
        yield


def forgotten_lookup(root: Path) -> Callable[[str], bool]:
    """Read an existing forget fence once, when an operation encounters an origin."""
    path = root / ".llmw2/cubica-tombstones.json"

    @cache
    def keys() -> frozenset[str]:
        if not path.exists():
            return frozenset()
        try:
            return frozenset(validate(json.loads(path.read_text(encoding="utf-8")), "tombstones")["origin_keys"])
        except Exception:
            raise EngineError("invalid_bundle") from None

    def contains(key: str) -> bool:
        blocked = keys()
        while key not in blocked:
            key, separator, _ = key.rpartition("#")
            if not separator:
                return False
        return True

    return contains


def forgotten(root: Path, key: str) -> bool:
    return forgotten_lookup(root)(key)


class EngineeringWiki(Wiki):
    """Native Wiki methods plus exact-original preservation and old-forget fences."""

    providers: ExplicitProviders

    def _admit_origin(self, origin: Origin | None) -> None:
        if origin is None:
            raise EngineError("invalid_request")
        record = self.origin(origin.key)
        if forgotten(self.cfg.bundle, origin.key) or record and record.removed:
            raise EngineError("revision_conflict")

    def ingest(self, text: str, **kwargs: Any) -> Any:
        origin = kwargs.get("origin")
        self._admit_origin(origin)
        self.store.host_fields = copy.deepcopy(kwargs.get("fields", {}))
        result = super().ingest(text, **kwargs)
        retain_original(self, origin, text.encode("utf-8"), "source.txt")
        return result

    def ingest_file(self, data: bytes, filename: str, **kwargs: Any) -> Any:
        origin = kwargs.get("origin")
        self._admit_origin(origin)
        if filename != Path(filename).name or "\\" in filename or filename in (".", ".."):
            raise EngineError("invalid_path")
        if len(data) > self.cfg.upload_mb * 1024 * 1024:
            raise EngineError("invalid_request")
        self.store.host_fields = copy.deepcopy(kwargs.get("fields", {}))
        result = super().ingest_file(data, filename, **kwargs)
        retain_original(self, origin, data, filename)
        return result


def open_wiki(root: Path, providers: ExplicitProviders) -> EngineeringWiki:
    """Open the pinned native API using only an explicit provider configuration.

    `wiki` options are upstream WikiConfig/CrowConfig settings; provider identity,
    bundle, actor and merge-history mode remain this profile's explicit boundary.
    """
    root = safe_root(str(root.absolute()))
    snapshot(root, max_bytes=None)
    config = providers.config or {}
    options = dict(config.get("wiki", {}))
    protected = {"bundle", "mode", "actor", "llm", "classifier", "embedder", "revisions"}
    if options.keys() & protected or options.keys() - WikiConfig.model_fields.keys():
        raise EngineError("invalid_request")
    llm_cfg = LLMConfig(provider="custom", base_url="https://explicit-provider.invalid/v1",
                        model=getattr(providers, "llm_model", "explicit-provider"),
                        read_chars=config.get("llm", {}).get("read_chars", 100000),
                        reasoning=config.get("llm", {}).get("reasoning", False),
                        extra_body=config.get("llm", {}).get("extra_body", {}))
    classifier_cfg = ClassifierConfig(provider="custom", base_url="https://explicit-provider.invalid/v1",
                                      model=config.get("classifier", {}).get("model", "typesafe/jev-1.13"))
    options.setdefault("crow", CrowConfig())
    options.setdefault("concurrency", 1)
    cfg = WikiConfig(bundle=root, mode="crow", actor="cubica-crow/0.1.0", revisions="merge",
                     llm=llm_cfg, classifier=classifier_cfg, embedder=EmbedderConfig(), **options)
    usage = UsageTracker()
    llm = CallbackLLM(llm_cfg, usage, providers)
    classifier = CallbackClassifier(classifier_cfg, usage, providers,
                                    allow_fallback=config.get("allow_classifier_fallback", False))
    try:
        wiki = EngineeringWiki(cfg, llm=llm, classifier=classifier,
                               steps=replace(CROW, merge=guarded_merge, answer=russian_answer))
        wiki.providers = providers
        wiki.store = PreservingStore(root, actor=cfg.actor, host_fields={})
        return wiki
    except Exception:
        llm.close()
        classifier.close()
        raise


def document(wiki: Wiki, path: str, *, body: str | None = None,
             is_forgotten: Callable[[str], bool] | None = None) -> dict[str, Any]:
    root = wiki.cfg.bundle
    is_forgotten = is_forgotten or forgotten_lookup(root)
    rel = document_path(root, path)
    note, encoding = read_document(root, rel)
    if note.frontmatter.get("removed"):
        raise EngineError("invalid_path")
    refs = []
    origin = note.frontmatter.get("origin")
    if isinstance(origin, dict) and is_forgotten(Origin.from_dict(origin).key):
        raise EngineError("invalid_path")
    for source in note.frontmatter.get("sources", []):
        if not isinstance(source, dict):
            continue
        ref = copy.deepcopy(source)
        ref["id"] = ref.get("source_id", ref.get("id"))
        origin = ref.get("origin")
        if isinstance(origin, dict):
            ref["origin_key"] = Origin.from_dict(origin).key
            if is_forgotten(ref["origin_key"]):
                raise EngineError("invalid_path")
        resource = ref.get("resource")
        if isinstance(resource, str) and resource.startswith("/raw/"):
            raw_path = document_path(root, resource)
            raw, _ = read_document(root, raw_path)
            if raw.frontmatter.get("removed"):
                ref["removed"] = True
            else:
                ref["revision"] = digest((root / raw_path).read_bytes())
        refs.append(ref)
    return {"space_id": "engineering", "id": note.frontmatter.get("cubica_id") or note.id,
            "path": rel, "revision": digest((root / rel).read_bytes()), "encoding": encoding,
            "body": note.body if body is None else body, "metadata": copy.deepcopy(note.frontmatter),
            "sources": refs, "disputed": note.frontmatter.get("status") == "disputed" or bool(note.frontmatter.get("disputed", False))}


def search(wiki: Wiki, question: str) -> list[dict[str, Any]]:
    """Read-only native BM25 hits, with locators accepted by revision-bound read."""
    revisions = snapshot(wiki.cfg.bundle, max_bytes=None)
    return search_data(wiki, {"question": question}, revisions)["notes"]


def search_data(wiki: Wiki, args: SearchArgs, revisions: dict[str, str]) -> dict[str, Any]:
    validate(args, "search_args")
    root = wiki.cfg.bundle
    page, next_offset = search_page(root, revisions, args, forgotten_lookup(root), engineering=True)
    ranked = "question" in args and args.get("mode") != "literal"
    notes = [{"path": note.rel, "id": note.frontmatter.get("cubica_id") or note.id, "revision": revisions[note.rel],
              "title": note.title, "description": note.summary, **({"rank": rank} if ranked else {}),
              **({"match_offset": offset} if offset is not None else {})}
             for rank, (note, offset) in enumerate(page, int(args.get("offset", 0)) + 1)]
    return {"notes": notes, **({"next_offset": next_offset} if next_offset is not None else {})}


def select(wiki: Wiki, question: str) -> list[dict[str, Any]]:
    providers = getattr(wiki, "providers", None)
    config = (providers.config or {}) if providers is not None else {}
    options = config.get("select", {})
    if not isinstance(options, dict) or options.keys() - {"candidate_limit", "passage_chars"}:
        raise EngineError("invalid_request")
    if options:
        validate(options, "request/properties/config")
        options = {key: int(value) for key, value in options.items()}
    embedder = config.get("embedder")
    model = None
    fragments = False
    embedding_only = False
    if embedder is not None:
        if (not isinstance(embedder, dict) or "cache_root" in embedder or
                not isinstance(model := embedder.get("model"), str) or not model.strip() or
                not isinstance(fragments := embedder.get("fragments", True), bool) or
                not isinstance(embedding_only := embedder.get("local_only", False), bool)):
            raise EngineError("invalid_request")
    is_forgotten = forgotten_lookup(wiki.cfg.bundle)
    semantic = None
    cache = None
    if model is not None:
        from .semantic import FragmentCache, make_semantic_ranker
        if fragments:
            provider = embedder.get("base_url")
            if not isinstance(provider, str) or not provider.strip():
                raise EngineError("invalid_request")
            cache_root, scope, canonical = fragment_cache_location(wiki.cfg.bundle)
            cache = FragmentCache(cache_root, scope, provider.rstrip("/"), model, canonical, create_root=True)
        semantic = make_semantic_ranker(model, wiki.tracker, providers, fragments=fragments, cache=cache)
    try:
        with cache.access() if cache is not None else nullcontext() as vectors:
            ranker = partial(semantic.rank, cache_vectors=vectors) if semantic is not None else None
            notes = select_notes(wiki, question, forgotten=is_forgotten, engineering=True,
                                 ranker=ranker, embedding_only=embedding_only, **options)
            return [document(wiki, n.rel, is_forgotten=is_forgotten) for n in notes]
    finally:
        if semantic is not None:
            semantic.close()


def read(wiki: Wiki, path: str, *, expected_revision: str | None = None,
         offset: int = 0, limit: int = 20000, question: str | None = None) -> dict[str, Any]:
    from llmw2.bundle.sheets import rows_for
    rel = document_path(wiki.cfg.bundle, path)
    revision = digest((wiki.cfg.bundle / rel).read_bytes())
    if expected_revision is not None and expected_revision != revision or offset and expected_revision is None:
        raise EngineError("revision_conflict")
    note, _ = read_document(wiki.cfg.bundle, rel)
    if offset < 0 or offset > len(note.body) or not 1 <= limit <= 100000:
        raise EngineError("invalid_request")
    end = min(len(note.body), offset + limit)
    result = {"document": document(wiki, rel, body=note.body[offset:end]), "offset": offset,
              "next_offset": end if end < len(note.body) else None, "total_chars": len(note.body)}
    if question is not None:
        result["rows"] = rows_for(question, note.body, budget=limit)
    return result


def patch(wiki: Wiki, path: str, old_text: str, new_text: str, *, expected_revision: str) -> dict[str, Any]:
    rel = document_path(wiki.cfg.bundle, path)
    if digest((wiki.cfg.bundle / rel).read_bytes()) != expected_revision:
        raise EngineError("revision_conflict")
    note = wiki.store.read(rel)
    if (rel.startswith(("raw/", ".")) or note.frontmatter.get("type") != "Note" or
            not old_text or note.body.count(old_text) != 1):
        raise EngineError("invalid_request")
    # Check provenance/old forget before changing any bytes.
    document(wiki, rel)
    note.body = note.body.replace(old_text, new_text, 1)
    invalidate_verification(note.frontmatter)
    generated = note.frontmatter.get("generated", {})
    note.frontmatter["generated"] = {**(generated if isinstance(generated, dict) else {}),
                                     "by": "cubica-local-patch", "at": now_iso(),
                                     "body_hash": body_hash(split_see_also(note.body)[0])}
    wiki.store._save(note)
    return document(wiki, rel)
