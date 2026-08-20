import asyncio
import hashlib
import json
import logging
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

from azure.ai.agentserver.invocations import InvocationAgentServerHost
from deepseek_harness import DeepSeekHarness
from deepseek_harness.errors import HarnessError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

LOGGER = logging.getLogger(__name__)
CONFIG_PATH = Path(__file__).with_name("hosted.cordis.yml")
RUN_LOCK = asyncio.Lock()

OPENAPI_SPEC = {
    "openapi": "3.0.3",
    "info": {
        "title": "DeepSeek Harness Hosted Agent",
        "version": "1.0.0",
        "description": "Runs one DeepSeek Harness turn in a Foundry hosted-agent session.",
    },
    "paths": {
        "/invocations": {
            "post": {
                "summary": "Run the agent",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["message"],
                                "properties": {
                                    "message": {
                                        "type": "string",
                                        "minLength": 1,
                                        "maxLength": 20000,
                                    }
                                },
                                "additionalProperties": False,
                            }
                        }
                    },
                },
                "responses": {
                    "200": {
                        "description": "Agent response",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["session_id", "response"],
                                    "properties": {
                                        "session_id": {"type": "string"},
                                        "response": {"type": "string"},
                                        "finish_reason": {
                                            "type": "string",
                                            "nullable": True,
                                        },
                                        "files_changed": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                    },
                                }
                            }
                        },
                    }
                },
            }
        }
    },
}

app = InvocationAgentServerHost(openapi_spec=OPENAPI_SPEC)


class AgentConfigurationError(RuntimeError):
    pass


class DeepSeekApiError(RuntimeError):
    pass


def _read_positive_int(name: str, default: int) -> int:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default

    try:
        value = int(raw_value)
    except ValueError as exc:
        raise AgentConfigurationError(f"{name} must be an integer") from exc
    if value <= 0:
        raise AgentConfigurationError(f"{name} must be a positive integer")
    return value


def _available_models(api_key: str) -> set[str]:
    base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    request = urllib.request.Request(
        f"{base_url}/models",
        headers={
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "deepseek-harness-foundry-demo/1.0",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        raise DeepSeekApiError(
            f"DeepSeek API credential check returned HTTP {exc.code}."
        ) from exc
    except (urllib.error.URLError, socket.timeout) as exc:
        raise DeepSeekApiError("DeepSeek API is unreachable from the container.") from exc
    except json.JSONDecodeError as exc:
        raise DeepSeekApiError("DeepSeek API returned an invalid models response.") from exc

    models = {
        item["id"]
        for item in payload.get("data", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    if not models:
        raise DeepSeekApiError("DeepSeek API returned no available models.")
    return models


def _snapshot_files(workspace: Path) -> dict[str, tuple[int, int]]:
    snapshot: dict[str, tuple[int, int]] = {}
    for path in workspace.rglob("*"):
        if path.is_file():
            stat = path.stat()
            snapshot[str(path.relative_to(workspace))] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


def _run_harness(
    message: str, session_id: str
) -> tuple[str, str | None, list[str]]:
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise AgentConfigurationError("DEEPSEEK_API_KEY is not configured")

    model = os.getenv("DSH_MODEL", "deepseek-v4-flash")
    available_models = _available_models(api_key)
    if model not in available_models:
        available = ", ".join(sorted(available_models))
        raise AgentConfigurationError(
            f"DSH_MODEL '{model}' is unavailable. Available models: {available}"
        )

    home = Path.home()
    workspace = Path(os.getenv("DSH_WORKSPACE", home / "workspace")).resolve()
    session_root = Path(
        os.getenv("DSH_SESSION_ROOT", home / ".dsh-sessions")
    ).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    session_root.mkdir(parents=True, exist_ok=True)
    before = _snapshot_files(workspace)

    started_at = time.monotonic()
    LOGGER.info("Starting DeepSeek Harness turn with model %s", model)
    with DeepSeekHarness(
        provider=os.getenv("DSH_PROVIDER", "deepseek-official"),
        model=model,
        max_tokens=_read_positive_int("DSH_MAX_TOKENS", 8192),
        cwd=str(workspace),
        session_root=str(session_root),
        cordis=str(CONFIG_PATH),
        request_timeout_seconds=_read_positive_int("DSH_TIMEOUT_SECONDS", 180),
    ) as harness:
        result = harness.run(message, session_id=session_id)

    LOGGER.info(
        "DeepSeek Harness turn completed in %.1f seconds with reason %s",
        time.monotonic() - started_at,
        result.finish_reason,
    )
    after = _snapshot_files(workspace)
    files_changed = sorted(
        path for path, metadata in after.items() if before.get(path) != metadata
    )
    return result.final_response, result.finish_reason, files_changed


def _harness_session_id(foundry_session_id: str, user_id: str | None) -> str:
    identity = f"{user_id or 'anonymous'}:{foundry_session_id}".encode()
    return f"foundry-{hashlib.sha256(identity).hexdigest()}"


@app.invoke_handler
async def invoke(request: Request) -> Response:
    try:
        payload = await request.json()
    except json.JSONDecodeError:
        return JSONResponse({"error": "Request body must be valid JSON."}, status_code=400)

    if not isinstance(payload, dict):
        return JSONResponse({"error": "Request body must be a JSON object."}, status_code=400)

    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        return JSONResponse(
            {"error": "'message' must be a non-empty string."}, status_code=422
        )
    if len(message) > 20000:
        return JSONResponse(
            {"error": "'message' must not exceed 20,000 characters."},
            status_code=422,
        )

    session_id = request.state.session_id
    harness_session_id = _harness_session_id(
        session_id, getattr(request.state, "user_id", None)
    )

    try:
        async with RUN_LOCK:
            response, finish_reason, files_changed = await asyncio.to_thread(
                _run_harness, message.strip(), harness_session_id
            )
    except AgentConfigurationError as exc:
        LOGGER.error("Agent configuration error: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=503)
    except DeepSeekApiError as exc:
        LOGGER.error("DeepSeek API preflight failed: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=502)
    except (HarnessError, OSError, TimeoutError) as exc:
        LOGGER.exception("DeepSeek Harness invocation failed")
        return JSONResponse(
            {"error": "DeepSeek Harness invocation failed."},
            status_code=502,
        )

    return JSONResponse(
        {
            "session_id": session_id,
            "response": response,
            "finish_reason": finish_reason,
            "files_changed": files_changed,
        }
    )


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    app.run()
