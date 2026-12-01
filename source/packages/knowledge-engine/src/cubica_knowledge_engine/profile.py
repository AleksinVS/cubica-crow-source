"""Separate Cubica profile diagnostics from permissive OKF reading/native lint."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from jsonschema import Draft7Validator
from llmw2.bundle.document import OKFDocument
from llmw2.bundle.origin import Origin
from llmw2.bundle.store import body_hash
from llmw2.bundle.tree import split_see_also

from .protocol import schema_path


def check_profile(root: Path, paths: list[str] | None = None) -> list[dict[str, str]]:
    schema = json.loads(schema_path().read_text(encoding="utf-8"))
    problems: list[dict[str, str]] = []
    files = [root / p for p in paths] if paths is not None else sorted(root.rglob("*.md"))
    for path in files:
        if not path.is_file() or path.suffix != ".md" or path.name in ("index.md", "log.md"):
            continue
        rel = path.relative_to(root).as_posix()
        try:
            doc = OKFDocument.parse(path.read_text(encoding="utf-8"))
        except Exception:
            problems.append({"path": rel, "code": "invalid_markdown"})
            continue
        generated = doc.frontmatter.get("generated", {})
        by = generated.get("by", "") if isinstance(generated, dict) else ""
        kind = "okf_metadata"
        # Only our generated canon promises these stronger fields. External OKF
        # may omit optional metadata and use unknown types/extensions.
        if isinstance(by, str) and by.startswith("cubica-crow/"):
            kind = "cubica_raw_metadata" if rel.startswith("raw/") else "cubica_note_metadata"
        validator = Draft7Validator({"$ref": f"#/$defs/{kind}", "$defs": schema["$defs"]})
        if not validator.is_valid(doc.frontmatter):
            problems.append({"path": rel, "code": "metadata_shape"})
            continue
        if isinstance(generated, dict) and generated.get("body_hash") is not None:
            if generated["body_hash"] != body_hash(split_see_also(doc.body)[0]):
                problems.append({"path": rel, "code": "body_hash_mismatch"})
        # Raw.hash identifies the input text before native OKF serialization,
        # whose newline normalization is not invertible. Its shape is validated
        # above; comparing it to parsed body would falsely reject valid sources.
        # Exact primary bytes remain in the immutable original-file attachment.
        if kind == "cubica_note_metadata":
            for source in doc.frontmatter["sources"]:
                resource = source["resource"]
                parts = Path(resource.lstrip("/")).parts
                if not resource.startswith("/raw/") or ".." in parts or not (root / resource.lstrip("/")).is_file():
                    problems.append({"path": rel, "code": "missing_raw"})
                    continue
                origin = source.get("origin")
                if isinstance(origin, dict) and source.get("source_id") is not None and source["source_id"] != str(uuid5(NAMESPACE_URL, Origin.from_dict(origin).key)):
                    problems.append({"path": rel, "code": "source_id_mismatch"})
    return problems
