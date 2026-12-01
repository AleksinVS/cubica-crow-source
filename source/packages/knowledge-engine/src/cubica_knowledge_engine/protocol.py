"""The repository JSON Schema is the sole structural protocol contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft7Validator


class EngineError(Exception):
    """Safe terminal code. Deliberately unrelated to upstream ModelError."""

    def __init__(self, code: str = "operation_failed") -> None:
        self.code = code
        super().__init__(code)


def schema_path() -> Path:
    # Generated from the canonical repository schema; also travels in wheels.
    return Path(__file__).with_name("crow-engine.schema.json")


def validate(message: Any, kind: str) -> dict[str, Any]:
    schema = json.loads(schema_path().read_text(encoding="utf-8"))
    validator = Draft7Validator({"$ref": f"#/$defs/{kind}", "$defs": schema["$defs"]})
    if not validator.is_valid(message):
        raise EngineError("invalid_request")
    return message


def send(stream: Any, message: dict[str, Any]) -> None:
    validate(message, message["kind"])
    stream.write(json.dumps(message, ensure_ascii=False, allow_nan=False) + "\n")
    stream.flush()


class StdioCallbacks:
    def __init__(self, request_id: str, incoming: Any, outgoing: Any) -> None:
        self.request_id = request_id
        self.incoming, self.outgoing = incoming, outgoing
        self.counter = 0

    def __call__(self, channel: str, op: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.counter += 1
        call_id = f"{self.request_id}:{self.counter}"
        send(self.outgoing, {"version": 1, "kind": "model_call", "id": call_id,
                             "request_id": self.request_id, "channel": channel, "op": op, "payload": payload})
        try:
            response = validate(json.loads(self.incoming.readline(16 * 1024 * 1024)), "model_response")
        except (ValueError, EngineError):
            raise EngineError("unknown_outcome") from None
        if response["id"] != call_id:
            raise EngineError("unknown_outcome")
        if not response["ok"]:
            if response["error"] == "classifier_unavailable":
                raise ClassifierUnavailable()
            raise EngineError(response["error"])
        return response["payload"]


class ClassifierUnavailable(Exception):
    """Only this explicit callback outcome may opt into upstream fallback."""
