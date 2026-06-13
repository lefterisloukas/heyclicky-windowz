"""
OpenCode provider — opencode.ai's hosted model gateway (Zen / Go plans).

The gateway is OpenAI-compatible, so this rides the `openai` SDK with a
custom base URL:

    base    https://opencode.ai/zen/go/v1   (Go flat-rate plan — default)
            https://opencode.ai/zen/v1      (pay-per-token Zen tier)
    auth    Authorization: Bearer sk-opencode-...   (from opencode.ai/auth)
    chat    POST {base}/chat/completions    (streaming supported)
    models  GET  {base}/models              (no auth required)

Configured via env (.env / .env.local):
    OPENCODE_API_KEY    enables the provider (priority: after Gemini,
                        before Ollama)
    OPENCODE_BASE_URL   optional — defaults to the Go plan URL above
    OPENCODE_MODEL      optional default model (panel dropdown overrides
                        per-query; tray switcher + model_registry keep the
                        live list fresh via GET {base}/models)

The gateway's /models endpoint carries no capability metadata, so vision
support comes from ai/model_registry's cached flags (enriched from
models.dev). Text-only models gracefully drop the screenshot instead of
erroring out mid-conversation.
"""

from typing import AsyncIterator, List

from openai import AsyncOpenAI

from ai.base_provider import BaseLLMProvider, Message
from config import cfg

MAX_TOKENS = 1024


def _model_supports_vision(model: str) -> bool:
    """Look up the cached vision flag for a model. Unknown models default to
    True — if the model really is text-only the API error is clearer than
    silently hiding the screen from a vision-capable model."""
    try:
        from ai.model_registry import cached_models
        for m in cached_models("opencode"):
            if m.get("id") == model:
                return bool(m.get("vision"))
    except Exception:
        pass
    return True


class OpenCodeProvider(BaseLLMProvider):

    def __init__(self):
        self._client = AsyncOpenAI(
            base_url=cfg.opencode_base_url.rstrip("/"),
            api_key=cfg.opencode_api_key or "sk-opencode-missing",
        )

    async def stream_response(
        self,
        user_text: str,
        screenshots_b64: List[str],
        history: List[Message],
        system_prompt: str,
        model: str | None = None,
    ) -> AsyncIterator[str]:
        model = model or cfg.get_opencode_model()

        messages = [{"role": "system", "content": system_prompt}]

        for msg in history:
            messages.append({"role": msg.role, "content": msg.content})

        if screenshots_b64 and _model_supports_vision(model):
            content: list = []
            for img_b64 in screenshots_b64:
                content.append({
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{img_b64}",
                        "detail": "high",
                    },
                })
            content.append({"type": "text", "text": user_text})
            messages.append({"role": "user", "content": content})
        else:
            if screenshots_b64:
                # Text-only model — tell it the screen isn't visible so it
                # doesn't hallucinate screen contents.
                user_text = (
                    "(Note: a screenshot was taken but the selected OpenCode "
                    "model is text-only, so you cannot see the screen. Answer "
                    "from the conversation context and say so if the question "
                    "needs the screen.)\n" + user_text
                )
            messages.append({"role": "user", "content": user_text})

        stream = await self._client.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=MAX_TOKENS,
            stream=True,
        )
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta and delta.content:
                yield delta.content

    async def health_check(self) -> bool:
        try:
            await self._client.models.list()
            return True
        except Exception:
            return False
