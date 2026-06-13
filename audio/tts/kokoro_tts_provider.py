"""Kokoro — fully offline neural TTS, the local alternative to Edge TTS.

Why it exists: Edge TTS is free but streams every utterance over the internet
to Microsoft. Kokoro runs the 82M-param Kokoro-v1.0 model locally via ONNX
Runtime — no key, no network, no telemetry — which is the right default for a
classroom / privacy-sensitive setting. It reuses the `onnxruntime` that
`rapidocr-onnxruntime` already pulls in, and `espeakng-loader` ships the
espeak-ng phonemiser binary inside the wheel, so there is *no* system install
step on Windows.

Two things are lazy on purpose:
  • the `kokoro_onnx` import + `Kokoro(...)` engine (loads a 310 MB model) —
    only touched on the first `speak()`, never at app startup;
  • the model files themselves — downloaded once to
    %LOCALAPPDATA%\\Clicky\\kokoro\\ (the manager kicks this off in the
    background with progress toasts the moment the user picks Kokoro).

Everything degrades gracefully: if the package isn't installed or the model
can't be fetched, `speak()` raises a clear message the manager turns into a
tray toast — it never crashes the app.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from audio.tts.base_tts import BaseTTS
from audio.playback import play_pcm_async

# ── Model files (downloaded once at runtime — too big to ship in a wheel) ──────
# Pinned to the model-files-v1.0 release of thewh1teagle/kokoro-onnx.
_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
_MODEL_FILE  = "kokoro-v1.0.onnx"   # ~310 MB
_VOICES_FILE = "voices-v1.0.bin"    # ~26 MB
_FILES = {
    _MODEL_FILE:  f"{_RELEASE}/{_MODEL_FILE}",
    _VOICES_FILE: f"{_RELEASE}/{_VOICES_FILE}",
}

SAMPLE_RATE = 24_000          # Kokoro always emits 24 kHz mono float32
DEFAULT_VOICE = "af_heart"    # warm US female — the model's reference voice

# Curated English subset surfaced in the tray. The model ships ~54 voices
# (see Kokoro-82M/VOICES.md); listing all of them would bury the menu. id →
# friendly label. Prefix decodes accent/sex: a=US b=UK, f=female m=male.
KOKORO_VOICES: list[tuple[str, str]] = [
    ("af_heart",   "Heart — US female (warm)"),
    ("af_bella",   "Bella — US female"),
    ("af_nicole",  "Nicole — US female (soft)"),
    ("af_sarah",   "Sarah — US female"),
    ("af_sky",     "Sky — US female"),
    ("am_michael", "Michael — US male"),
    ("am_adam",    "Adam — US male"),
    ("am_puck",    "Puck — US male (bright)"),
    ("bf_emma",    "Emma — UK female"),
    ("bm_george",  "George — UK male"),
]
_VALID_VOICES = {v for v, _ in KOKORO_VOICES}


# ── Filesystem + availability helpers (cheap — safe to call from the tray) ─────

def kokoro_dir() -> Path:
    """Where the model files live: %LOCALAPPDATA%\\Clicky\\kokoro\\."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = Path(base) / "Clicky" / "kokoro"
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_paths() -> tuple[Path, Path]:
    d = kokoro_dir()
    return d / _MODEL_FILE, d / _VOICES_FILE


def models_present() -> bool:
    """True only when both files exist and are non-trivially sized (so a
    half-written / 0-byte download from a killed run doesn't read as ready)."""
    model, voices = model_paths()
    try:
        return (
            model.exists() and model.stat().st_size > 1_000_000
            and voices.exists() and voices.stat().st_size > 100_000
        )
    except OSError:
        return False


def is_available() -> bool:
    """Is the `kokoro_onnx` package importable? Checks the import spec WITHOUT
    importing it (importing pulls in onnxruntime) so the tray menu stays snappy."""
    try:
        return importlib.util.find_spec("kokoro_onnx") is not None
    except (ImportError, ValueError):
        return False


async def ensure_models(on_progress: Optional[Callable[[int], None]] = None) -> bool:
    """Download the model + voices files to kokoro_dir() if missing.

    Idempotent and safe to call repeatedly / concurrently with speak().
    `on_progress` receives an integer 0-100 (combined across both files).
    Returns True if both files are present afterwards. Never raises — a
    failed download just returns False so the caller can toast and move on.
    """
    if models_present():
        if on_progress:
            on_progress(100)
        return True

    import httpx

    # Size each file first so percent reflects the whole download, not per-file.
    targets: list[tuple[Path, str, int]] = []
    total = 0
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            for fname, url in _FILES.items():
                dest = kokoro_dir() / fname
                if dest.exists() and dest.stat().st_size > 100_000:
                    continue  # already have this one
                head = await client.head(url)
                size = int(head.headers.get("content-length", "0") or 0)
                targets.append((dest, url, size))
                total += size

            if not targets:
                if on_progress:
                    on_progress(100)
                return models_present()

            done = 0
            for dest, url, _size in targets:
                tmp = dest.with_suffix(dest.suffix + ".part")
                async with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    with open(tmp, "wb") as f:
                        async for chunk in resp.aiter_bytes(1 << 20):  # 1 MB
                            f.write(chunk)
                            done += len(chunk)
                            if on_progress and total:
                                on_progress(min(99, int(done * 100 / total)))
                tmp.replace(dest)  # atomic — readers never see a partial file
    except Exception:
        return False

    ok = models_present()
    if on_progress:
        on_progress(100 if ok else 0)
    return ok


class KokoroTTSProvider(BaseTTS):
    """Local, offline neural TTS via kokoro-onnx. CPU-only, ~24 kHz output."""

    def __init__(self, voice: str = DEFAULT_VOICE, speed: float = 1.0):
        self._voice = voice if voice in _VALID_VOICES else DEFAULT_VOICE
        self._speed = speed if speed and speed > 0 else 1.0
        self._engine = None  # lazy — the 310 MB model loads on first speak()

    def set_voice(self, voice: str) -> None:
        """Switch voice in place (no engine reload).

        Only accepts known Kokoro voice ids. This is deliberate: the multilang
        feature calls set_voice() with *Edge* voice names (e.g.
        'en-US-AvaNeural'), which mean nothing to Kokoro — we ignore those and
        keep the configured voice rather than failing the synth.
        """
        if voice in _VALID_VOICES:
            self._voice = voice

    def _lang(self) -> str:
        # 'b'-prefixed voices are British; everything else here is American.
        return "en-gb" if self._voice[:1] == "b" else "en-us"

    def _ensure_engine(self):
        """Build the Kokoro engine once. Blocking (model load) — call from an
        executor, not the event loop."""
        if self._engine is not None:
            return self._engine
        if not is_available():
            raise RuntimeError(
                "Kokoro voice needs one install: pip install kokoro-onnx "
                "(or: uv sync --extra kokoro)"
            )
        if not models_present():
            raise RuntimeError(
                "Kokoro voice model isn't downloaded yet — pick Voice ▸ Kokoro "
                "in the tray and let the one-time download finish."
            )
        from kokoro_onnx import Kokoro
        model, voices = model_paths()
        self._engine = Kokoro(str(model), str(voices))
        return self._engine

    async def speak(self, text: str) -> None:
        if not text.strip():
            return

        loop = asyncio.get_event_loop()

        def _synth():
            engine = self._ensure_engine()
            # kokoro.create -> (float32 samples in [-1,1], sample_rate)
            samples, sr = engine.create(
                text, voice=self._voice, speed=self._speed, lang=self._lang()
            )
            return samples, sr

        # Synthesis is CPU-bound (no GIL release guarantees) — keep it off the
        # event loop so the rest of the app stays responsive.
        samples, sr = await loop.run_in_executor(None, _synth)
        await play_pcm_async(samples, sr or SAMPLE_RATE)
