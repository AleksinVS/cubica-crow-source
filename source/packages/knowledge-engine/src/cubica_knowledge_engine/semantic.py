"""Opt-in native hybrid retrieval over one admitted snapshot."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from llmw2.agents.lexical import Bm25
from llmw2.bundle.tree import Note
from llmw2.models.usage import UsageTracker
from llmw2.search import EMBED_BODY_CHARS, NoteSearch, VectorCache, _embedded, _hash, _text_of

from .models import Callback, CallbackEmbedder
from .protocol import EngineError
from .retrieval import SearchAnalyzer

# This profile is for bounded trials. Direct reading and lexical search still
# cover the whole admitted snapshot when the vector trial exceeds its budget.
_MAX_EMBED_ITEMS = 1024
_MAX_EMBED_BYTES = 4 * 1024 * 1024
_PASSAGE_OVERLAP = 250


class FragmentCacheScope:
    """Private derived state shared by all embedding profiles of one corpus."""

    def __init__(self, root: str | Path, scope: str, bundle: Path, *, create_root: bool = False) -> None:
        path = Path(root)
        if (re.fullmatch(r"[0-9a-f]{64}", scope) is None or
                not path.is_absolute() or ".." in path.parts or
                path.is_relative_to(bundle) or bundle.is_relative_to(path) or
                any(parent.is_symlink() for parent in (path, *path.parents))):
            raise EngineError("invalid_request")
        if create_root:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        _private_directory(path)
        self.lock = path / f"{scope}.lock"
        self.directory = path / scope

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        import fcntl

        lock = _private_file(self.lock)
        try:
            # Keep competing CROW processes from embedding the same missing
            # fragments before either can update the native cache.
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
        finally:
            os.close(lock)

    @contextmanager
    def erasing(self) -> Iterator[None]:
        with self._exclusive():
            if self.directory.exists() or self.directory.is_symlink():
                _private_directory(self.directory)
                shutil.rmtree(self.directory)
            yield


class FragmentCache(FragmentCacheScope):
    """One provider and fragment profile inside a corpus's private cache."""

    def __init__(self, root: str | Path, scope: str, provider: str, model: str, bundle: Path, *, create_root: bool = False) -> None:
        if not provider.strip():
            raise EngineError("invalid_request")
        super().__init__(root, scope, bundle, create_root=create_root)
        profile_key = _hash(json.dumps(["crow-1.0.5-fragment-v1", provider, model, EMBED_BODY_CHARS, _PASSAGE_OVERLAP]))
        self.database = self.directory / f"{profile_key}.sqlite"

    @contextmanager
    def access(self) -> Iterator[VectorCache]:
        with self._exclusive():
            self.directory.mkdir(mode=0o700, exist_ok=True)
            _private_directory(self.directory)
            os.close(_private_file(self.database))
            yield PrivateVectorCache(self.database)


class PrivateVectorCache(VectorCache):
    def _connect(self) -> sqlite3.Connection:
        # A detached child must never recreate a scope that the host erased.
        # Only FragmentCache.access opens a fresh file under the corpus lock.
        db = sqlite3.connect(f"{self.path.as_uri()}?mode=rw", uri=True, timeout=30)
        try:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, value BLOB NOT NULL) WITHOUT ROWID")
            return db
        except Exception:
            db.close()
            raise


def _private_directory(path: Path) -> None:
    try:
        info = path.lstat()
    except OSError:
        raise EngineError("invalid_request") from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise EngineError("invalid_request")


def _private_file(path: Path) -> int:
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError:
        raise EngineError("invalid_request") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise EngineError("invalid_request")
        return fd
    except Exception:
        os.close(fd)
        raise


class RequestVectors(VectorCache):
    """CROW retains computed vectors in the ranker during this request."""

    def __init__(self) -> None:
        pass

    def get(self, keys: Any) -> dict:
        return {}

    def put(self, vectors: Any, keep: set[str]) -> None:
        # Keep the upstream transfer into in-memory state, with no disk cache.
        pass


class AnalyzedBm25(Bm25):
    def __init__(self, texts: dict[str, str]) -> None:
        self.analyzer = SearchAnalyzer()
        super().__init__({path: Counter(self.analyzer.words(text)) for path, text in texts.items()})

    def scores(self, query: str) -> dict[str, float]:
        return super().scores(" ".join(self.analyzer.words(query)))


class SemanticRanker(NoteSearch):
    def __init__(self, embedder: CallbackEmbedder, *, fragments: bool, cache: FragmentCache | None = None) -> None:
        super().__init__(RequestVectors(), embedder, embedder.model)
        self.model_client = embedder
        self.fragments = fragments
        self.cache = cache

    def _bm25(self, texts: dict[str, str], hashes: dict[str, str]) -> Bm25:
        return AnalyzedBm25(texts)

    def rank(self, notes: list[Note], question: str, limit: int, *, cache_vectors: VectorCache | None = None) -> list[Note]:
        # The lexical side also processes the full bodies in the vector trial.
        if 1 + len(notes) > _MAX_EMBED_ITEMS or sum(len(note.body.encode("utf-8")) for note in notes) > _MAX_EMBED_BYTES:
            raise EngineError("invalid_request")
        if self.cache is not None and cache_vectors is None:
            with self.cache.access() as vectors:
                return self._rank(notes, question, limit, vectors)
        return self._rank(notes, question, limit, cache_vectors)

    def _rank(self, notes: list[Note], question: str, limit: int, vectors: VectorCache | None) -> list[Note]:
        if not notes:
            if vectors is not None:
                vectors.put({}, set())
            return []
        if vectors is not None:
            self.vectors = vectors
        return self.search(notes, notes, question, limit)

    def close(self) -> None:
        self.model_client.close()

    def _by_meaning(
        self, query: str, by_rel: dict[str, Note], hashes: dict[str, str], everything: list[Note],
    ) -> list[str]:
        if not self.fragments:
            _check_budget(query, list(by_rel.values()))
            return super()._by_meaning(query, by_rel, hashes, everything)

        passages: dict[str, Note] = {}
        parents: dict[str, str] = {}
        stride = EMBED_BODY_CHARS - _PASSAGE_OVERLAP
        for note in by_rel.values():
            body = note.main_body()
            offset = 0
            while True:
                locator = str(len(passages))
                passages[locator] = replace(note, rel=locator, body=body[offset : offset + EMBED_BODY_CHARS])
                parents[locator] = note.rel
                if 1 + len(passages) > _MAX_EMBED_ITEMS:
                    raise EngineError("invalid_request")
                if offset + EMBED_BODY_CHARS >= len(body):
                    break
                offset += stride

        chunks = list(passages.values())
        _check_budget(query, chunks)
        fingerprints = {p.rel: _hash(_text_of(p)) for p in chunks}
        sorted_passages = super()._by_meaning(query, passages, fingerprints, chunks)
        if self.cache is not None:
            assert self.vectors is not None
            # Native CROW prunes on inserts. A pure removal can leave every
            # surviving fragment warm and must still evict stale entries.
            self.vectors.put({}, {self._key(fingerprint) for fingerprint in fingerprints.values()})
        # Each article enters the native hybrid ranking once, at the rank of
        # its most relevant passage. The agent still reads canonical Markdown.
        return list(dict.fromkeys(parents[path] for path in sorted_passages))


def _check_budget(query: str, notes: list[Note]) -> None:
    if 1 + len(notes) > _MAX_EMBED_ITEMS or (
        len(query.encode("utf-8"))
        + sum(len(_embedded(note).encode("utf-8")) for note in notes)
        > _MAX_EMBED_BYTES
    ):
        raise EngineError("invalid_request")


def make_semantic_ranker(
    model: str, usage: UsageTracker, callback: Callback, *, fragments: bool, cache: FragmentCache | None = None,
) -> SemanticRanker:
    if cache is not None and not fragments:
        raise EngineError("invalid_request")
    return SemanticRanker(CallbackEmbedder(model, usage, callback), fragments=fragments, cache=cache)
