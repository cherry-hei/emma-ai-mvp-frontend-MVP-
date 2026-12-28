"""Bedrock request shape, safe failure and provider metadata."""

import io
import json

import pytest
from botocore.exceptions import ClientError

from emma_core.services import ai_gateway
from emma_core.services import ai_compliance


@pytest.mark.parametrize("facility,expected", [(None, False), ("real-facility", False), ("synthetic-facility", True)])
def test_external_models_are_limited_to_approved_synthetic_facilities(monkeypatch, facility, expected):
    monkeypatch.setattr(ai_gateway.settings, "bedrock_enabled", True)
    monkeypatch.setattr(ai_gateway.settings, "ai_synthetic_facility_ids", "synthetic-facility")
    providers = ai_gateway.default_gateway(facility_id=facility).providers
    assert any(p.is_model for p in providers) == expected


class Runtime:
    def __init__(self, stop="end_turn"):
        self.calls = []
        self.stop = stop

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "output": {"message": {"content": [{"text": '{"answer":"ok"}'}]}},
            "stopReason": self.stop,
            "usage": {"inputTokens": 90, "outputTokens": 12},
            "ResponseMetadata": {"RequestId": "synthetic-request"},
        }


def test_grok_uses_the_configured_profile_and_bounded_output():
    runtime = Runtime()
    provider = ai_gateway.BedrockProvider(region="ap-southeast-1", client=runtime)
    result = ai_gateway.Gateway([provider], max_tokens=400).complete(
        system="Use only evidence", prompt="STAFF_1 eligible=true"
    )
    call = runtime.calls[0]
    assert call["modelId"] == "global.xai.grok-4.7"
    assert call["inferenceConfig"] == {"maxTokens": 400, "temperature": 0}
    assert result.metrics["request_id"] == "synthetic-request"
    assert result.metrics["input_tokens"] == 90
    assert result.from_model


def test_an_incomplete_or_blocked_answer_falls_back_safely():
    stop = "max_tokens"
    provider = ai_gateway.BedrockProvider(region="ap-southeast-1", client=Runtime(stop))
    result = ai_gateway.Gateway(
        [provider, ai_gateway.OfflineProvider()], attempts=1
    ).complete(system="s", prompt="STAFF_1 compliance_ok=true")
    assert not result.from_model
    assert result.provider == "offline"
    assert result.degraded


@pytest.mark.parametrize("model", ["global.moonshotai.kimi-k3.1", "global.moonshotai.kimi-k3"])
@pytest.mark.parametrize("finish", ["stop", "length", "content_filter", "ThrottlingException"])
def test_kimi_uses_bounded_non_reasoning_requests_and_rejects_incomplete_output(model, finish):
    class KimiRuntime:
        def invoke_model(self, **kwargs):
            self.request = kwargs
            if finish == "ThrottlingException":
                raise ClientError({"Error": {"Code": finish, "Message": "sensitive provider detail"}}, "InvokeModel")
            return {
                "body": io.BytesIO(json.dumps({
                    "choices": [{"finish_reason": finish, "message": {"content": '{"answer":"ok"}'}}],
                    "usage": {"prompt_tokens": 90, "completion_tokens": 12},
                }).encode()),
                "ResponseMetadata": {"RequestId": "synthetic-kimi-request"},
            }

    runtime = KimiRuntime()
    provider = ai_gateway.BedrockProvider(
        region="ap-southeast-1", model=model, client=runtime
    )
    result = ai_gateway.Gateway([provider, ai_gateway.OfflineProvider()], attempts=1, max_tokens=400).complete(
        system="Use only evidence", prompt="STAFF_1 eligible=true"
    )
    assert runtime.request["modelId"] == model
    request = json.loads(runtime.request["body"])
    assert request["max_tokens"] == 800  # Kimi floor, gateway asked for 400
    assert request["reasoning_effort"] == "none"
    assert "temperature" not in request
    assert result.from_model == (finish == "stop")
    assert result.degraded == (finish != "stop")
    if finish == "stop":
        assert result.metrics["api"] == "invoke_model"
        assert result.metrics["output_tokens"] == 12
    if finish == "ThrottlingException":
        assert "ThrottlingException" in result.failures[0]
        assert "sensitive provider detail" not in result.failures[0]


def test_kimi_roster_check_sends_only_totals_and_preserves_the_verdict(monkeypatch):
    model = "global.moonshotai.kimi-k3.1"
    calls = []
    violations = [{"severity": "hard", "staff_id": "private-id", "message": "private note"}] * 90
    monkeypatch.setattr(ai_compliance.validation_svc, "validate_roster",
                        lambda *args, **kwargs: {
                            "violations": violations, "naac_review": {"recovery_count": 2},
                            "pending_recovery": [{"staff_id": "private-id"}],
                        })
    monkeypatch.setattr(ai_gateway.settings, "ai_synthetic_facility_ids", "synthetic")
    monkeypatch.setattr(ai_gateway.settings, "bedrock_enabled", True)
    monkeypatch.setattr(ai_gateway.settings, "bedrock_model_id", model)
    monkeypatch.setattr(ai_gateway.settings, "bedrock_region", "ap-southeast-1")

    class Runtime:
        def invoke_model(self, **kwargs):
            calls.append(json.loads(kwargs["body"])["messages"])
            content = json.dumps({"verdict": "not_compliant", "answer": "有90項違規。"})
            choice = {"finish_reason": "stop", "message": {"content": content}}
            return {"body": io.BytesIO(json.dumps({"choices": [choice]}).encode())}

    monkeypatch.setattr("boto3.client", lambda *args, **kwargs: Runtime())
    def ask(facility, explain=True):
        return ai_compliance.ask(None, facility, "更表 private question", explain=explain,
                                 roster_version_id="private-version")

    assert not ask("real").explained
    assert not ask("synthetic", explain=False).explained
    assert calls == []
    result = ask("synthetic")
    assert result.explained and result.metrics["model_id"] == model
    assert result.verdict == "not_compliant" and result.facts["violations"] == violations
    assert result.facts["naac_review"] == {"recovery_count": 2}
    assert "pending_recovery" not in result.facts
    assert len(calls) == 1 and "private" not in str(calls[0])
    assert "Traditional Chinese" in calls[0][0]["content"]
    prompt = json.loads(calls[0][1]["content"])
    assert prompt["verdict"] == "not_compliant"
    assert prompt["evidence"] == {"hard_count": 90, "soft_count": 0}


class _FallbackRuntime:
    """Grok converse fails as configured; Kimi invoke_model answers."""

    def __init__(self, primary_error, kimi_message=None):
        self.primary_error = primary_error
        self.kimi_message = kimi_message or {"content": '{"answer":"kimi"}'}
        self.converse_calls = []
        self.invoke_calls = []

    def converse(self, **kwargs):
        self.converse_calls.append(kwargs)
        raise self.primary_error

    def invoke_model(self, **kwargs):
        self.invoke_calls.append(kwargs)
        return {
            "body": io.BytesIO(json.dumps({
                "choices": [{"finish_reason": "stop", "message": self.kimi_message}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20},
            }).encode()),
            "ResponseMetadata": {"RequestId": "synthetic-fallback-request"},
        }


def _client_error(code, status):
    return ClientError(
        {"Error": {"Code": code, "Message": "sensitive provider detail"},
         "ResponseMetadata": {"HTTPStatusCode": status}}, "Converse")


@pytest.mark.parametrize("error", [
    _client_error("ValidationException", 400),
    _client_error("InternalServerException", 500),
    _client_error("ServiceUnavailableException", 503),
    TimeoutError("read timed out"),
])
def test_primary_failure_falls_back_to_kimi_with_safe_params(error):
    runtime = _FallbackRuntime(error)
    provider = ai_gateway.BedrockProvider(region="ap-southeast-1", client=runtime)
    result = ai_gateway.Gateway([provider], attempts=1, max_tokens=400).complete(
        system="Use only evidence", prompt="STAFF_1 eligible=true")
    assert result.from_model and not result.degraded
    assert json.loads(result.text) == {"answer": "kimi"}
    assert len(runtime.converse_calls) == 1
    assert runtime.converse_calls[0]["modelId"] == "global.xai.grok-4.7"
    assert len(runtime.invoke_calls) == 1
    assert runtime.invoke_calls[0]["modelId"] == "global.moonshotai.kimi-k3.1"
    request = json.loads(runtime.invoke_calls[0]["body"])
    assert "temperature" not in request
    assert request["max_tokens"] >= 800
    assert result.metrics["fallback_used"] is True
    assert result.metrics["primary_model_id"] == "global.xai.grok-4.7"
    assert result.metrics["model_id"] == "global.moonshotai.kimi-k3.1"
    assert "sensitive provider detail" not in str(result.metrics)


@pytest.mark.parametrize("message", [
    {"content": [{"reasoningContent": {"reasoningText": {"text": "thinking"}},
                  "text": '{"answer":"blocks"}'}]},
    {"reasoningContent": {"text": '{"answer":"reasoning-only"}'}},
    {"content": [], "reasoning_content": '{"answer":"snake"}'},
])
def test_kimi_fallback_parses_reasoning_and_text_shapes(message):
    runtime = _FallbackRuntime(_client_error("ValidationException", 400), message)
    provider = ai_gateway.BedrockProvider(region="ap-southeast-1", client=runtime)
    text = provider.complete(system="s", prompt="STAFF_1 eligible=true", max_tokens=400)
    assert json.loads(text)["answer"] in {"blocks", "reasoning-only", "snake"}


def test_auth_failure_does_not_fall_back():
    runtime = _FallbackRuntime(_client_error("AccessDeniedException", 403))
    provider = ai_gateway.BedrockProvider(region="ap-southeast-1", client=runtime)
    result = ai_gateway.Gateway(
        [provider, ai_gateway.OfflineProvider()], attempts=1).complete(
        system="s", prompt="STAFF_1 eligible=true")
    assert runtime.invoke_calls == []
    assert result.provider == "offline" and result.degraded
    assert "AccessDeniedException" in result.failures[0]


def test_fallback_can_be_disabled_and_defaults_to_kimi(monkeypatch):
    assert ai_gateway.settings.bedrock_fallback_model_id == "global.moonshotai.kimi-k3.1"
    runtime = _FallbackRuntime(_client_error("InternalServerException", 500))
    provider = ai_gateway.BedrockProvider(
        region="ap-southeast-1", fallback_model="", client=runtime)
    with pytest.raises(ai_gateway.ProviderError):
        provider.complete(system="s", prompt="STAFF_1 eligible=true", max_tokens=400)
    assert runtime.invoke_calls == []
