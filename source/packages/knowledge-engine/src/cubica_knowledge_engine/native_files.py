"""Proven filesystem/preservation seams shared by native engineering and product staging.

No product request, job, ACL, publication or tombstone state belongs here.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import os
import stat
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from llmw2.agents.steps import CROW, StepContext
from llmw2.bundle.document import OKFDocument
from llmw2.bundle.origin import Origin
from llmw2.bundle.store import WikiStore, write_atomic
from llmw2.bundle.tree import Note
from llmw2.wiki import Wiki

from .protocol import EngineError

MAX_BUNDLE_BYTES = 256 * 1024 * 1024


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def safe_root(value: str) -> Path:
    root = Path(value)
    if not root.is_absolute() or root == Path(root.anchor):
        raise EngineError("invalid_bundle")
    # Reject symlinks in the supplied root and every ancestor. Host must supply
    # an isolated staging directory and must not mutate it while this child runs.
    if any(p.is_symlink() for p in (root, *root.parents)) or not root.is_dir():
        raise EngineError("invalid_bundle")
    return root


def snapshot(root: Path, max_bytes: int | None = MAX_BUNDLE_BYTES) -> dict[str, str]:
    # Product staging keeps its default budget; native engineering explicitly
    # uses None while retaining the same path checks and file-change hashes.
    found: dict[str, str] = {}
    total = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in [*dirs, *files]:
            path = Path(directory) / name
            if name == ".git":
                raise EngineError("invalid_bundle")
            mode = path.lstat().st_mode
            if path.is_symlink() or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise EngineError("invalid_bundle")
            if stat.S_ISREG(mode):
                # Hard links could overwrite files outside the staging copy.
                if path.stat().st_nlink != 1:
                    raise EngineError("invalid_bundle")
                total += path.stat().st_size
                if max_bytes is not None and total > max_bytes:
                    raise EngineError("invalid_bundle")
                found[path.relative_to(root).as_posix()] = digest(path.read_bytes())
    return found


def document_path(root: Path, value: str) -> str:
    # A leading slash is the native bundle-local locator, never a host path.
    rel = value.removeprefix("/")
    parts = PurePosixPath(rel).parts
    if (not parts or rel.startswith("/") or "\\" in rel or "\x00" in rel or any(p in (".", "..", ".git") for p in parts)
            or rel != PurePosixPath(rel).as_posix()):
        raise EngineError("invalid_path")
    path = root / rel
    if any(p.is_symlink() for p in [path, *path.parents]) or not path.is_file():
        raise EngineError("invalid_path")
    return rel


def deep_overlay(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(old)
    for key, value in new.items():
        out[key] = deep_overlay(out[key], value) if isinstance(out.get(key), dict) and isinstance(value, dict) else copy.deepcopy(value)
    return out


def original_refs(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    """Read both the immutable revision list and the original singular extension."""
    refs = metadata.get("original_files", [])
    refs = list(refs) if isinstance(refs, list) else []
    if isinstance(metadata.get("original_file"), dict):
        refs.append(metadata["original_file"])
    unique = []
    for ref in refs:
        if isinstance(ref, dict) and isinstance(ref.get("path"), str) and ref not in unique:
            unique.append(ref)
    return unique


class PreservingStore(WikiStore):
    """Narrow fixes for upstream metadata replacement and source identity.

    Host fields alone may assign application metadata. Model-generated `fields`
    are intentionally ignored. Unknown existing nested fields survive merges.
    """

    def __init__(self, *args: Any, host_fields: dict[str, Any], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.host_fields = host_fields

    def save_raw(self, text: str, **kwargs: Any) -> str:
        rel = super().save_raw(text, **kwargs)
        path = self.root / rel.lstrip("/")
        doc = OKFDocument.parse(path.read_text(encoding="utf-8"))
        origin = kwargs.get("origin")
        if origin:
            doc.frontmatter["id"] = str(uuid5(NAMESPACE_URL, origin.key))
        write_atomic(path, doc.serialize())
        return rel

    def _source_identity(self, source: dict[str, Any]) -> dict[str, Any]:
        source = copy.deepcopy(source)
        if origin := source.get("origin"):
            source["source_id"] = str(uuid5(NAMESPACE_URL, Origin.from_dict(origin).key))
        return source

    def write_note(self, *args: Any, **kwargs: Any) -> Note:
        kwargs["source"] = self._source_identity(kwargs["source"])
        kwargs["fields"] = copy.deepcopy(self.host_fields)
        return super().write_note(*args, **kwargs)

    def update_note(self, note: Note, **kwargs: Any) -> Note:
        generated = copy.deepcopy(note.frontmatter.get("generated", {}))
        old_body = note.main_body()
        old_fields = note.frontmatter.get("fields", {})
        kwargs["source"] = self._source_identity(kwargs["source"])
        kwargs["fields"] = deep_overlay(old_fields if isinstance(old_fields, dict) else {}, self.host_fields)
        result = super().update_note(note, **kwargs)
        if isinstance(generated, dict):
            result.frontmatter["generated"] = deep_overlay(generated, result.frontmatter["generated"])
        if old_body != result.main_body():
            invalidate_verification(result.frontmatter)
        self._save(result)
        return result


def invalidate_verification(frontmatter: dict[str, Any]) -> None:
    frontmatter.pop("verified", None)
    generated = frontmatter.get("generated")
    if isinstance(generated, dict):
        generated.pop("verified", None)


def guarded_merge(ctx: StepContext, note: Note, source: Any) -> Any:
    # Native merge includes the full existing main_body, but can send it with
    # zero room left for the incoming material. Reject before any replacement.
    from llmw2.config import PROMPT_ROOM
    if len(note.main_body()) + PROMPT_ROOM >= ctx.cfg.effective_read_chars:
        raise EngineError("unsafe_replacement")
    draft = CROW.merge(ctx, note, source)
    if not draft.body.strip():
        raise EngineError("unsafe_replacement")
    return draft


def read_document(root: Path, rel: str) -> tuple[Note, str]:
    path = root / rel
    raw = path.read_bytes()
    if path.suffix == ".bin":
        encoding, body = "base64", base64.b64encode(raw).decode("ascii")
    else:
        try:
            body = raw.decode("utf-8")
            encoding = "utf8"
        except UnicodeDecodeError:
            encoding, body = "base64", base64.b64encode(raw).decode("ascii")
    doc = OKFDocument.parse(body) if path.suffix == ".md" and encoding == "utf8" else OKFDocument({}, body)
    if rel.startswith("raw/files/"):
        refs = []
        for source in (root / "raw").glob("*.md"):
            source_doc = OKFDocument.parse(source.read_text(encoding="utf-8"))
            for original in original_refs(source_doc.frontmatter):
                if original["path"] == rel:
                    ref = {"id": source_doc.frontmatter.get("id"), "source_id": source_doc.frontmatter.get("id"),
                           "resource": "/" + source.relative_to(root).as_posix(),
                           **({"origin": original.get("origin", source_doc.frontmatter["origin"])} if "origin" in source_doc.frontmatter else {})}
                    if ref not in refs:
                        refs.append(ref)
        doc.frontmatter = {"type": "Attachment", "id": digest(raw), "sources": refs}
    return Note(path, rel, doc.frontmatter, doc.body), encoding

def retain_original(wiki: Wiki, origin: Origin, data: bytes, filename: str) -> None:
    file_hash = hashlib.sha256(data).hexdigest()
    rel = f"raw/files/{file_hash}/original.bin"
    target = wiki.cfg.bundle / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    attach_original(wiki, origin, rel, digest(data), filename)

def attach_original(wiki: Wiki, origin: Origin, rel: str, revision: str, filename: str) -> None:
    # Native equal-text detection can reuse an older raw version without a
    # model call. Attach the new bytes to exactly that cited raw, preserving
    # each original version explicitly instead of rewriting its origin.
    keys = {origin.key, *wiki.store.origin_keys(origin.key + "#")}
    paths = {record.raw for key in keys if (record := wiki.origin(key)) is not None}
    for raw_path in paths:
        path = wiki.cfg.bundle / raw_path.lstrip("/")
        doc = OKFDocument.parse(path.read_text(encoding="utf-8"))
        raw_origin = doc.frontmatter.get("origin")
        if isinstance(raw_origin, dict):
            found = Origin.from_dict(raw_origin)
            original = {"path": rel, "revision": revision, "filename": filename,
                        "origin": replace(origin, id=found.id).to_dict()}
            refs = original_refs(doc.frontmatter)
            if original not in refs:
                refs.append(original)
            doc.frontmatter["original_files"] = refs
            doc.frontmatter["original_file"] = original
            write_atomic(path, doc.serialize())
