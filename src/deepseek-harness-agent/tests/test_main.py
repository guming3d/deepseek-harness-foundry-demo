import asyncio
import importlib
import json
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("OTEL_SDK_DISABLED", "true")


class FakeHarnessError(Exception):
    pass


class FakeRequest:
    def __init__(self, payload):
        self._payload = payload
        self.state = SimpleNamespace(session_id="session-test")

    async def json(self):
        return self._payload


fake_harness_module = types.ModuleType("deepseek_harness")
fake_harness_module.DeepSeekHarness = object
fake_errors_module = types.ModuleType("deepseek_harness.errors")
fake_errors_module.HarnessError = FakeHarnessError
sys.modules.setdefault("deepseek_harness", fake_harness_module)
sys.modules.setdefault("deepseek_harness.errors", fake_errors_module)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
main = importlib.import_module("main")


def test_invocation_returns_harness_response(monkeypatch):
    monkeypatch.setattr(
        main,
        "_run_harness",
        lambda message, session_id: ("done", "completed", ["hello.txt"]),
    )

    response = asyncio.run(main.invoke(FakeRequest({"message": "Say hello"})))
    body = json.loads(response.body)

    assert response.status_code == 200
    assert body["response"] == "done"
    assert body["finish_reason"] == "completed"
    assert body["session_id"] == "session-test"
    assert body["files_changed"] == ["hello.txt"]


def test_invocation_rejects_empty_message():
    response = asyncio.run(main.invoke(FakeRequest({"message": " "})))

    assert response.status_code == 422
    assert json.loads(response.body) == {
        "error": "'message' must be a non-empty string."
    }


def test_harness_session_id_is_safe_and_user_scoped():
    first = main._harness_session_id("../unsafe", "user-a")
    second = main._harness_session_id("../unsafe", "user-b")

    assert first.startswith("foundry-")
    assert "/" not in first
    assert first != second
