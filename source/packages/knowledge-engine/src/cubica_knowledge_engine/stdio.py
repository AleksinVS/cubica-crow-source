"""Fixed one-shot NDJSON entrypoint. stdout is exclusively protocol messages."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

from .engine import Engine
from .protocol import EngineError, StdioCallbacks, send, validate


def run(incoming: Any, outgoing: Any) -> int:
    request_id = "invalid"
    engine = None
    # Upstream errors can contain a prompt or provider content. Never emit them.
    logging.disable(logging.CRITICAL)
    try:
        request = validate(json.loads(incoming.readline(64 * 1024 * 1024)), "request")
        request_id = request["id"]
        engine = Engine(request, StdioCallbacks(request_id, incoming, outgoing))
        send(outgoing, engine.execute())
        return 0
    except EngineError as exc:
        code = exc.code
    except KeyboardInterrupt:
        code = "cancelled"
    except Exception:
        code = "operation_failed"
    finally:
        if engine:
            engine.close()
    send(outgoing, {"version": 1, "kind": "result", "id": request_id, "ok": False, "error": code})
    return 1


def main() -> None:
    raise SystemExit(run(sys.stdin, sys.stdout))


if __name__ == "__main__":
    main()
