from __future__ import annotations

import json

import httpx
import pytest

from lingualive.contracts import TranslationErrorKind, TranslationFailure, TranslationSuccess
from lingualive.translation import (
    AzureRequestContext,
    AzureTranslatorClient,
    endpoint_url,
    parse_retry_after,
    retry_delay_seconds,
)


def client(handler):
    transport = httpx.MockTransport(handler)
    return AzureTranslatorClient(
        AzureRequestContext(endpoint="global", region="westus", key="test-key"), transport=transport
    )


def test_valid_azure_response_and_wire_contract():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["body"] = request.content.decode("utf-8")
        return httpx.Response(
            200, json=[{"translations": [{"text": "Wir werden einen Weg finden.", "to": "de"}]}]
        )

    c = client(handler)
    result = c.translate(
        text="We will find a way.", source_lang="en", target_lang="de", attempt_id="attempt"
    )
    assert isinstance(result, TranslationSuccess)
    assert result.text.startswith("Wir")
    assert seen["url"].startswith("https://api.cognitive.microsofttranslator.com/translate")
    assert "from=en" in seen["url"] and "to=de" in seen["url"]
    assert seen["headers"]["ocp-apim-subscription-key"] == "test-key"
    assert seen["headers"]["ocp-apim-subscription-region"] == "westus"
    assert json.loads(seen["body"]) == [{"Text": "We will find a way."}]
    assert all(set(item) == {"Text"} for item in json.loads(seen["body"]))
    assert "test-key" not in seen["url"]


def test_invalid_json_mismatched_target_and_empty_text_are_not_success():
    c = client(lambda request: httpx.Response(200, content=b"not-json"))
    result = c.translate(text="hello", source_lang="en", target_lang="de")
    assert isinstance(result, TranslationFailure)
    assert result.kind == TranslationErrorKind.INVALID_RESPONSE

    c = client(
        lambda request: httpx.Response(
            200, json=[{"translations": [{"text": "hallo", "to": "en"}]}]
        )
    )
    result = c.translate(text="hello", source_lang="en", target_lang="de")
    assert result.kind == TranslationErrorKind.INVALID_RESPONSE

    c = client(lambda request: httpx.Response(500))
    result = c.translate(text="   ", source_lang="en", target_lang="de")
    assert result.kind == TranslationErrorKind.PERMANENT
    assert result.safe_code == "empty_text"


def test_redirect_quota_auth_and_retry_after_classification():
    c = client(lambda request: httpx.Response(302, headers={"location": "https://evil.example/"}))
    assert (
        c.translate(text="x", source_lang="en", target_lang="de").kind
        == TranslationErrorKind.BLOCKED
    )

    c = client(
        lambda request: httpx.Response(403, json={"error": {"code": "403001", "message": "quota"}})
    )
    result = c.translate(text="x", source_lang="en", target_lang="de")
    assert result.kind == TranslationErrorKind.QUOTA_EXHAUSTED
    assert result.safe_code == "403001"

    c = client(lambda request: httpx.Response(401))
    assert (
        c.translate(text="x", source_lang="en", target_lang="de").kind == TranslationErrorKind.AUTH
    )

    c = client(lambda request: httpx.Response(429, headers={"Retry-After": "17"}))
    result = c.translate(text="x", source_lang="en", target_lang="de")
    assert result.kind == TranslationErrorKind.RATE_LIMITED
    assert result.retry_after_seconds == 17


def test_identity_short_circuits_without_http_call():
    def forbidden(request):  # pragma: no cover - must never be called
        raise AssertionError("identity translation must not use HTTP")

    c = client(forbidden)
    result = c.translate(text="Hallo", source_lang="de", target_lang="de")
    assert isinstance(result, TranslationSuccess)
    assert result.provider == "identity"
    assert result.text == "Hallo"


def test_retry_after_and_bounded_schedule():
    assert parse_retry_after("2") == 2
    assert parse_retry_after("garbage") is None
    assert retry_delay_seconds(1) == 2
    assert retry_delay_seconds(2) == 5
    assert retry_delay_seconds(5) == 300
    assert retry_delay_seconds(6) is None
    assert retry_delay_seconds(1, retry_after=30) == 30


def test_endpoint_allowlist_exact_hosts_and_invalid_endpoint_or_region():
    assert endpoint_url("global") == "https://api.cognitive.microsofttranslator.com/translate"
    assert endpoint_url("eu") == "https://api-eur.cognitive.microsofttranslator.com/translate"
    with pytest.raises(ValueError, match="unsupported Azure endpoint"):
        endpoint_url("evil.example")
    with pytest.raises(ValueError, match="endpoint must be global or eu"):
        AzureTranslatorClient(AzureRequestContext(endpoint="evil", region="westus", key="k"))
    with pytest.raises(ValueError, match="region is missing or invalid"):
        AzureTranslatorClient(AzureRequestContext(endpoint="global", region="bad-region!", key="k"))


def test_httpx_transport_enforces_tls_verification_and_disables_redirects(monkeypatch):
    captured = {}
    real_client = httpx.Client

    def spy_client(*args, **kwargs):
        captured.update(kwargs)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", spy_client)
    c = client(lambda request: httpx.Response(200, json=[]))
    try:
        assert captured["verify"] is True
        assert captured["follow_redirects"] is False
    finally:
        c.close()


def test_error_contracts_never_echo_response_body_content():
    marker = "azure-response-body-marker-9f27c"
    scenarios = [
        httpx.Response(403, json={"error": {"code": "403999", "message": marker}}),
        httpx.Response(500, text=marker),
        httpx.Response(200, text=marker),
        httpx.Response(429, headers={"Retry-After": "1"}, text=marker),
    ]
    for response in scenarios:
        c = client(lambda request, r=response: r)
        try:
            result = c.translate(text="hello", source_lang="en", target_lang="de")
        finally:
            c.close()
        assert isinstance(result, TranslationFailure)
        assert marker not in str(result.safe_code)
        assert marker not in repr(result)
