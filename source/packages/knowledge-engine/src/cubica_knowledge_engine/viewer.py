"""Loopback-only, read-only host for the pinned CROW engineering wiki UI."""
from __future__ import annotations

import argparse
import os
import re
import stat
from importlib.resources import files
from pathlib import Path

import httpx
import uvicorn
from llmw2.bundle.store import ARCHIVE_DIR, WikiStore
from llmw2.bundle.tree import Folder, Note
from llmw2.config import EmbedderConfig, LLMConfig, WikiConfig
from llmw2.errors import InputError
from llmw2.models.llm import LLM
from llmw2.models.usage import UsageTracker
from llmw2.search import Hit
from llmw2.server import create_app
from llmw2.wiki import Wiki
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .engineering import forgotten
from .models import no_network
from .native_files import document_path, safe_root
from .protocol import EngineError
from .retrieval import current, matching_fields, native_hits

CORPUS_ROUTES = frozenset({"/tree", "/graph", "/search", "/note"})
READ_ROUTES = CORPUS_ROUTES | {"/health", "/usage"}
# The modules are imported by the pinned native UI even when their controls are hidden.
WEB_ASSETS = frozenset({
    "/web/app.js", "/web/util.js", "/web/graph.js", "/web/areas.js",
    "/web/memory.js", "/web/queue.js", "/web/settings.js", "/web/style.css",
    "/web/img/crow.png", "/web/img/night.jpg",
    "/web/vendor/marked.min.js", "/web/vendor/purify.min.js", "/web/vendor/d3.min.js",
    "/web/vendor/fonts/ibm-plex-sans-latin-400-normal.woff2",
    "/web/vendor/fonts/ibm-plex-sans-latin-400-italic.woff2",
    "/web/vendor/fonts/ibm-plex-sans-latin-600-normal.woff2",
    "/web/vendor/fonts/jetbrains-mono-latin-400-normal.woff2",
    "/web/vendor/fonts/jetbrains-mono-latin-500-normal.woff2",
    "/web/vendor/fonts/jetbrains-mono-latin-700-normal.woff2",
    "/web/vendor/fonts/pixelify-sans-latin-500-normal.woff2",
    "/web/vendor/fonts/pixelify-sans-latin-700-normal.woff2",
})
VIEWER_ASSETS = {"/viewer.js": "text/javascript", "/viewer.css": "text/css"}
VIEWER_ROUTES = READ_ROUTES | WEB_ASSETS | VIEWER_ASSETS.keys() | {"/"}
LOCAL_HOST = re.compile(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?")
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def validate_tree(root: Path) -> None:
    # Native traversal follows links when reading directory entries and indexes.
    # Audit metadata without following links or loading file bodies a second time.
    safe_root(str(root))
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if entry.name == ".git":
                    raise EngineError("invalid_bundle")
                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))
                elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise EngineError("invalid_bundle")


def validate_note(root: Path, request: Request) -> None:
    paths = request.query_params.getlist("path")
    if len(paths) != 1 or paths[0] != paths[0].strip():
        raise EngineError("invalid_path")
    rel = document_path(root, paths[0])
    path = Path(rel)
    components = path.parts
    visible = components[1:] if components[0] == ARCHIVE_DIR else components
    if path.suffix != ".md" or any(part.startswith(".") for part in visible):
        raise EngineError("invalid_path")


class ViewerStore(WikiStore):
    """Preserve the engineering read fence on native lists and direct links."""

    def _visible(self, note: Note) -> bool:
        try:
            return current(note, lambda key: forgotten(self.root, key))
        except EngineError:
            return False

    def read(self, rel: str) -> Note:
        note = super().read(rel)
        if not self._visible(note):
            raise FileNotFoundError(rel)
        return note

    def load(self) -> Folder:
        root = super().load()
        for folder in root.walk():
            folder.notes = [note for note in folder.notes if self._visible(note)]
        return root


class ViewerWiki(Wiki):
    def search(self, query: str, k: int = 8, where: dict | None = None) -> list[Hit]:
        if not query.strip():
            raise InputError("empty question")
        notes = self.tree().all_notes()
        return native_hits((note for note in notes if matching_fields(note, where or {})), query, k)


def local_request(request: Request) -> bool:
    host = request.headers.getlist("host")
    if len(host) != 1 or LOCAL_HOST.fullmatch(host[0]) is None:
        return False
    origins = request.headers.getlist("origin")
    return (
        (not origins or origins == [f"http://{host[0]}"])
        and all(site in {"same-origin", "none"} for site in request.headers.getlist("sec-fetch-site"))
    )


def create_viewer_app(bundle: Path) -> ASGIApp:
    if ".." in bundle.parts:
        raise EngineError("invalid_bundle")
    root = safe_root(str(bundle.absolute()))
    validate_tree(root)

    # Only BM25 is used. Classic mode skips classifier creation, settings are
    # absent, and the LLM transport has no ability to contact a provider.
    config = WikiConfig(
        bundle=root, mode="classic", embedder=EmbedderConfig(),
        llm=LLMConfig(provider="custom", base_url="http://viewer.invalid", model="disabled"),
    )
    transport = httpx.Client(transport=httpx.MockTransport(no_network), trust_env=False)
    wiki = ViewerWiki(config, llm=LLM(config.llm, UsageTracker(), client=transport))
    wiki.store = ViewerStore(root, actor=config.actor)
    native = create_app(wiki, local_only=True)

    # Only augment the upstream shell. Catalogue, note and graph rendering
    # still run from the packaged CROW HTML, CSS and JavaScript.
    index = (files("llmw2") / "web" / "index.html").read_text(encoding="utf-8")
    index = index.replace(
        "</head>",
        '<link rel="stylesheet" href="/viewer.css">\n'
        '<script defer src="/viewer.js"></script>\n</head>',
        1,
    )
    assets = files(__package__)

    async def viewer(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            try:
                await native(scope, receive, send)
            finally:
                wiki.close()
                transport.close()
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return

        request = Request(scope)
        path, method = request.url.path, request.method

        async def hardened_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(SECURITY_HEADERS)
            elif method == "HEAD" and message["type"] == "http.response.body":
                message = {**message, "body": b""}
            await send(message)

        async def reject(status: int, detail: str) -> None:
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, hardened_send)

        if not local_request(request):
            await reject(403, "The viewer accepts same-origin loopback requests only.")
        elif method not in {"GET", "HEAD"}:
            await reject(405, "The engineering wiki viewer is read-only.")
        elif path not in VIEWER_ROUTES or scope.get("raw_path", path.encode()) != path.encode():
            await reject(404, "This route is not available in the viewer.")
        else:
            try:
                if path in CORPUS_ROUTES:
                    validate_tree(root)
                if path == "/note":
                    validate_note(root, request)
            except (EngineError, OSError):
                if path == "/note":
                    await reject(404, "No available wiki document at this path.")
                else:
                    await reject(503, "The engineering wiki corpus is unavailable or contains an unsafe path.")
                return

            if path == "/":
                await HTMLResponse(index)(scope, receive, hardened_send)
            elif path in VIEWER_ASSETS:
                body = assets.joinpath(path[1:]).read_bytes()
                await Response(body, media_type=VIEWER_ASSETS[path])(scope, receive, hardened_send)
            else:
                await native({**scope, "method": "GET"}, receive, hardened_send)

    return viewer


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--bundle", type=Path, required=True, help="Authorized engineering wiki directory")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    try:
        app = create_viewer_app(args.bundle)
    except (EngineError, OSError):
        parser.error("the engineering wiki corpus is unavailable or contains an unsafe path")
    uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
