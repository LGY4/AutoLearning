from __future__ import annotations

import os

os.environ["MODEL_PROVIDER"] = "mock"

from typing import Dict, List

import pytest
from pydantic import BaseModel

from app.services import model_gateway
from app.services.model_gateway import ModelOverride


class QuizPayload(BaseModel):
    questions: List[Dict]


def test_generate_json_retries_until_valid(monkeypatch) -> None:
    model_gateway._cb_state.clear()
    calls = iter(["not-json", '{"questions":[{"stem":"栈是什么","answer":"后进先出"}]}'])

    monkeypatch.setattr(
        model_gateway,
        "get_model_status",
        lambda: {
            "provider": "spark",
            "spark_ready": True,
            "spark_model": "generalv3.5",
            "websocket_ready": True,
            "mode": "spark",
            "json_retries": 2,
        },
    )
    monkeypatch.setattr(model_gateway, "_call_spark", lambda prompt: next(calls))

    payload = model_gateway.generate_json(
        "生成测试",
        fallback={"questions": []},
        required_keys=["questions"],
        schema=QuizPayload,
        model_override=ModelOverride(provider="spark"),
    )

    assert payload["_model_mode"] == "spark"
    assert payload["_retry_count"] == 1
    assert payload["questions"]


def test_generate_json_raises_after_failures(monkeypatch) -> None:
    model_gateway._cb_state.clear()
    monkeypatch.setattr(
        model_gateway,
        "get_model_status",
        lambda: {
            "provider": "spark",
            "spark_ready": True,
            "spark_model": "generalv3.5",
            "websocket_ready": True,
            "mode": "spark",
            "json_retries": 1,
        },
    )
    monkeypatch.setattr(model_gateway, "_call_spark", lambda prompt: '{"items":[]}')

    from app.core.errors import ServiceError

    with pytest.raises(ServiceError, match="结构化 JSON 生成失败"):
        model_gateway.generate_json(
            "生成测试",
            required_keys=["questions"],
            schema=QuizPayload,
            max_retries=1,
            model_override=ModelOverride(provider="spark"),
        )


def test_llm_response_cache_hits(monkeypatch) -> None:
    model_gateway._cb_state.clear()
    model_gateway.clear_llm_cache()
    calls = {"n": 0}

    def fake_call(prompt, override=None):
        calls["n"] += 1
        return f"answer:{prompt}"

    monkeypatch.setattr(model_gateway, "_call_openai_compatible", fake_call)
    override = ModelOverride(provider="openai_compatible", api_key="test-key", model_name="test-model", temperature=0.0)

    first = model_gateway._dispatch_text("缓存测试", override)
    second = model_gateway._dispatch_text("缓存测试", override)

    assert first == second == "answer:缓存测试"
    assert calls["n"] == 1
    metrics = model_gateway.get_llm_metrics()["metrics"]
    assert metrics["cache_hits"] >= 1
    assert metrics["cache_misses"] >= 1
    recent = model_gateway.get_llm_metrics()["recent_calls"]
    assert any(c["cache"] == "hit" for c in recent)
    assert any(c["cache"] == "miss" for c in recent)


def test_llm_json_cache_returns_copy(monkeypatch) -> None:
    model_gateway.clear_llm_cache()
    calls = {"n": 0}

    def fake_json_call(prompt, override=None):
        calls["n"] += 1
        return {"answer": "A"}

    monkeypatch.setattr(model_gateway, "_call_openai_compatible_json", fake_json_call)
    override = ModelOverride(provider="openai_compatible", api_key="test-key", model_name="test-model", temperature=0.0)

    first = model_gateway._dispatch_json("json-cache-test", override)
    first["answer"] = "MUTATED"
    second = model_gateway._dispatch_json("json-cache-test", override)

    assert calls["n"] == 1
    assert second["answer"] == "A"


def test_extract_json_object_repairs_malformed() -> None:
    payload = model_gateway._extract_json_object("{questions: [{stem: '栈是什么', answer: '后进先出'}],}")
    assert payload["questions"][0]["answer"] == "后进先出"
