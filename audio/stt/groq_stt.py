"""Groq Whisper STT — cloud speech-to-text via Groq's OpenAI-compatible
transcription endpoint.

The fast lane for dictation: Groq's whisper-large-v3-turbo runs at ~216× real
time, multilingual, with a free dev tier. Beats Deepgram/OpenAI on latency
and wins on price (4¢/hr). Key goes in `GROQ_API_KEY`; the dialog writes it
to `.env.local` on first save.

Why v3-turbo and not large-v3: ~2.7× faster, ~2.5× cheaper, only +1.7 points
of WER. The model id is exposed as `cfg.groq_stt_model` (env
`CLICKY_GROQ_STT_MODEL`) so we can swap to large-v3 without code changes
should a use-case demand it.

Mirrors `deepgram_stt.py` in shape — same httpx POST, same WAV upload,
~40 lines. The endpoint is OpenAI-compatible but Groq doesn't ship an SDK
build for transcriptions, and a one-call httpx is simpler than pulling
another dep.
"""

from __future__ import annotations

import httpx

from audio.stt.base_stt import BaseSTT
from audio.capture import pcm16_to_wav
from config import cfg

GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"

# Default model — see module docstring for why.
DEFAULT_MODEL = "whisper-large-v3-turbo"


class GroqSTT(BaseSTT):
    """Groq Whisper cloud STT. OpenAI-compatible multipart upload."""

    def _model(self) -> str:
        # cfg.groq_stt_model is hydrated from CLICKY_GROQ_STT_MODEL or defaults
        # to DEFAULT_MODEL — see config.py. Empty / whitespace falls back too,
        # so a botched env write never breaks dictation.
        m = (cfg.groq_stt_model or "").strip() or DEFAULT_MODEL
        return m

    async def transcribe(self, pcm_bytes: bytes, sample_rate: int = 16000) -> str:
        if not pcm_bytes:
            return ""
        api_key = (cfg.groq_api_key or "").strip()
        if not api_key:
            # Mirrors the deepgram/openai pattern: clear message the manager
            # can turn into a tray toast, never a crash.
            raise RuntimeError(
                "Groq STT needs an API key — pick Dictation → Groq in the tray "
                "and click 'Save & Switch' to add one."
            )

        wav_bytes = pcm16_to_wav(pcm_bytes, sample_rate)
        files = {
            "file": ("audio.wav", wav_bytes, "audio/wav"),
        }
        data = {
            "model": self._model(),
            "language": "en",
            "response_format": "text",
            "temperature": "0",
        }
        headers = {"Authorization": f"Bearer {api_key}"}

        # 30s mirrors Deepgram — voice clips are short, but chunked uploads or
        # cold starts on the Groq side can take a moment. Anything longer and
        # we'd be better off surfacing a failure to the manager.
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(GROQ_URL, headers=headers, files=files, data=data)
            if r.status_code in (401, 403):
                raise RuntimeError(
                    "Groq rejected the API key — re-open Dictation → Groq "
                    "and click 'Test Key' to validate before saving."
                )
            r.raise_for_status()
            # response_format=text → body is the transcript as a string,
            # possibly wrapped in JSON quotes depending on the OpenAI-compat
            # shim. Strip defensively.
            text = r.text.strip()
            if text.startswith('"') and text.endswith('"') and len(text) >= 2:
                text = text[1:-1]
            return text.strip()
