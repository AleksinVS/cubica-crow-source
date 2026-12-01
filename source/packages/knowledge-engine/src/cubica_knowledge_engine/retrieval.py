"""Search the admitted Markdown without changing CROW routing or the corpus."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Literal, TypedDict, cast

import snowballstemmer
from llmw2.agents import lexical
from llmw2.agents.prompts import Prompts
from llmw2.agents.steps import check_select
from llmw2.agents.steps_crow import PASSAGE_CHARS, SEARCH_K
from llmw2.bundle.document import OKFDocumentError
from llmw2.bundle.origin import Origin
from llmw2.bundle.tree import INDEX, LOG, RAW, Note
from llmw2.errors import InputError
from llmw2.models.classifier import Classifier
from llmw2.search import Hit, exact_expressions
from llmw2.wiki import Wiki

from .native_files import read_document
from .protocol import EngineError

_RUSSIAN = re.compile(r"[а-яё]+")
_SHORT_ASCII = re.compile(r"(?<![^\W_])[a-zA-Z0-9]{1,2}(?![^\W_])")
_TECHNICAL = re.compile(r"(?<![\w+#])[A-Za-z](?:\+\+|#)(?![\w+#])")
_SHORT_STOP_WORDS = frozenset("a i am an as at be by do he if in is it me my no of on or so to up us we".split())
_MAX_PASSAGE_WINDOWS = 256


class NumberRange(TypedDict, total=False):
    min: int | float
    max: int | float


class SearchArgs(TypedDict, total=False):
    question: str
    mode: Literal["ranked", "literal"]
    where: dict[str, str | NumberRange]
    limit: int
    offset: int
    include_sources: bool


class SearchAnalyzer:
    def __init__(self) -> None:
        # Snowball uses mutable per-word state. An analyzer belongs to one search.
        self._stem = lru_cache(maxsize=16384)(snowballstemmer.stemmer("russian").stemWord)

    def words(self, text: str) -> Iterable[str]:
        for token in lexical.words(text):
            if _RUSSIAN.fullmatch(token):
                token = self._stem(token.replace("ё", "е"))
            if "." in token or "," in token:
                yield "number" + token.replace(".", "dot").replace(",", "comma")
            else:
                yield "word" + token
        # Encode these terms so CROW's query tokenizer sees a single token;
        # the distinct prefix keeps them separate from ordinary words.
        technical = _TECHNICAL.findall(text)
        short = _SHORT_ASCII.findall(_TECHNICAL.sub(" ", text) if technical else text)
        for token in short + technical:
            normalized = token.lower()
            if not normalized.isdecimal() and normalized not in _SHORT_STOP_WORDS:
                yield "code" + normalized.encode("ascii").hex()


def bm25_scores(question: str, documents: Mapping[str, str]) -> dict[str, float]:
    analyzer = SearchAnalyzer()
    counts = {key: Counter(analyzer.words(text)) for key, text in documents.items()}
    return lexical.Bm25(counts).scores(" ".join(analyzer.words(question)))


def rank_notes(notes: Iterable[Note], question: str) -> list[Note]:
    by_path = {note.rel: note for note in sorted(notes, key=lambda note: note.rel)}
    exact_query = question.strip().casefold()
    expressions = {exact_query, *(e.casefold() for e in exact_expressions(question))}
    exact = re.compile(r"(?<![\w+#])(?:" + "|".join(map(re.escape, sorted(expressions))) + r")(?![\w+#])")
    analyzer = SearchAnalyzer()
    counts, priorities = {}, {}
    for rel, note in by_path.items():
        text = f"{note.title}\n{note.summary}\n\n{note.main_body()}"
        counts[rel] = Counter(analyzer.words(text))
        if exact_query.removeprefix("/") == rel.casefold() or exact_query == note.title.casefold():
            priorities[rel] = 2
        else:
            priorities[rel] = int(exact.search(text.casefold()) is not None)
    scores = lexical.Bm25(counts).scores(" ".join(analyzer.words(question)))
    order = [(priorities[rel], round(score, 9), rel) for rel, score in scores.items()]
    # Native BM25 sums a set of query terms. Round insignificant differences
    # before the path tie-breaker so restarting the process keeps page order.
    order.sort(key=lambda hit: (-hit[0], -hit[1], hit[2]))
    return [by_path[rel] for exact_match, score, rel in order if exact_match or score > 0]


def native_hits(notes: Iterable[Note], question: str, k: int) -> list[Hit]:
    return [Hit(n.rel, n.title, n.summary, rank) for rank, n in enumerate(rank_notes(notes, question)[:k], 1)]


SelectRanker = Callable[[list[Note], str, int], list[Note]]


def select_notes(wiki: Wiki, question: str, *, forgotten: Callable[[str], bool],
                 candidate_limit: int = SEARCH_K, passage_chars: int = PASSAGE_CHARS,
                 ranker: SelectRanker | None = None, engineering: bool = False,
                 embedding_only: bool = False) -> list[Note]:
    if not question.strip():
        raise EngineError("invalid_request")
    tree = wiki.tree()
    for folder in tree.walk():
        folder.notes = [n for n in folder.notes if (engineering or n.frontmatter.get("type") == "Note") and current(n, forgotten)]
    notes = tree.all_notes()
    if embedding_only:
        if ranker is None:
            raise EngineError("invalid_request")
        # Native select can ask a classifier or a navigation LLM. This
        # explicitly admitted profile only runs CROW's hybrid ranker.
        return check_select(ranker(notes, question, min(candidate_limit, wiki.cfg.crow.k)), tree)
    ctx = wiki.researcher().ctx
    candidates: list[Note] = []

    def find(query: str, _native_limit: int) -> list[Note]:
        ranked = rank_notes(notes, query)[:candidate_limit] if ranker is None else ranker(notes, query, candidate_limit)
        candidates[:] = ranked
        return ranked

    ctx.search = find
    if passage_chars != PASSAGE_CHARS and ctx.classifier is not None:
        ctx = replace(ctx, classifier=cast(Classifier, _PassageClassifier(ctx.classifier, ctx.prompts, candidates, passage_chars)))
    return check_select(wiki.steps.select(ctx, tree, question), tree)


class _PassageClassifier:
    """Change only the passage sent to the configured native classifier."""

    def __init__(self, classifier: Classifier, prompts: Prompts, candidates: list[Note], chars: int) -> None:
        self.classifier = classifier
        self.prompts = prompts
        self.candidates = candidates
        self.chars = chars

    def nouls(self, state: str, questions: dict[str, str], *, op: str = "") -> dict[str, float]:
        # CROW 1.0.5 pins the first hit and batches the remainder as n0, n1, ….
        if op == "retrieve_note":
            notes = self.candidates[1:]
            if list(questions) != [f"n{i}" for i in range(len(notes))]:
                raise EngineError("operation_failed")
            questions = {
                key: self.prompts.render("classifier/retrieval_note", title=note.title, summary=note.summary,
                                         passage=_passage(note, state, self.chars))
                for key, note in zip(questions, notes, strict=True)
            }
        return self.classifier.nouls(state, questions, op=op)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.classifier, name)


def _passage(note: Note, question: str, chars: int) -> str:
    body = " ".join(note.main_body().split())
    stop = max(len(body) - chars, 0)
    # Keep the ordinary half-window overlap. Sample across unusually long
    # bodies so small configured windows cannot grow the BM25 index unbounded.
    step = max(chars // 2, math.ceil(stop / (_MAX_PASSAGE_WINDOWS - 1)))
    starts = [*range(0, stop, step), stop]
    windows = {str(start): body[start:start + chars] for start in starts}
    scores = bm25_scores(question, windows)
    return windows[max(scores, key=lambda key: round(scores[key], 9))]


def current(note: Note, forgotten: Callable[[str], bool]) -> bool:
    if note.frontmatter.get("removed") or "\0" in note.body:
        return False
    sources = note.frontmatter.get("sources")
    records = [note.frontmatter]
    if isinstance(sources, list):
        records.extend(source for source in sources if isinstance(source, dict))
    try:
        return not any(forgotten(Origin.from_dict(origin).key) for record in records
                       if isinstance(origin := record.get("origin"), dict))
    except InputError:
        return False


def matching_fields(note: Note, where: Mapping[str, str | NumberRange]) -> bool:
    if not where:
        return True
    fields = note.frontmatter.get("fields")
    if not isinstance(fields, dict):
        return False
    for key, expected in where.items():
        if key not in fields:
            return False
        value = fields[key]
        if isinstance(expected, str):
            values = value if isinstance(value, (list, tuple, set)) else (value,)
            if not any(str(item) == expected for item in values):
                return False
        elif not _number(value) or not expected.get("min", -math.inf) <= value <= expected.get("max", math.inf):
            return False
    return True


def _number(value: Any) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


def check_ranges(where: Mapping[str, str | NumberRange]) -> None:
    for expected in where.values():
        if isinstance(expected, dict) and (not all(map(_number, expected.values())) or
                                          expected.get("min", -math.inf) > expected.get("max", math.inf)):
            raise EngineError("invalid_request")


def search_page(root: Path, revisions: Mapping[str, str], args: SearchArgs,
                forgotten: Callable[[str], bool], *, engineering: bool = False) -> tuple[list[tuple[Note, int | None]], int | None]:
    where = args.get("where", {})
    check_ranges(where)
    question = args.get("question")
    literal = args.get("mode") == "literal"
    include_sources = literal and args.get("include_sources", False)
    ranked = not literal and question is not None
    if ranked and not question.strip():
        raise EngineError("invalid_request")
    offset = int(args.get("offset", 0))
    limit = int(args.get("limit", 8))
    end = offset + limit
    found = []
    skipped = 0
    for rel in sorted(revisions):
        path = PurePosixPath(rel)
        if (path.suffix != ".md" or path.name == LOG or "\\" in rel or
                any(part.startswith(".") for part in path.parts)):
            continue
        raw = path.parts[0] == RAW
        if raw and (not include_sources or path.parts[1] == "files"):
            continue
        index = path.name == INDEX and not raw
        if index and not literal:
            continue
        try:
            note, encoding = read_document(root, rel)
        except OKFDocumentError:
            continue
        note_type = note.frontmatter.get("type")
        eligible = note_type == "Source" if raw else index or engineering or note_type == "Note"
        if (encoding != "utf8" or not eligible or
                not current(note, forgotten) or not matching_fields(note, where)):
            continue
        if literal and question is not None:
            match = note.body.find(question)
            if match < 0:
                continue
        else:
            match = None
        if not ranked and skipped < offset:
            skipped += 1
            continue
        if not ranked and len(found) == limit:
            return found, end
        found.append((note, match))
    if ranked:
        order = rank_notes((note for note, _ in found), question)
        return [(note, None) for note in order[offset:end]], end if end < len(order) else None
    return found, None
