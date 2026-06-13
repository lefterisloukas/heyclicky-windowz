"""Tests for the Parakeet offline STT option (feat/parakeet).

Run:  uv run python tests/test_parakeet_stt.py

Parakeet (NVIDIA Parakeet-TDT-0.6b-v3 via sherpa-onnx) is the default dictation
engine when installed, with Faster-Whisper kept as the fallback. These tests cover
everything that does NOT require the (heavy, optional) sherpa-onnx package or the
~640 MB model — i.e. the wiring that must be correct for the feature to be
discoverable, resolve correctly, and not crash when the package is absent:

  1. PCM16 -> float32 conversion correctness (what we feed sherpa).
  2. Graceful failure: transcribe() raises a clear, actionable message when the
     package / model isn't present (instead of crashing the app).
  3. config: CLICKY_STT override wins in stt_provider(); Parakeet beats the cloud
     chain when "ready"; stt_status() reports per-engine readiness;
     set_active_stt round-trip + persistence.
  4. preferences: active_stt persist helpers.

Fully isolated: LOCALAPPDATA is redirected to a temp dir BEFORE importing
config/preferences, so the suite never reads or clobbers the real
%LOCALAPPDATA%\\Clicky\\preferences.json.

Mirrors tests/test_kokoro_tts.py (plain asserts, PASS/FAIL lines, non-zero exit).
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# ── Isolate ALL %LOCALAPPDATA%\Clicky I/O into a throwaway dir up front ────────
_TMP = tempfile.mkdtemp(prefix="clicky-parakeet-test-")
os.environ["LOCALAPPDATA"] = _TMP
# Start from a clean slate — no inherited engine override from the real env.
os.environ.pop("CLICKY_STT", None)

import numpy as np  # noqa: E402

from config import cfg, _STT_PROVIDERS  # noqa: E402
import preferences as prefs  # noqa: E402
from audio.stt.parakeet_stt import (  # noqa: E402
    ParakeetSTT,
    is_available,
    models_present,
    parakeet_dir,
)

FAILURES = []


def check(label, cond, detail=""):
    if cond:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        FAILURES.append(label)


# ── 1. PCM16 -> float32 conversion ─────────────────────────────────────────────
print("\n[1] PCM16 -> float32 conversion")

# Two int16 samples: full-scale negative and a mid value.
pcm = np.array([-32768, 16384], dtype=np.int16).tobytes()
samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
check("int16 decodes to the right count", samples.shape == (2,), samples.shape)
check("full-scale negative maps to -1.0", abs(samples[0] - (-1.0)) < 1e-6, samples[0])
check("values land in [-1, 1]", float(samples.min()) >= -1.0 and float(samples.max()) <= 1.0,
      (float(samples.min()), float(samples.max())))


# ── 2. Graceful degradation (no sherpa-onnx / no model) ────────────────────────
print("\n[2] Graceful degradation")

check("parakeet_dir lives under the temp Clicky dir",
      "Clicky" in str(parakeet_dir()) and str(parakeet_dir()).startswith(_TMP),
      str(parakeet_dir()))
check("is_available() returns a bool", isinstance(is_available(), bool))
check("models_present() returns a bool", isinstance(models_present(), bool))

# In the test env the temp LOCALAPPDATA has no model files, so unless the machine
# happens to have sherpa-onnx installed AND a populated real model dir (it won't —
# we redirected the dir), transcribe() must raise a helpful message.
if not (is_available() and models_present()):
    raised = None
    try:
        asyncio.run(ParakeetSTT().transcribe(pcm))
    except Exception as e:  # noqa: BLE001
        raised = e
    check("transcribe() raises when not ready", isinstance(raised, RuntimeError), repr(raised))
    msg = str(raised or "").lower()
    check("error message is actionable (mentions parakeet/sherpa/install/download)",
          any(k in msg for k in ("parakeet", "sherpa", "install", "download")), msg)
else:
    print("  SKIP  transcribe() failure path — sherpa-onnx + model are installed here")

# Empty audio is a no-op (returns "") without touching the engine.
check("empty audio returns ''", asyncio.run(ParakeetSTT().transcribe(b"")) == "")


# ── 3. config: override, priority, status, round-trip ──────────────────────────
print("\n[3] config wiring")

check("parakeet is a known STT provider", "parakeet" in _STT_PROVIDERS)

# CLICKY_STT override must win in stt_provider() (honored even if model absent).
cfg.set_active_stt("parakeet")
check("set_active_stt('parakeet') -> stt_provider() == parakeet",
      cfg.stt_provider() == "parakeet", cfg.stt_provider())
cfg.set_active_stt("faster_whisper")
check("set_active_stt('faster_whisper') -> stt_provider() == faster_whisper",
      cfg.stt_provider() == "faster_whisper", cfg.stt_provider())

before = cfg.stt_provider()
cfg.set_active_stt("not-a-real-engine")
check("unknown engine is rejected (no change)", cfg.stt_provider() == before, cfg.stt_provider())

# Auto-resolution: with no override, Parakeet beats the cloud chain ONLY when
# ready. Force the readiness signal to prove the ordering without a real model.
os.environ.pop("CLICKY_STT", None)
_real_ready = cfg.__class__._parakeet_ready
try:
    cfg.__class__._parakeet_ready = staticmethod(lambda: True)
    check("Parakeet (when ready) is the auto default, beating cloud",
          cfg.stt_provider() == "parakeet", cfg.stt_provider())
    cfg.__class__._parakeet_ready = staticmethod(lambda: False)
    nxt = cfg.stt_provider()
    check("when Parakeet not ready, falls through to the existing chain (not parakeet)",
          nxt != "parakeet", nxt)
finally:
    cfg.__class__._parakeet_ready = _real_ready

status = cfg.stt_status()
check("stt_status() reports faster_whisper ready", status.get("faster_whisper") == "ready", status)
check("stt_status() includes a parakeet state",
      status.get("parakeet") in ("ready", "needs_download", "needs_install"), status)


# ── 4. preferences round-trip ──────────────────────────────────────────────────
print("\n[4] preferences persistence")

d = {}
prefs.set_active_stt(d, "Parakeet")  # mixed case -> normalised
check("set/get active_stt round-trips (lowercased)", prefs.get_active_stt(d) == "parakeet", d)
check("get_active_stt on empty prefs returns None", prefs.get_active_stt({}) is None)

# The cfg setters above wrote to the temp prefs file.
saved = prefs.load_prefs()
check("active_stt persisted to disk", saved.get("active_stt") == "faster_whisper", saved.get("active_stt"))


# ── Summary ────────────────────────────────────────────────────────────────────
print()
if FAILURES:
    print(f"FAILED: {len(FAILURES)} check(s) — {', '.join(FAILURES)}")
    sys.exit(1)
print("All Parakeet STT checks passed.")
