"""Russian output guidance for the optional native engineering answer."""

from __future__ import annotations

import re
from dataclasses import fields

from llmw2.agents.steps import CROW, StepContext
from llmw2.bundle.tree import Note

_WORDS = re.compile(r"[^\W\d_]+")
_RUSSIAN = re.compile(r"[а-яё]+", re.IGNORECASE)
_OTHER_CYRILLIC = re.compile(r"[іўїєґѓќђљњћџ]", re.IGNORECASE)


def russian_prose(text: str) -> bool:
    words = _WORDS.findall(text[:20000])
    cyrillic = sum(_RUSSIAN.fullmatch(word) is not None for word in words)
    return cyrillic >= 2 and cyrillic * 2 > len(words) and not _OTHER_CYRILLIC.search(text[:20000])


class RussianAnswerContext(StepContext):
    def _language_line(self, prompt: str, text: str | None) -> str:
        if prompt == "researcher/answer" and text and russian_prose(text):
            return "\n\nWrite the whole answer in Russian."
        return super()._language_line(prompt, text)


def russian_answer(ctx: StepContext, question: str, notes: list[Note]) -> str:
    localized = RussianAnswerContext(**{f.name: getattr(ctx, f.name) for f in fields(StepContext)})
    return CROW.answer(localized, question, notes)
