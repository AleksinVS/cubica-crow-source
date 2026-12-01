"""Explicit engineering providers; only opt-in disabled classification permits native fallback."""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urljoin, urlsplit

import httpx

from .protocol import ClassifierUnavailable, EngineError

GLM_MODEL = "glm-5.3-flash"
CODING_ENDPOINT = "https://api.z.ai/api/coding/paas/v4/chat/completions"
GENERAL_ENDPOINT = "https://api.z.ai/api/paas/v4/chat/completions"
CLEF_INPUT_BYTES = 16 * 1024
LUNA_MODEL = "gpt-6-luna"
LUNA_BASE_URL = "https://api.openai.com/v1"
LUNA_ENDPOINT = LUNA_BASE_URL + "/decisions"


def required(values: Mapping[str, Any], name: str) -> str:
    value = values.get(name)
    if not isinstance(value, str) or not value.strip() or "\r" in value or "\n" in value:
        raise EngineError("invalid_request")
    return value


def resolve_llm(config: dict[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    # Environment access is opt-in in the private --config file. Never load an
    # env file or reuse editor AG-UI/shadow activation credentials.
    connection = config.get("connection", "explicit")
    if connection == "pks":
        target = urljoin(required(env, "PKS_BASE_URL"), "chat/completions")
        if target != CODING_ENDPOINT or required(env, "PKS_MODEL") != GLM_MODEL:
            raise EngineError("invalid_request")
        return {"base_url": target.removesuffix("/chat/completions"), "model": GLM_MODEL,
                "api_key": required(env, "PKS_KEY")}
    if connection == "editor-zai":
        target = required(env, "CUBICA_EDITOR_ZAI_ENDPOINT")
        model = env.get("CUBICA_EDITOR_ZAI_MODEL") or GLM_MODEL
        if (target != GENERAL_ENDPOINT and not (target == CODING_ENDPOINT and
                env.get("CUBICA_EDITOR_ZAI_ALLOW_CODING_ENDPOINT") == "1")) or model != GLM_MODEL:
            raise EngineError("invalid_request")
        return {"base_url": target.removesuffix("/chat/completions"), "model": model,
                "api_key": required(env, "ZAI_API_KEY")}
    if connection != "explicit":
        raise EngineError("invalid_request")
    return {**config, "base_url": required(config, "base_url"), "model": config.get("model") or GLM_MODEL}


def endpoint(value: str) -> str:
    try:
        parts = urlsplit(value)
        if parts.username or parts.password or parts.query or parts.fragment or not parts.hostname:
            raise ValueError()
        if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "::1")):
            raise ValueError()
        _ = parts.port
    except ValueError:
        raise EngineError("invalid_request") from None
    return value.rstrip("/")


def encode(body: dict[str, Any]) -> bytes:
    return json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def probability(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and 0 <= value <= 1


def clef_result(envelope: dict[str, Any], questions: dict[str, Any]) -> dict[str, Any]:
    result = envelope.get("result")
    if envelope.get("success") is not True or not isinstance(result, dict):
        raise EngineError("unknown_outcome")
    answers = result.get("answers")
    if not isinstance(answers, dict) or answers.keys() != questions.keys():
        raise EngineError("unknown_outcome")
    if result.get("model", "clef-flash") not in ("clef-flash", "@cf/cloudflare/clef-flash"):
        raise EngineError("unknown_outcome")
    for key, question in questions.items():
        answer = answers[key]
        if not isinstance(answer, dict) or answer.get("type") != question["type"]:
            raise EngineError("unknown_outcome")
        if question["type"] == "noul":
            if not probability(answer.get("noul")):
                raise EngineError("unknown_outcome")
        else:
            distribution = answer.get("probabilities")
            if (not isinstance(distribution, dict) or distribution.keys() != question["criteria"].keys() or
                    answer.get("choice") not in question["criteria"] or not probability(answer.get("confidence")) or
                    not all(probability(value) for value in distribution.values()) or
                    abs(sum(distribution.values()) - 1) > .001):
                raise EngineError("unknown_outcome")
    return result


def resolve_luna(config: dict[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    """Opt-in private credentials; never route the OpenAI key to a custom host."""
    if (config.get("model", LUNA_MODEL) != LUNA_MODEL or
            config.get("base_url", LUNA_BASE_URL) not in (LUNA_BASE_URL, LUNA_BASE_URL + "/")):
        raise EngineError("invalid_request")
    resolved = {**config, "base_url": LUNA_BASE_URL, "model": LUNA_MODEL}
    reference = config.get("api_key_env")
    if reference is not None:
        if reference not in ("OpenAI_API_KEY", "OPENAI_API_KEY") or "api_key" in config:
            raise EngineError("invalid_request")
        # The requested mixed-case variable wins over an explicitly configured
        # uppercase alias. Its absence never enables implicit alias discovery.
        name = "OpenAI_API_KEY" if "OpenAI_API_KEY" in env else reference
        resolved["api_key"] = required(env, name)
    required(resolved, "api_key")
    return resolved


def luna_request(payload: dict[str, Any]) -> dict[str, Any]:
    questions = payload.get("questions")
    if (not isinstance(payload.get("state"), str) or not isinstance(questions, dict) or
            not 1 <= len(questions) <= 400):
        raise EngineError("invalid_request")
    mapped = []
    for name, question in questions.items():
        if (not isinstance(name, str) or not isinstance(question, dict) or
                not isinstance(question.get("instructions"), str)):
            raise EngineError("invalid_request")
        item = {"name": name, "instructions": question["instructions"]}
        if question.get("type") == "noul":
            item["type"] = "predicate"
        elif question.get("type") == "choice":
            criteria = question.get("criteria")
            if (not isinstance(criteria, dict) or not 2 <= len(criteria) <= 255 or
                    not all(isinstance(key, str) and isinstance(value, str) for key, value in criteria.items())):
                raise EngineError("invalid_request")
            item["type"] = "choice"
            item["choices"] = [{"value": key, "description": value} for key, value in criteria.items()]
        else:
            raise EngineError("invalid_request")
        mapped.append(item)
    return {"model": LUNA_MODEL, "input": payload["state"], "questions": mapped}


def luna_result(response: dict[str, Any], questions: dict[str, Any]) -> dict[str, Any]:
    """Validate the external Decisions contract before native CROW sees answers."""
    answers = response.get("answers")
    if ("error" in response or response.get("model", LUNA_MODEL) != LUNA_MODEL or
            not isinstance(answers, list) or len(answers) != len(questions)):
        raise EngineError("unknown_outcome")
    mapped = {}
    for answer in answers:
        if not isinstance(answer, dict):
            raise EngineError("unknown_outcome")
        name = answer.get("name")
        if not isinstance(name, str) or name not in questions or name in mapped:
            raise EngineError("unknown_outcome")
        if answer.get("type") == "refusal":
            raise EngineError("policy_denied")
        question = questions[name]
        if question["type"] == "noul":
            if answer.get("type") != "predicate" or not probability(answer.get("probability")):
                raise EngineError("unknown_outcome")
            mapped[name] = {"type": "noul", "noul": answer["probability"]}
        else:
            choice, distribution = answer.get("choice"), answer.get("probabilities")
            criteria = question["criteria"]
            if (answer.get("type") != "choice" or not isinstance(choice, str) or choice not in criteria or
                    not probability(answer.get("confidence")) or not isinstance(distribution, list) or
                    len(distribution) != len(criteria)):
                raise EngineError("unknown_outcome")
            probabilities = {}
            for option in distribution:
                if not isinstance(option, dict):
                    raise EngineError("unknown_outcome")
                value = option.get("value")
                if (not isinstance(value, str) or value not in criteria or value in probabilities or
                        not probability(option.get("probability"))):
                    raise EngineError("unknown_outcome")
                probabilities[value] = option["probability"]
            if abs(math.fsum(probabilities.values()) - 1) > .001:
                raise EngineError("unknown_outcome")
            mapped[name] = {"type": "choice", "choice": choice, "confidence": answer["confidence"],
                            "probabilities": {key: probabilities[key] for key in criteria}}
    result = {"model": LUNA_MODEL, "answers": {key: mapped[key] for key in questions}}
    if "usage" in response:
        usage = response["usage"]
        if not isinstance(usage, dict):
            raise EngineError("unknown_outcome")
        # Native accounting needs numeric counters only, never arbitrary remote
        # strings or error diagnostics. Preserve cache/reasoning counters too.
        safe_usage = {}
        fields = ("input_tokens", "output_tokens", "total_tokens")
        for key in fields:
            if key in usage:
                if type(usage[key]) is not int or usage[key] < 0:
                    raise EngineError("unknown_outcome")
                safe_usage[key] = usage[key]
        for key, fields in (("input_tokens_details", ("cached_tokens", "cache_write_tokens")),
                            ("output_tokens_details", ("reasoning_tokens",))):
            if key in usage:
                if not isinstance(usage[key], dict):
                    raise EngineError("unknown_outcome")
                details = {field: usage[key][field] for field in fields if field in usage[key]}
                if not all(type(value) is int and value >= 0 for value in details.values()):
                    raise EngineError("unknown_outcome")
                safe_usage[key] = details
        result["usage"] = safe_usage
    return result


class ExplicitProviders:
    def __init__(self, path: Path | None, *, transport: httpx.BaseTransport | None = None,
                 env: Mapping[str, str] | None = None) -> None:
        self.config = json.loads(path.read_text(encoding="utf-8")) if path else None
        self.transport = transport
        if self.config is not None:
            if (self.config.get("classifier", {}).get("provider") == "disabled" and
                    self.config.get("allow_classifier_fallback") is not True):
                raise EngineError("policy_denied")
            environment = os.environ if env is None else env
            embedder = self.config.get("embedder", {})
            local_only = isinstance(embedder, dict) and embedder.get("local_only") is True
            if local_only and (embedder.get("base_url") != "http://127.0.0.1:11434/v1" or "api_key" in embedder):
                raise EngineError("invalid_request")
            if "llm" in self.config or not local_only:
                self.config["llm"] = resolve_llm(self.config["llm"], environment)
                self.llm_model = required(self.config["llm"], "model")
            if self.config.get("classifier", {}).get("provider") == "luna-decisions":
                self.config["classifier"] = resolve_luna(self.config["classifier"], environment)

    def __call__(self, channel: str, op: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self.config is None or channel not in self.config:
            raise EngineError("policy_denied")
        try:
            config = self.config[channel]
            if channel == "embedder":
                if op != "retrieve_embedding":
                    raise EngineError("policy_denied")
                return self._send(endpoint(required(config, "base_url")) + "/embeddings", config,
                                  encode({"input": payload["input"], "model": required(config, "model")}))
            provider = config.get("provider", "jev") if channel == "classifier" else "llm"
            if provider == "disabled":
                # This is an explicit engineering choice, never a diagnosis of
                # a failed provider. Only the engine's existing fallback path
                # may handle it, with the second opt-in forwarded by the CLI.
                if self.config.get("allow_classifier_fallback") is not True:
                    raise EngineError("policy_denied")
                raise ClassifierUnavailable()
            if provider == "luna-decisions":
                body = luna_request(payload)
                result = self._send(LUNA_ENDPOINT, config, encode(body))
                return luna_result(result, payload["questions"])
            if provider == "clef-flash":
                requests = self._clef_requests(config, payload)
            else:
                if channel == "classifier" and (provider != "jev" or config["model"] not in ("typesafe/jev-1.13", "jev-1.13.0")):
                    raise EngineError("invalid_request")
                path = "/systemone" if channel == "classifier" else "/chat/completions"
                requests = [(endpoint(required(config, "base_url")) + path,
                             {**payload, "model": config["model"]})]
            answers: dict[str, Any] = {}
            result: dict[str, Any] = {}
            for url, body in requests:
                result = self._send(url, config, encode(body))
                if provider == "clef-flash":
                    result = clef_result(result, body["questions"])
                if len(requests) > 1:
                    answers.update(result["answers"])
            return {"model": "clef-flash", "answers": answers} if len(requests) > 1 else result
        except (EngineError, ClassifierUnavailable):
            raise
        except Exception:
            raise EngineError("unknown_outcome") from None

    def _clef_requests(self, config: dict[str, Any], payload: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
        account = required(config, "account_id")
        required(config, "api_key")
        limit = config.get("max_input_bytes", CLEF_INPUT_BYTES)
        if not re.fullmatch("[a-f0-9]{32}", account) or type(limit) is not int or not 1 <= limit <= CLEF_INPUT_BYTES:
            raise EngineError("invalid_request")
        questions = payload.get("questions")
        if not isinstance(payload.get("state"), str) or not isinstance(questions, dict) or not questions:
            raise EngineError("invalid_request")
        requests = []
        url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/cloudflare/clef-flash"
        def body_for(batch: dict[str, Any]) -> dict[str, Any]:
            return {"model": "clef-flash", "state": payload["state"], "questions": batch}
        batch: dict[str, Any] = {}
        for key, question in questions.items():
            if (not re.fullmatch("[A-Za-z0-9_.-]{1,100}", key) or not isinstance(question, dict) or
                    question.get("type") not in ("choice", "noul") or not isinstance(question.get("instructions"), str)):
                raise EngineError("invalid_request")
            if question["type"] == "choice":
                criteria = question.get("criteria")
                if not isinstance(criteria, dict) or not 2 <= len(criteria) <= 255 or not all(isinstance(value, str) for value in criteria.values()):
                    raise EngineError("invalid_request")
            candidate = {**batch, key: question}
            if len(batch) == 64 or len(encode(body_for(candidate))) > limit:
                if not batch:
                    raise EngineError("invalid_request")
                requests.append((url, body_for(batch)))
                batch = {key: question}
                if len(encode(body_for(batch))) > limit:
                    raise EngineError("invalid_request")
            else:
                batch = candidate
        if batch:
            requests.append((url, body_for(batch)))
        # Plan all batches before transmitting, including any late overage.
        return requests

    def _send(self, url: str, config: dict[str, Any], body: bytes) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if config.get("api_key"):
            headers["Authorization"] = "Bearer " + required(config, "api_key")
        limit = self.config.get("max_response_bytes", 8 * 1024 * 1024)  # type: ignore[union-attr]
        if type(limit) is not int or limit < 1:
            raise EngineError("invalid_request")
        # Streaming bounds successful bodies too; post().json() buffers without a limit.
        with httpx.Client(timeout=120, follow_redirects=False, trust_env=False, transport=self.transport) as client:
            with client.stream("POST", url, headers=headers, content=body) as response:
                if response.status_code in (401, 403):
                    raise EngineError("auth_denied")
                if not 200 <= response.status_code < 300:
                    raise EngineError("unknown_outcome")
                declared = response.headers.get("content-length")
                if declared is not None and int(declared) > limit:
                    raise EngineError("unknown_outcome")
                chunks = bytearray()
                for chunk in response.iter_bytes():
                    if len(chunks) + len(chunk) > limit:
                        raise EngineError("unknown_outcome")
                    chunks.extend(chunk)
                data = json.loads(chunks)
                if not isinstance(data, dict):
                    raise EngineError("unknown_outcome")
                return data
