"""Parakeet — NVIDIA's Parakeet-TDT-0.6b-v3 ASR, the offline, multilingual STT
that runs locally via sherpa-onnx. The default dictation engine.

Why it exists: the prior default chain leaned on cloud STT (Deepgram/OpenAI) or
Whisper. Parakeet-TDT is state-of-the-art accuracy at very high real-time-factor
and runs **fully offline on CPU** (no key, no network, no telemetry) — the right
default for a classroom / privacy-sensitive setting. sherpa-onnx (k2-fsa) hosts the
transducer decode loop in C++, so we don't hand-roll it, and ships self-contained
Windows wheels — no torch, no system deps.

Coverage caveat: v3 understands **25 European languages** (incl. English, German,
French, Spanish, Italian, Greek, Polish, Russian, Ukrainian…) but NOT Hindi /
Chinese / Japanese / Arabic. For those, switch to Faster-Whisper in the tray
(Dictation ▸ Faster-Whisper) — it stays one click away.

Lazy on purpose (mirrors audio/tts/kokoro_tts_provider.py):
  • the `sherpa_onnx` import + OfflineRecognizer (loads a ~640 MB model) — only on
    the first transcribe(), never at app startup;
  • the model files — downloaded + extracted once to
    %LOCALAPPDATA%\\Clicky\\parakeet\\ (the manager kicks this off in the
    background with progress toasts the moment the user picks Parakeet).

Everything degrades gracefully: missing package or model → transcribe() raises a
clear message the manager turns into a tray toast — it never crashes the app.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import tarfile
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from audio.stt.base_stt import BaseSTT

# ── Model files (downloaded once at runtime — too big to ship in a wheel) ──────
# Pre-converted int8 transducer from the k2-fsa asr-models release.
_TARBALL = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2"
_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{_TARBALL}"
# The tarball extracts into this subfolder, holding the four files below.
_EXTRACT_DIR = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
_ENCODER = "encoder.int8.onnx"   # ~622 MB
_DECODER = "decoder.int8.onnx"
_JOINER  = "joiner.int8.onnx"
_TOKENS  = "tokens.txt"

SAMPLE_RATE = 16_000   # the app records mic audio at 16 kHz mono PCM16


# ── Filesystem + availability helpers (cheap — safe to call from the tray) ─────

def parakeet_dir() -> Path:
    """Where the model files live: %LOCALAPPDATA%\\Clicky\\parakeet\\."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = Path(base) / "Clicky" / "parakeet"
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_paths() -> tuple[Path, Path, Path, Path]:
    d = parakeet_dir() / _EXTRACT_DIR
    return d / _ENCODER, d / _DECODER, d / _JOINER, d / _TOKENS


def models_present() -> bool:
    """True only when all four files exist and the encoder is non-trivially sized
    (so a half-extracted run doesn't read as ready)."""
    encoder, decoder, joiner, tokens = model_paths()
    try:
        return (
            encoder.exists() and encoder.stat().st_size > 100_000_000
            and decoder.exists() and joiner.exists() and tokens.exists()
        )
    except OSError:
        return False


def is_available() -> bool:
    """Is the `sherpa_onnx` package importable? Checks the import spec WITHOUT
    importing it (importing loads native libs) so the tray menu stays snappy."""
    try:
        return importlib.util.find_spec("sherpa_onnx") is not None
    except (ImportError, ValueError):
        return False


def _safe_extract(tar_path: Path, dest: Path) -> None:
    """Extract a .tar.bz2, refusing any member that escapes `dest` (path
    traversal guard). Uses the stdlib `data` filter when available (Py 3.12+ /
    patched 3.11)."""
    with tarfile.open(tar_path, mode="r:bz2") as tar:
        try:
            tar.extractall(dest, filter="data")
            return
        except TypeError:
            pass  # older stdlib without the filter kwarg — validate manually
        dest_resolved = dest.resolve()
        for member in tar.getmembers():
            target = (dest / member.name).resolve()
            if not str(target).startswith(str(dest_resolved)):
                raise RuntimeError(f"unsafe path in archive: {member.name}")
        tar.extractall(dest)


async def ensure_models(on_progress: Optional[Callable[[int], None]] = None) -> bool:
    """Download + extract the Parakeet model to parakeet_dir() if missing.

    Idempotent and safe to call repeatedly. `on_progress` receives an integer
    0-100 for the (dominant) download phase. Returns True if the model is present
    afterwards. Never raises — a failed download/extract returns False so the
    caller can toast and move on.
    """
    if models_present():
        if on_progress:
            on_progress(100)
        return True

    import httpx

    d = parakeet_dir()
    tar_path = d / _TARBALL
    part = d / (_TARBALL + ".part")

    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            head = await client.head(_URL)
            total = int(head.headers.get("content-length", "0") or 0)
            done = 0
            with open(part, "wb") as f:
                async with client.stream("GET", _URL) as resp:
                    resp.raise_for_status()
                    async for chunk in resp.aiter_bytes(1 << 20):  # 1 MB
                        f.write(chunk)
                        done += len(chunk)
                        if on_progress and total:
                            on_progress(min(98, int(done * 100 / total)))
            part.replace(tar_path)

        # bz2 extraction is CPU-bound — keep it off the event loop.
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, _safe_extract, tar_path, d)
    except Exception:
        return False
    finally:
        try:
            tar_path.unlink(missing_ok=True)
            part.unlink(missing_ok=True)
        except OSError:
            pass

    ok = models_present()
    if on_progress:
        on_progress(100 if ok else 0)
    return ok


class ParakeetSTT(BaseSTT):
    """Offline ASR via sherpa-onnx + Parakeet-TDT-0.6b-v3. CPU-only, 16 kHz in."""

    def __init__(self):
        self._engine = None  # lazy — the ~640 MB model loads on first transcribe()

    def _ensure_engine(self):
        """Build the recognizer once. Blocking (model load) — call from an
        executor, not the event loop."""
        if self._engine is not None:
            return self._engine
        if not is_available():
            raise RuntimeError(
                "Parakeet dictation needs one install: pip install sherpa-onnx "
                "(or: uv sync --extra parakeet)"
            )
        if not models_present():
            raise RuntimeError(
                "Parakeet model isn't downloaded yet — pick Dictation ▸ Parakeet "
                "in the tray and let the one-time download finish."
            )
        import sherpa_onnx
        encoder, decoder, joiner, tokens = model_paths()
        self._engine = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(encoder),
            decoder=str(decoder),
            joiner=str(joiner),
            tokens=str(tokens),
            num_threads=2,
            sample_rate=SAMPLE_RATE,
            feature_dim=80,
            decoding_method="greedy_search",
            model_type="nemo_transducer",   # required for NeMo Parakeet TDT
            provider="cpu",
        )
        return self._engine

    async def transcribe(self, pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE) -> str:
        if not pcm_bytes:
            return ""

        loop = asyncio.get_event_loop()

        def _run() -> str:
            engine = self._ensure_engine()
            # PCM16 little-endian bytes -> float32 in [-1, 1], what sherpa expects.
            samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            stream = engine.create_stream()
            stream.accept_waveform(sample_rate, samples)
            engine.decode_stream(stream)
            return (stream.result.text or "").strip()

        # Decoding is CPU-bound — keep it off the event loop.
        return await loop.run_in_executor(None, _run)
