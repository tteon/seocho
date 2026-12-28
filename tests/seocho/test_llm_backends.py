from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace

import pytest

from seocho.store.llm import (
    KimiBackend,
    VLLMBackend,
    create_embedding_backend,
    create_llm_backend,
)
from seocho.tracing import disable_tracing


class _FakeChatCompletions:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
            model=kwargs["model"],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=2, total_tokens=3),
        )


class _FakeEmbeddings:
    def __init__(self):
        self.calls = []

    def create(self, *, model, input):
        self.calls.append(len(input))
        return SimpleNamespace(
            data=[
                SimpleNamespace(index=index, embedding=[float(index + 1), 0.0])
                for index, _ in enumerate(input)
            ]
        )


class _FakeOpenAIClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.chat = SimpleNamespace(completions=_FakeChatCompletions())
        self.embeddings = _FakeEmbeddings()


@pytest.fixture
def fake_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    module = ModuleType("openai")
    module.OpenAI = _FakeOpenAIClient
    module.AsyncOpenAI = _FakeOpenAIClient
    monkeypatch.setitem(sys.modules, "openai", module)


@pytest.fixture(autouse=True)
def reset_tracing_state() -> None:
    disable_tracing()
    yield
    disable_tracing()


@pytest.mark.parametrize(
    ("provider", "env_name", "base_url", "model"),
    [
        ("deepseek", "DEEPSEEK_API_KEY", "https://api.deepseek.com", "deepseek-chat"),
        ("kimi", "MOONSHOT_API_KEY", "https://api.moonshot.ai/v1", "kimi-k2.5"),
        ("grok", "XAI_API_KEY", "https://api.x.ai/v1", "grok-4.20-reasoning"),
        (
            "qwen",
            "DASHSCOPE_API_KEY",
            "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            "qwen-plus",
        ),
        (
            "zai",
            "ZAI_API_KEY",
            "https://api.z.ai/api/paas/v4/",
            "glm-5.1",
        ),
    ],
)
def test_provider_presets_resolve_openai_compatible_defaults(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    env_name: str,
    base_url: str,
    model: str,
) -> None:
    monkeypatch.setenv(env_name, "secret-token")

    backend = create_llm_backend(provider=provider)

    assert backend.provider == provider
    assert backend.model == model
    assert backend._base_url == base_url
    assert backend._api_key_env == env_name


def test_grok_provider_accepts_legacy_grok_api_key_alias(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setenv("GROK_API_KEY", "grok-secret")

    backend = create_llm_backend(provider="grok")

    assert backend.provider == "grok"
    assert backend._api_key == "grok-secret"
    assert backend._api_key_env == "XAI_API_KEY"


def test_openai_embedding_backend_uses_default_embedding_model(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")

    backend = create_embedding_backend(provider="openai")
    vectors = backend.embed(["alpha", "beta"])

    assert backend.model == "text-embedding-3-small"
    assert vectors == [[1.0, 0.0], [2.0, 0.0]]


def test_openai_embedding_backend_batches_large_inputs(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")

    backend = create_embedding_backend(provider="openai")
    n = 2048 * 2 + 5
    vectors = backend.embed([f"t{i}" for i in range(n)])

    # Nothing dropped, and the request is split into provider-safe sub-batches
    # instead of one oversized call that would 400.
    assert len(vectors) == n
    assert backend._client.embeddings.calls == [2048, 2048, 5]
    assert max(backend._client.embeddings.calls) <= 2048


def test_non_embedding_provider_requires_explicit_embedding_model(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret")

    with pytest.raises(ValueError, match="default embedding model"):
        create_embedding_backend(provider="deepseek")


def test_agents_sdk_helpers_build_model_provider_and_run_config(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agents_module = ModuleType("agents")

    class FakeRunConfig:
        def __init__(self, *, model):
            self.model = model

    agents_module.RunConfig = FakeRunConfig
    monkeypatch.setitem(sys.modules, "agents", agents_module)

    chat_module = ModuleType("agents.models.openai_chatcompletions")

    class FakeAgentsModel:
        def __init__(self, *, model, openai_client):
            self.model = model
            self.openai_client = openai_client

    chat_module.OpenAIChatCompletionsModel = FakeAgentsModel
    monkeypatch.setitem(sys.modules, "agents.models.openai_chatcompletions", chat_module)

    provider_module = ModuleType("agents.models.openai_provider")

    class FakeProvider:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    provider_module.OpenAIProvider = FakeProvider
    monkeypatch.setitem(sys.modules, "agents.models.openai_provider", provider_module)

    monkeypatch.setenv("MOONSHOT_API_KEY", "kimi-secret")
    backend = KimiBackend()

    sdk_model = backend.to_agents_sdk_model()
    sdk_provider = backend.to_agents_provider(use_responses=False)
    run_config = backend.to_agents_run_config()

    assert sdk_model.model == "kimi-k2.5"
    assert sdk_provider.kwargs["base_url"] == "https://api.moonshot.ai/v1"
    assert sdk_provider.kwargs["use_responses"] is False
    assert run_config.model.model == "kimi-k2.5"


def test_openai_clients_are_never_wrapped_by_a_third_party_tracer(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The client handed to callers must be the OpenAI client, unwrapped.

    Until ADR-0172 the backend wrapped it in Opik's `track_openai` whenever the
    opik tracing backend was on, which quietly routed every prompt and
    completion to a third party. Opik is gone; this pins the general rule that
    replaced it, so a future integration cannot reintroduce silent wrapping
    without failing here.
    """
    import openai as openai_module

    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
    backend = create_llm_backend(provider="openai", model="gpt-4o-mini")

    assert type(backend._client) is openai_module.OpenAI
    assert type(backend._async_client) is openai_module.AsyncOpenAI


def test_openai_reasoning_model_uses_max_completion_tokens(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
    backend = create_llm_backend(provider="openai", model="o4-mini")

    response = backend.complete(
        system="Reply exactly ok.",
        user="ok",
        temperature=0.0,
        max_tokens=12,
    )

    call = backend._client.chat.completions.calls[0]
    assert response.text == "ok"
    assert call["max_completion_tokens"] == 12
    assert "max_tokens" not in call
    assert "temperature" not in call


def test_non_openai_reasoning_provider_keeps_openai_compatible_token_parameter(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret")
    backend = create_llm_backend(provider="deepseek", model="deepseek-reasoner")

    backend.complete(
        system="Reply exactly ok.",
        user="ok",
        temperature=0.25,
        max_tokens=12,
    )

    call = backend._client.chat.completions.calls[0]
    assert call["max_tokens"] == 12
    assert call["temperature"] == 0.25
    assert "max_completion_tokens" not in call


def test_deepseek_non_reasoning_request_disables_thinking_mode(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret")
    backend = create_llm_backend(provider="deepseek", model="deepseek-v4-flash")

    backend.complete(
        system="Return valid json.",
        user="ok",
        temperature=0.0,
        response_format={"type": "json_object"},
        reasoning_mode=False,
        task_hint="intent_classification",
    )

    call = backend._client.chat.completions.calls[0]
    assert call["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in call
    assert call["temperature"] == 0.0


def test_deepseek_reasoning_request_enables_thinking_and_effort(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret")
    backend = create_llm_backend(provider="deepseek", model="deepseek-v4-pro")

    backend.complete(
        system="Return valid json.",
        user="ok",
        temperature=0.0,
        response_format={"type": "json_object"},
        reasoning_mode=True,
        task_hint="graph_cot",
    )

    call = backend._client.chat.completions.calls[0]
    assert call["extra_body"] == {"thinking": {"type": "enabled"}}
    assert call["reasoning_effort"] == "max"
    assert "temperature" not in call


def test_kimi_non_reasoning_request_uses_instant_mode_override(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MOONSHOT_API_KEY", "kimi-secret")
    backend = create_llm_backend(provider="kimi", model="kimi-k2.5")

    backend.complete(
        system="Return valid json.",
        user="ok",
        temperature=0.0,
        response_format={"type": "json_object"},
        reasoning_mode=False,
        task_hint="json_extraction",
    )

    call = backend._client.chat.completions.calls[0]
    assert call["extra_body"] == {"thinking": {"type": "disabled"}}
    assert call["temperature"] == 0.6


def test_provider_retry_strips_reasoning_overrides_after_payload_rejection(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FallbackChatCompletions:
        def __init__(self) -> None:
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            if "reasoning_effort" in kwargs or "extra_body" in kwargs:
                raise RuntimeError("unsupported provider override")
            if "response_format" in kwargs:
                raise RuntimeError("unsupported response format")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))],
                model=kwargs["model"],
                usage=SimpleNamespace(prompt_tokens=1, completion_tokens=2, total_tokens=3),
            )

    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret")
    backend = create_llm_backend(provider="deepseek", model="deepseek-v4-pro")
    backend._client.chat.completions = _FallbackChatCompletions()

    response = backend.complete(
        system="Return valid json.",
        user="ok",
        temperature=0.0,
        response_format={"type": "json_object"},
        reasoning_mode=True,
        task_hint="graph_cot",
    )

    calls = backend._client.chat.completions.calls
    assert response.json() == {"ok": True}
    assert len(calls) == 4
    assert calls[0]["response_format"] == {"type": "json_object"}
    assert calls[0]["extra_body"] == {"thinking": {"type": "enabled"}}
    assert calls[0]["reasoning_effort"] == "max"
    assert calls[-1].get("response_format") is None
    assert "extra_body" not in calls[-1]
    assert "reasoning_effort" not in calls[-1]
    assert calls[-1]["messages"][0]["content"].endswith("Return ONLY valid JSON.")


# ---------------------------------------------------------------------------
# Z.AI global provider (Zhipu AI international platform)
# ---------------------------------------------------------------------------


def test_zai_complete_round_trip_against_mocked_endpoint(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Z.AI global endpoint returns a valid response through the
    OpenAI-compatible backend without special-casing."""
    monkeypatch.setenv("ZAI_API_KEY", "zai-secret")

    backend = create_llm_backend(provider="zai")
    response = backend.complete(
        system="reply ok",
        user="ok",
        temperature=0.0,
        max_tokens=8,
    )

    assert response.text == "ok"
    assert backend.provider == "zai"
    assert backend.model == "glm-5.1"
    call = backend._client.chat.completions.calls[0]
    assert call["model"] == "glm-5.1"


def test_zai_explicit_model_overrides_default(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Callers can pass a specific GLM model name (e.g. glm-4.7) to
    override the default glm-5.1."""
    monkeypatch.setenv("ZAI_API_KEY", "zai-secret")

    backend = create_llm_backend(provider="zai", model="glm-4.7")

    assert backend.model == "glm-4.7"


# ---------------------------------------------------------------------------
# ADR-0098: vLLM on-prem profile (V1 preset + V2 factory + V5 smoke)
# ---------------------------------------------------------------------------


def test_mara_provider_preset_resolves_cloud_defaults(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MARA preset resolves the cloud base_url, MiniMax-M2.7 default model,
    and MARA_API_KEY env var."""
    monkeypatch.setenv("MARA_API_KEY", "mara-secret")

    backend = create_llm_backend(provider="mara")

    assert backend.provider == "mara"
    assert backend.model == "MiniMax-M2.7"
    assert backend._base_url == "https://api.cloud.mara.com/v1"
    assert backend._api_key_env == "MARA_API_KEY"
    assert backend._api_key == "mara-secret"


def test_mara_provider_seocho_local_style_resolves(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seocho.local(llm="mara/MiniMax-M2.5") split → factory round trip."""
    monkeypatch.setenv("MARA_API_KEY", "mara-secret")

    provider, model = "mara/MiniMax-M2.5".split("/", 1)
    backend = create_llm_backend(provider=provider, model=model)

    assert backend.provider == "mara"
    assert backend.model == "MiniMax-M2.5"


def test_kimi_cache_key_flows_through_restricted_provider_options(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MOONSHOT_API_KEY", "kimi-secret")
    backend = create_llm_backend(provider="kimi", model="kimi-k2.6")

    backend.complete(
        system="stable ontology prefix",
        user="variable question",
        provider_options={"prompt_cache_key": "workspace-session-7"},
    )

    call = backend._client.chat.completions.calls[0]
    assert call["extra_body"] == {"prompt_cache_key": "workspace-session-7"}


def test_provider_options_reject_unknown_transport_fields(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MARA_API_KEY", "mara-secret")
    backend = create_llm_backend(provider="mara")

    with pytest.raises(ValueError, match="Unsupported provider options"):
        backend.complete(
            system="system",
            user="user",
            provider_options={"unsafe_arbitrary_field": "value"},
        )


def test_vllm_provider_preset_resolves_localhost_default(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V1: vllm preset has localhost:8000/v1 base_url and the
    SEOCHO_VLLM_API_KEY env var."""
    monkeypatch.delenv("SEOCHO_VLLM_API_KEY", raising=False)
    monkeypatch.delenv("VLLM_API_KEY", raising=False)

    backend = create_llm_backend(provider="vllm", model="Qwen2.5-7B-Instruct")

    assert backend.provider == "vllm"
    assert backend.model == "Qwen2.5-7B-Instruct"
    assert backend._base_url == "http://localhost:8000/v1"
    assert backend._api_key_env == "SEOCHO_VLLM_API_KEY"


def test_vllm_falls_back_to_empty_api_key_when_unset(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V1: vLLM runs unauthenticated by default; backend passes the
    documented "EMPTY" sentinel so the OpenAI client doesn't refuse the
    request when no key is configured."""
    monkeypatch.delenv("SEOCHO_VLLM_API_KEY", raising=False)
    monkeypatch.delenv("VLLM_API_KEY", raising=False)

    backend = create_llm_backend(provider="vllm", model="Qwen2.5-7B-Instruct")

    assert backend._api_key == "EMPTY"
    assert backend._client.kwargs["api_key"] == "EMPTY"


def test_vllm_env_var_overrides_default(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V1: an explicit env-var key wins over the EMPTY default."""
    monkeypatch.setenv("SEOCHO_VLLM_API_KEY", "vllm-token")
    monkeypatch.delenv("VLLM_API_KEY", raising=False)

    backend = create_llm_backend(provider="vllm", model="Qwen2.5-7B-Instruct")

    assert backend._api_key == "vllm-token"


def test_vllm_legacy_env_alias(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V1: VLLM_API_KEY is the legacy alias for SEOCHO_VLLM_API_KEY."""
    monkeypatch.delenv("SEOCHO_VLLM_API_KEY", raising=False)
    monkeypatch.setenv("VLLM_API_KEY", "legacy-vllm-token")

    backend = create_llm_backend(provider="vllm", model="Qwen2.5-7B-Instruct")

    assert backend._api_key == "legacy-vllm-token"


def test_vllm_factory_requires_explicit_model(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V2: vllm provider has no sensible default_model — the factory
    raises if the caller doesn't pass one."""
    monkeypatch.delenv("SEOCHO_VLLM_API_KEY", raising=False)
    monkeypatch.delenv("VLLM_API_KEY", raising=False)

    with pytest.raises(ValueError, match="requires an explicit model"):
        create_llm_backend(provider="vllm")


def test_vllm_explicit_base_url_overrides_localhost_default(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V2: callers can point at any vLLM HTTP endpoint by passing
    base_url through the factory."""
    monkeypatch.delenv("SEOCHO_VLLM_API_KEY", raising=False)
    monkeypatch.delenv("VLLM_API_KEY", raising=False)

    backend = create_llm_backend(
        provider="vllm",
        model="Qwen2.5-7B-Instruct",
        base_url="https://vllm.internal.example:8443/v1",
    )

    assert backend._base_url == "https://vllm.internal.example:8443/v1"


def test_vllm_seocho_local_style_provider_slash_model_resolves(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V5 smoke: the ``Seocho.local(llm="vllm/<model>")`` codepath in
    seocho/client.py:370 splits on '/' and forwards provider+model to
    create_llm_backend. Verify the round-trip resolves to a working
    backend."""
    monkeypatch.delenv("SEOCHO_VLLM_API_KEY", raising=False)
    monkeypatch.delenv("VLLM_API_KEY", raising=False)

    llm_str = "vllm/Qwen2.5-7B-Instruct"
    provider, model = llm_str.split("/", 1)
    backend = create_llm_backend(provider=provider, model=model)

    assert backend.provider == "vllm"
    assert backend.model == "Qwen2.5-7B-Instruct"


def test_vllm_complete_round_trip_against_mocked_endpoint(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V5 smoke: complete() against the fake OpenAI client returns the
    canned 'ok' response and records the call with the right model."""
    monkeypatch.delenv("SEOCHO_VLLM_API_KEY", raising=False)
    monkeypatch.delenv("VLLM_API_KEY", raising=False)

    backend = create_llm_backend(provider="vllm", model="Qwen2.5-7B-Instruct")
    response = backend.complete(
        system="reply ok",
        user="ok",
        temperature=0.0,
        max_tokens=8,
    )

    assert response.text == "ok"
    call = backend._client.chat.completions.calls[0]
    assert call["model"] == "Qwen2.5-7B-Instruct"


def test_vllm_pipeline_mode_passes_response_format_through(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """response_format must reach vLLM unchanged.

    ADR-0098 translated it into ``extra_body.guided_json``. That field does not
    exist in vLLM 0.27 -- a grep of the installed package returns zero hits, the
    API is ``structured_outputs`` -- and OpenAIBaseModel is
    ``ConfigDict(extra="allow")``, so the unknown key was accepted and dropped
    with only a debug log.

    The translation was an ``elif``, so when it fired ``response_format`` was
    stripped. vLLM maps ``response_format`` natively and correctly via
    ``structured_outputs_from_response_format``. The net effect of the
    translation was therefore to turn working structured output into none at
    all, silently, on the deployment we target.
    """
    backend = create_llm_backend(provider="vllm", model="Qwen2.5-7B-Instruct")
    backend.complete(
        system="reply json",
        user="ok",
        response_format={"type": "json_object"},
        mode="pipeline",
    )

    call = backend._client.chat.completions.calls[0]
    assert call["response_format"] == {"type": "json_object"}
    assert "guided_json" not in (call.get("extra_body") or {})


def test_vllm_pipeline_mode_passes_json_schema_through(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The schema must arrive intact, at the level vLLM expects.

    The translator also unwrapped one level too few: it took
    ``response_format["json_schema"]``, which is ``{"name": ..., "schema": ...}``
    -- a JSON Schema with no ``type`` and no ``properties``, matching any JSON.
    vLLM unwraps to ``json_schema.json_schema`` itself, so passing the whole
    response_format through is both simpler and correct.
    """
    schema = {
        "type": "json_schema",
        "json_schema": {
            "name": "output",
            "schema": {"type": "object", "properties": {"a": {"type": "string"}}},
        },
    }
    backend = create_llm_backend(provider="vllm", model="Qwen2.5-7B-Instruct")
    backend.complete(system="s", user="u", response_format=schema, mode="pipeline")

    call = backend._client.chat.completions.calls[0]
    assert call["response_format"] == schema
    assert "extra_body" not in call or not (call.get("extra_body") or {})


def test_json_safety_nets_stay_armed_on_vllm(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three retries key off response_format being present in the request.

    ``_maybe_boost_json_budget`` returns early without it, and the
    "Return ONLY valid JSON" prompt variant is skipped. Stripping
    response_format disabled both -- so on self-hosted vLLM the runaway
    thinking-in-content failure they were written for was the default, with
    every mitigation off.
    """
    backend = create_llm_backend(provider="vllm", model="Qwen2.5-7B-Instruct")
    backend.complete(
        system="s", user="u",
        response_format={"type": "json_object"}, mode="pipeline",
    )

    call = backend._client.chat.completions.calls[0]
    assert "response_format" in call, (
        "the JSON budget-boost and prompt-variant retries both gate on this key"
    )


def test_pipeline_mode_is_noop_on_non_vllm_provider(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V3: ``mode='pipeline'`` is a no-op on providers without
    guided-decoding support (openai, deepseek, kimi, grok, qwen).
    response_format passes through unchanged."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret")

    backend = create_llm_backend(provider="deepseek", model="deepseek-chat")
    backend.complete(
        system="reply json",
        user="ok",
        response_format={"type": "json_object"},
        mode="pipeline",
    )

    call = backend._client.chat.completions.calls[0]
    assert call["response_format"] == {"type": "json_object"}
    assert "extra_body" not in call or "guided_json" not in (call.get("extra_body") or {})


def test_vllm_agents_sdk_path_preserves_tool_calls_without_json_forcing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V4: when the agent flow calls vLLM via the OpenAI-compatible chat
    completions endpoint, tool_calls in the response must propagate
    unchanged. Our backend must not inject ``response_format`` or
    ``extra_body.guided_*`` into the request path that the Agents SDK
    drives — those would force JSON shape and corrupt tool-call output.

    The test exercises both layers:
      1. ``to_agents_sdk_model()`` binds the OpenAIChatCompletionsModel
         to the same async client we'd use for pipeline calls. This is
         the contract that lets vLLM serve tool calls natively.
      2. Calling the underlying client with a tools= request returns
         the canned tool_call choice unchanged — no JSON-shape munging
         on the way through.
    """
    # Fake OpenAI client that returns a tool_calls response when invoked
    # with a tools= argument.
    class _ToolCallChatCompletions:
        def __init__(self):
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            if kwargs.get("tools"):
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content=None,
                                tool_calls=[
                                    SimpleNamespace(
                                        id="call_1",
                                        type="function",
                                        function=SimpleNamespace(
                                            name="lookup_entity",
                                            arguments='{"name":"Apple"}',
                                        ),
                                    )
                                ],
                            )
                        )
                    ],
                    model=kwargs["model"],
                    usage=SimpleNamespace(
                        prompt_tokens=1, completion_tokens=2, total_tokens=3
                    ),
                )
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(message=SimpleNamespace(content="plain"))
                ],
                model=kwargs["model"],
                usage=SimpleNamespace(
                    prompt_tokens=1, completion_tokens=2, total_tokens=3
                ),
            )

    class _ToolCallOpenAIClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.chat = SimpleNamespace(completions=_ToolCallChatCompletions())
            self.embeddings = _FakeEmbeddings()

    module = ModuleType("openai")
    module.OpenAI = _ToolCallOpenAIClient
    module.AsyncOpenAI = _ToolCallOpenAIClient
    monkeypatch.setitem(sys.modules, "openai", module)

    # Stub the agents SDK so to_agents_sdk_model() can bind.
    agents_module = ModuleType("agents")

    class FakeRunConfig:
        def __init__(self, *, model):
            self.model = model

    agents_module.RunConfig = FakeRunConfig
    monkeypatch.setitem(sys.modules, "agents", agents_module)

    chat_module = ModuleType("agents.models.openai_chatcompletions")

    class FakeAgentsModel:
        def __init__(self, *, model, openai_client):
            self.model = model
            self.openai_client = openai_client

    chat_module.OpenAIChatCompletionsModel = FakeAgentsModel
    monkeypatch.setitem(sys.modules, "agents.models.openai_chatcompletions", chat_module)

    provider_module = ModuleType("agents.models.openai_provider")

    class FakeProvider:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    provider_module.OpenAIProvider = FakeProvider
    monkeypatch.setitem(sys.modules, "agents.models.openai_provider", provider_module)

    monkeypatch.delenv("SEOCHO_VLLM_API_KEY", raising=False)
    monkeypatch.delenv("VLLM_API_KEY", raising=False)

    backend = VLLMBackend(model="Qwen2.5-7B-Instruct")
    sdk_model = backend.to_agents_sdk_model()

    # Layer 1 contract: the SDK model wraps the same async client that
    # we'd use for direct pipeline calls. This is how vLLM's tool-call
    # responses reach Runner.run unchanged.
    assert sdk_model.openai_client is backend._async_client

    # Layer 2 contract: the underlying client returns tool_calls when
    # given a tools= request, and no guided_json/response_format was
    # injected by our wiring on the way in.
    response = backend._client.chat.completions.create(
        model="Qwen2.5-7B-Instruct",
        messages=[{"role": "user", "content": "find Apple"}],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "lookup_entity",
                    "description": "Lookup entity by name",
                    "parameters": {"type": "object"},
                },
            }
        ],
    )
    call = backend._client.chat.completions.calls[0]
    assert "response_format" not in call
    assert "extra_body" not in call
    tool_calls = response.choices[0].message.tool_calls
    assert tool_calls is not None
    assert tool_calls[0].function.name == "lookup_entity"


def test_vllm_to_agents_sdk_model_binding(
    fake_openai: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V5 smoke: to_agents_sdk_model() binds the vLLM backend to the
    Agents SDK chat-completions adapter without complaint."""
    agents_module = ModuleType("agents")

    class FakeRunConfig:
        def __init__(self, *, model):
            self.model = model

    agents_module.RunConfig = FakeRunConfig
    monkeypatch.setitem(sys.modules, "agents", agents_module)

    chat_module = ModuleType("agents.models.openai_chatcompletions")

    class FakeAgentsModel:
        def __init__(self, *, model, openai_client):
            self.model = model
            self.openai_client = openai_client

    chat_module.OpenAIChatCompletionsModel = FakeAgentsModel
    monkeypatch.setitem(sys.modules, "agents.models.openai_chatcompletions", chat_module)

    provider_module = ModuleType("agents.models.openai_provider")

    class FakeProvider:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    provider_module.OpenAIProvider = FakeProvider
    monkeypatch.setitem(sys.modules, "agents.models.openai_provider", provider_module)

    monkeypatch.delenv("SEOCHO_VLLM_API_KEY", raising=False)
    monkeypatch.delenv("VLLM_API_KEY", raising=False)

    backend = VLLMBackend(model="Qwen2.5-7B-Instruct")
    sdk_model = backend.to_agents_sdk_model()
    sdk_provider = backend.to_agents_provider(use_responses=False)
    run_config = backend.to_agents_run_config()

    assert sdk_model.model == "Qwen2.5-7B-Instruct"
    assert sdk_provider.kwargs["base_url"] == "http://localhost:8000/v1"
    assert sdk_provider.kwargs["use_responses"] is False
    assert run_config.model.model == "Qwen2.5-7B-Instruct"


def test_build_response_falls_back_to_provider_reasoning_fields():
    """seocho-ub5: MARA MiniMax-M2.7 emits `reasoning` (not
    `reasoning_content`) and may leave `content` empty; empty content must
    not reach json.loads as ''."""
    from types import SimpleNamespace

    from seocho.store.llm import OpenAICompatibleBackend

    def _resp(message):
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)], usage=None, model="m"
        )

    # kimi-style reasoning_content still works
    kimi = SimpleNamespace(content="", reasoning_content='{"a": 1}')
    assert OpenAICompatibleBackend._build_response(_resp(kimi)).json() == {"a": 1}

    # mara/M2.7-style `reasoning` attribute
    mara = SimpleNamespace(content="", reasoning='{"b": 2}')
    assert OpenAICompatibleBackend._build_response(_resp(mara)).json() == {"b": 2}

    # SDK models park unknown fields in model_extra
    extra = SimpleNamespace(content="", model_extra={"reasoning": '{"c": 3}'})
    assert OpenAICompatibleBackend._build_response(_resp(extra)).json() == {"c": 3}

    # content wins when present
    both = SimpleNamespace(content='{"d": 4}', reasoning='{"ignored": 0}')
    assert OpenAICompatibleBackend._build_response(_resp(both)).json() == {"d": 4}


def test_task_hint_json_extraction_gets_default_max_tokens():
    """seocho-ub5: structured-output task hints must carry an explicit
    token budget so reasoning models don't truncate mid-thinking."""
    from seocho.store.llm import complete_with_task_hints

    captured = {}

    class FakeLLM:
        def complete(self, **kwargs):
            captured.update(kwargs)
            return object()

    complete_with_task_hints(
        FakeLLM(), system="s", user="u", task_hint="json_extraction"
    )
    assert captured["max_tokens"] == 8192

    captured.clear()
    complete_with_task_hints(
        FakeLLM(), system="s", user="u",
        task_hint="json_extraction", max_tokens=1234,
    )
    assert captured["max_tokens"] == 1234  # explicit caller value wins

    captured.clear()
    complete_with_task_hints(
        FakeLLM(), system="s", user="u", task_hint="answer_synthesis"
    )
    assert "max_tokens" not in captured  # non-structured hints unchanged


def test_json_truncation_400_boosts_budget_before_stripping_response_format(monkeypatch):
    """seocho-ub5: a provider 'JSON truncated by token limit' 400 must retry
    the SAME shape with a doubled budget, not fall straight to the variant
    that strips response_format (which yields runaway non-JSON prose)."""
    from types import SimpleNamespace

    from seocho.store.llm import OpenAICompatibleBackend

    backend = OpenAICompatibleBackend(provider="mara", model="MiniMax-M2.7", api_key="k")

    calls = []

    def fake_create(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise RuntimeError(
                "Error code: 400 - Model did not output valid JSON. The output "
                "was truncated before a complete JSON object could be generated"
            )
        msg = SimpleNamespace(content='{"nodes": []}')
        return SimpleNamespace(
            choices=[SimpleNamespace(message=msg, finish_reason="stop")],
            usage=None, model="MiniMax-M2.7",
        )

    backend._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )

    result = backend.complete(
        system="s", user="u",
        max_tokens=8192,
        response_format={"type": "json_object"},
        task_hint="json_extraction",
    )
    assert result.json() == {"nodes": []}
    assert len(calls) == 2
    # retry keeps the JSON constraint and doubles the budget
    assert calls[1]["response_format"] == {"type": "json_object"}
    assert calls[1]["max_tokens"] == 16384


def test_non_json_400_still_walks_strip_ladder():
    """Payload-incompatibility errors keep the original strip behavior."""
    from types import SimpleNamespace

    from seocho.store.llm import OpenAICompatibleBackend

    backend = OpenAICompatibleBackend(provider="mara", model="MiniMax-M2.7", api_key="k")

    calls = []

    def fake_create(**kwargs):
        calls.append(kwargs)
        if "response_format" in kwargs:
            raise RuntimeError("Error code: 400 - response_format is not supported")
        msg = SimpleNamespace(content='{"ok": true}')
        return SimpleNamespace(
            choices=[SimpleNamespace(message=msg, finish_reason="stop")],
            usage=None, model="MiniMax-M2.7",
        )

    backend._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )

    result = backend.complete(
        system="s", user="u",
        response_format={"type": "json_object"},
    )
    assert result.json() == {"ok": True}
    assert "response_format" not in calls[-1]


@pytest.mark.parametrize("indices", [[0], [0, 1, 2], [0, 0], [0, 2], [-1, 0], [0, True]])
def test_embedding_indices_must_cover_each_input_once(
    fake_openai: None, monkeypatch: pytest.MonkeyPatch, indices: list[int],
) -> None:
    backend = create_embedding_backend(provider="openai", api_key="fake")
    data = [SimpleNamespace(index=i, embedding=[float(i)]) for i in indices]
    monkeypatch.setattr(backend._client.embeddings, "create", lambda **kw: SimpleNamespace(data=data))

    with pytest.raises(ValueError, match="embedding indices"):
        backend.embed(["a", "b"])


def test_embeddings_reorder_within_each_request(
    fake_openai: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("seocho.store.llm._EMBED_MAX_BATCH", 2)
    backend = create_embedding_backend(provider="openai", api_key="fake")

    def create(*, model: str, input: list[str]) -> SimpleNamespace:
        data = [SimpleNamespace(index=i, embedding=[float(x)]) for i, x in enumerate(input)]
        return SimpleNamespace(data=data[::-1])

    monkeypatch.setattr(backend._client.embeddings, "create", create)
    assert backend.embed(["10", "11", "12", "13", "14"]) == [[10.0], [11.0], [12.0], [13.0], [14.0]]
