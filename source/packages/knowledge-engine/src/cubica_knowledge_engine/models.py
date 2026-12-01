"""Contain the pinned upstream seam; native prompts/typed decisions stay upstream."""

from __future__ import annotations

import math
from typing import Any, Callable

import httpx

from llmw2.config import ClassifierConfig, EmbedderConfig, LLMConfig
from llmw2.errors import ModelError
from llmw2.models.classifier import Classifier
from llmw2.models.embedder import HttpEmbedder
from llmw2.models.llm import LLM
from llmw2.models.usage import UsageTracker

from .protocol import ClassifierUnavailable, EngineError

Callback = Callable[[str, str, dict[str, Any]], dict[str, Any]]


def no_network(request: httpx.Request) -> httpx.Response:
    raise EngineError("unknown_outcome")


class CallbackLLM(LLM):
    def __init__(self, cfg: LLMConfig, usage: UsageTracker, callback: Callback) -> None:
        self._client = httpx.Client(transport=httpx.MockTransport(no_network))
        super().__init__(cfg, usage, client=self._client)
        self.callback = callback
        self._op = ""

    def chat(self, messages: list[dict[str, str]], *, op: str = "", **kwargs: Any) -> str:
        self._op = op
        return super().chat(messages, op=op, **kwargs)

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        # Host controls each retry too. An unfinished response is terminal: no
        # upstream keep_cut or retry can turn a partial body into a replacement.
        try:
            data = self.callback("llm", self._op, payload)
            if data["choices"][0].get("finish_reason") != "stop":
                raise EngineError("unsafe_replacement")
            if not isinstance(data["choices"][0]["message"]["content"], str):
                raise EngineError("model_failure")
            return data
        except ClassifierUnavailable:
            raise EngineError("model_failure") from None
        except ModelError:
            raise EngineError("unknown_outcome") from None
        except (KeyError, IndexError, TypeError, AttributeError):
            raise EngineError("model_failure") from None

    def close(self) -> None:
        self._client.close()


class CallbackClassifier(Classifier):
    def __init__(self, cfg: ClassifierConfig, usage: UsageTracker, callback: Callback, *, allow_fallback: bool) -> None:
        self._client = httpx.Client(transport=httpx.MockTransport(no_network))
        super().__init__(cfg, usage, client=self._client)
        self.callback = callback
        self.allow_fallback = allow_fallback
        self._op = ""

    def ask(self, state: str, questions: dict[str, dict[str, Any]], *, op: str = "") -> dict[str, dict[str, Any]]:
        self._op = op
        try:
            return super().ask(state, questions, op=op)
        except ModelError:
            # Malformed/unknown classifier outcomes must not silently enable LLM.
            raise EngineError("model_failure") from None

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.callback("classifier", self._op, payload)
        except ClassifierUnavailable:
            if self.allow_fallback:
                # ask() normally sanitizes ModelError; this explicit outcome
                # needs to reach the native CROW fallback caller instead.
                raise
            raise EngineError("model_failure") from None

    def choice(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return super().choice(*args, **kwargs)
        except ClassifierUnavailable:
            raise ModelError("classifier unavailable; fallback authorized") from None
        except ModelError:
            raise EngineError("model_failure") from None

    def nouls(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return super().nouls(*args, **kwargs)
        except ClassifierUnavailable:
            raise ModelError("classifier unavailable; fallback authorized") from None
        except ModelError:
            raise EngineError("model_failure") from None

    def close(self) -> None:
        self._client.close()


class CallbackEmbedder(HttpEmbedder):
    """Reuse the native batch/response format with host-owned I/O."""

    def __init__(self, model: str, usage: UsageTracker, callback: Callback) -> None:
        self._client = httpx.Client(transport=httpx.MockTransport(no_network))
        super().__init__(EmbedderConfig(provider="openai", base_url="https://host.invalid/v1", model=model),
                         usage, client=self._client)
        self.callback = callback
        self.dimension: int | None = None

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.callback("embedder", "retrieve_embedding", payload)

    def __call__(self, texts: list[str]) -> list[list[float]]:
        try:
            vectors = super().__call__(texts)
        except ModelError:
            raise EngineError("unknown_outcome") from None
        if vectors and self.dimension is None:
            self.dimension = len(vectors[0])
        if any(len(vector) != self.dimension or not all(math.isfinite(value) for value in vector)
               for vector in vectors):
            raise EngineError("unknown_outcome")
        return vectors

    def close(self) -> None:
        self._client.close()
