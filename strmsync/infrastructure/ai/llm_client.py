"""OpenAI-compatible Chat Completions client with structured JSON extraction."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from strmsync.infrastructure.config import AISettings


class AIProviderError(RuntimeError):
    """Raised when the configured LLM provider returns an error or unusable response."""


_FENCE_PATTERN = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_SECRET_REDACTION_PATTERN = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._\-]+|sk-[A-Za-z0-9_\-]{8,}|api_key=[^&\s\"']+)",
    re.IGNORECASE,
)


def _sanitize_error_detail(text: str) -> str:
    cleaned = _SECRET_REDACTION_PATTERN.sub("[REDACTED]", text)
    return cleaned[:240].strip()


def _extract_json_object(text: str) -> dict[str, Any]:
    raw = text.strip()
    fence = _FENCE_PATTERN.search(raw)
    if fence:
        raw = fence.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        raw = raw[start : end + 1]
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise AIProviderError(f"模型返回的 JSON 无法解析：{error}") from error
    if not isinstance(parsed, dict):
        raise AIProviderError("模型返回内容必须是 JSON 对象。")
    return parsed


class OpenAICompatibleClient:
    """Minimal Chat Completions client supporting OpenAI, DeepSeek, Gemini, and proxies."""

    def __init__(
        self,
        settings: AISettings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport

    @property
    def model(self) -> str:
        return self._settings.model

    def _endpoint(self) -> str:
        base = self._settings.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _post_chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool,
        temperature: float = 0.2,
    ) -> str:
        headers = {
            "Authorization": f"Bearer {self._settings.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self._settings.model,
            "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        url = self._endpoint()
        try:
            with httpx.Client(
                timeout=self._settings.timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.post(url, headers=headers, json=payload)
                if json_mode and response.status_code == 400:
                    # Some OpenAI-compatible gateways reject response_format; retry cleanly.
                    payload.pop("response_format", None)
                    response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as error:
            raise AIProviderError(
                "模型 API 请求超时，请稍后重试或调大 STRMSYNC_AI_TIMEOUT。"
            ) from error
        except httpx.HTTPError as error:
            raise AIProviderError(f"模型 API 网络请求失败（{type(error).__name__}）。") from error

        if response.status_code == 401:
            raise AIProviderError("模型 API Key 无效（401），请检查 STRMSYNC_AI_API_KEY。")
        if response.status_code == 429:
            raise AIProviderError("模型 API 触发限流或额度不足（429），请稍后重试。")
        if response.status_code >= 400:
            detail = _sanitize_error_detail(response.text)
            raise AIProviderError(f"模型 API 返回错误 {response.status_code}：{detail}")

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise AIProviderError(
                "模型 API 响应格式异常，缺少 choices[0].message.content。"
            ) from error
        if not isinstance(content, str) or not content.strip():
            raise AIProviderError("模型返回内容为空。")
        return content

    def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.15,
    ) -> dict[str, Any]:
        text = self._post_chat(messages, json_mode=True, temperature=temperature)
        return _extract_json_object(text)

    def complete_text(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.25,
    ) -> str:
        return self._post_chat(messages, json_mode=False, temperature=temperature).strip()
