"""Azure Translator Text v3 client and failure policy."""

from __future__ import annotations

import email.utils
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from .contracts import (
    AZURE_PROVIDER_ID,
    SUPPORTED_LANGUAGES,
    TARGET_LANGUAGES,
    TranslationErrorKind,
    TranslationFailure,
    TranslationSuccess,
)

ENDPOINT_HOSTS = {
    "global": "api.cognitive.microsofttranslator.com",
    "eu": "api-eur.cognitive.microsofttranslator.com",
}
TIMEOUT = httpx.Timeout(connect=3.0, read=8.0, write=3.0, pool=3.0)
RETRY_SCHEDULE_SECONDS = (2.0, 5.0, 15.0, 60.0, 300.0)
MAX_RETRIES_AFTER_INITIAL = 5


@dataclass(frozen=True, slots=True)
class AzureRequestContext:
    endpoint: str
    region: str
    key: str


def endpoint_url(endpoint: str) -> str:
    host = ENDPOINT_HOSTS.get(endpoint)
    if host is None:
        raise ValueError("unsupported Azure endpoint")
    return f"https://{host}/translate"


def validate_endpoint_and_region(endpoint: str, region: str) -> None:
    if endpoint not in ENDPOINT_HOSTS:
        raise ValueError("endpoint must be global or eu")
    if not region or len(region) < 2 or len(region) > 40 or not region.isalnum():
        raise ValueError("region is missing or invalid")


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return max(0.0, float(value))
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return max(0.0, (parsed - (now or datetime.now(UTC))).total_seconds())


def retry_delay_seconds(attempt_count: int, retry_after: float | None = None) -> float | None:
    """Return bounded delay for the next retry, or None for manual retry.

    attempt_count is the number of completed attempts including the initial
    attempt. Retry-After is a provider minimum and is never clamped down.
    """

    if attempt_count > MAX_RETRIES_AFTER_INITIAL:
        return None
    index = max(0, min(attempt_count - 1, len(RETRY_SCHEDULE_SECONDS) - 1))
    delay = RETRY_SCHEDULE_SECONDS[index]
    if retry_after is not None:
        delay = max(delay, retry_after)
    return delay


def _translation_shape_valid(payload: object, target_lang: str) -> str | None:
    if not isinstance(payload, list) or len(payload) != 1:
        return None
    first = payload[0]
    if not isinstance(first, dict):
        return None
    translations = first.get("translations")
    if not isinstance(translations, list) or len(translations) != 1:
        return None
    translation = translations[0]
    if not isinstance(translation, dict):
        return None
    text = translation.get("text")
    to = translation.get("to")
    if not isinstance(text, str) or not text.strip() or to != target_lang:
        return None
    if len(text) > 100_000:
        return None
    return text


class AzureTranslatorClient:
    provider = AZURE_PROVIDER_ID

    def __init__(self, context: AzureRequestContext, transport: httpx.BaseTransport | None = None):
        validate_endpoint_and_region(context.endpoint, context.region)
        self.context = context
        self._client = httpx.Client(
            timeout=TIMEOUT,
            follow_redirects=False,
            verify=True,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def translate(
        self,
        *,
        text: str,
        source_lang: str,
        target_lang: str,
        attempt_id: str | None = None,
    ) -> TranslationSuccess | TranslationFailure:
        if source_lang not in SUPPORTED_LANGUAGES or target_lang not in TARGET_LANGUAGES:
            return TranslationFailure(TranslationErrorKind.PERMANENT, "unsupported_language")
        if not text.strip():
            return TranslationFailure(TranslationErrorKind.PERMANENT, "empty_text")
        if source_lang == target_lang:
            return TranslationSuccess(text=text, target_lang=target_lang, provider="identity")
        url = endpoint_url(self.context.endpoint)
        headers = {
            "Ocp-Apim-Subscription-Key": self.context.key,
            "Ocp-Apim-Subscription-Region": self.context.region,
            "Content-Type": "application/json; charset=utf-8",
            "X-ClientTraceId": attempt_id or str(uuid.uuid4()),
        }
        params = {"api-version": "3.0", "from": source_lang, "to": target_lang}
        try:
            response = self._client.post(url, params=params, headers=headers, json=[{"Text": text}])
        except httpx.TimeoutException:
            return TranslationFailure(TranslationErrorKind.TRANSIENT, "timeout")
        except httpx.TransportError:
            return TranslationFailure(TranslationErrorKind.TRANSIENT, "network_error")
        if response.is_redirect:
            return TranslationFailure(TranslationErrorKind.BLOCKED, "redirect_denied")
        status = response.status_code
        retry_after = parse_retry_after(response.headers.get("Retry-After"))
        if status == 200:
            try:
                payload = response.json()
            except (json.JSONDecodeError, ValueError):
                return TranslationFailure(TranslationErrorKind.INVALID_RESPONSE, "invalid_json")
            translated = _translation_shape_valid(payload, target_lang)
            if translated is None:
                return TranslationFailure(
                    TranslationErrorKind.INVALID_RESPONSE, "invalid_response_shape"
                )
            return TranslationSuccess(text=translated, target_lang=target_lang)
        if status == 403:
            code = ""
            try:
                body = response.json()
                error = body.get("error") if isinstance(body, dict) else None
                if isinstance(error, dict):
                    code = str(error.get("code") or "")
            except Exception:
                code = ""
            if code == "403001":
                return TranslationFailure(TranslationErrorKind.QUOTA_EXHAUSTED, "403001")
            return TranslationFailure(TranslationErrorKind.AUTH, "auth_or_config_403")
        if status == 401:
            return TranslationFailure(TranslationErrorKind.AUTH, "auth_401")
        if status == 429:
            return TranslationFailure(
                TranslationErrorKind.RATE_LIMITED, "rate_limited", retry_after
            )
        if status in {408, 500, 502, 503, 504}:
            return TranslationFailure(TranslationErrorKind.TRANSIENT, f"http_{status}", retry_after)
        if 400 <= status < 500:
            return TranslationFailure(TranslationErrorKind.PERMANENT, f"http_{status}")
        return TranslationFailure(TranslationErrorKind.TRANSIENT, f"http_{status}", retry_after)
