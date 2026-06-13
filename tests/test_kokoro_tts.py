"""Tests for the Kokoro offline TTS option (feat/kokorotts).

Run:  uv run python tests/test_kokoro_tts.py

Kokoro is the local, offline alternative to Edge TTS: a kokoro-onnx provider
selectable from the tray's Voice submenu. These tests cover everything that
does NOT require the (heavy, optional) kokoro-onnx package or the 330 MB model
to be installed — i.e. the wiring that must be correct for the feature to be
discoverable and not crash when the package is absent:

  1. Provider voice validation + accent->lang mapping (no engine needed).
  2. Graceful failure: speak() raises a clear, actionable message when the
     package / model isn't present (instead of crashing the app).
  3. play_pcm_async guards empty / None input (the raw-PCM playback path).
  4. config: CLICKY_TTS override wins in tts_provider(); tts_status() reports
     per-engine readiness; set_active_tts / set_kokoro_voice round-trip.
  5. preferences: active_tts + kokoro_voice persist helpers.

Fully isolated: LOCALAPPDATA is redirected to a temp dir BEFORE importing
config/preferences, so the suite never reads or clobbers the real
%LOCALAPPDATA%\\Clicky\\preferences.json.

Mirrors the style of tests/test_pointing.py (plain asserts, PASS/FAIL lines,
non-zero exit on failure).
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# ── Isolate ALL %LOCALAPPDATA%\Clicky I/O into a throwaway dir up front ────────
_TMP = tempfile.mkdtemp(prefix="clicky-kokoro-test-")
os.environ["LOCALAPPDATA"] = _TMP
# Start from a clean slate — no inherited engine override from the real env.
os.environ.pop("CLICKY_TTS", None)
os.environ.pop("CLICKY_KOKORO_VOICE", None)

import numpy as np  # noqa: E402

from config import cfg, _TTS_PROVIDERS  # noqa: E402
import preferences as prefs  # noqa: E402
from audio.playback import play_pcm_async  # noqa: E402
from audio.tts.kokoro_tts_provider import (  # noqa: E402
    KokoroTTSProvider,
    KOKORO_VOICES,
    DEFAULT_VOICE,
    is_available,
    models_present,
    kokoro_dir,
)

FAILURES = []


def check(label, cond, detail=""):
    if cond:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        FAILURES.append(label)


# ── 1. Provider voice validation + accent->lang mapping ─────────────────────────
print("\n[1] KokoroTTSProvider voice handling")

p = KokoroTTSProvider(voice="af_bella")
check("accepts a valid voice id", p._voice == "af_bella", p._voice)

p_bad = KokoroTTSProvider(voice="totally-not-a-voice")
check("garbage voice falls back to default", p_bad._voice == DEFAULT_VOICE, p_bad._voice)

p_edge = KokoroTTSProvider(voice="en-US-AvaNeural")
check("an Edge voice name is rejected -> default", p_edge._voice == DEFAULT_VOICE, p_edge._voice)

p.set_voice("bm_george")
check("set_voice accepts a known voice", p._voice == "bm_george", p._voice)
check("UK voice maps to en-gb lang", p._lang() == "en-gb", p._lang())

p.set_voice("af_sarah")
check("US voice maps to en-us lang", p._lang() == "en-us", p._lang())

# The multilang feature calls set_voice() with Edge voice names — Kokoro must
# IGNORE those and keep its current voice rather than break synthesis.
p.set_voice("en-US-JennyNeural")
check("set_voice ignores Edge voice names", p._voice == "af_sarah", p._voice)

p_slow = KokoroTTSProvider(voice="af_heart", speed=0)
check("non-positive speed falls back to 1.0", p_slow._speed == 1.0, p_slow._speed)

check("curated voice list is non-empty", len(KOKORO_VOICES) >= 5, len(KOKORO_VOICES))
check(
    "every listed voice has an id + label",
    all(isinstance(v, str) and isinstance(lbl, str) and v and lbl for v, lbl in KOKORO_VOICES),
)
check("default voice is in the curated list", DEFAULT_VOICE in {v for v, _ in KOKORO_VOICES})


# ── 2. Graceful failure when package / model is absent ─────────────────────────
print("\n[2] Graceful degradation (no kokoro-onnx / no model)")

check("kokoro_dir lives under the temp Clicky dir",
      "Clicky" in str(kokoro_dir()) and str(kokoro_dir()).startswith(_TMP),
      str(kokoro_dir()))
check("is_available() returns a bool", isinstance(is_available(), bool))
check("models_present() returns a bool", isinstance(models_present(), bool))

# In the test env the temp LOCALAPPDATA has no model files, so unless the
# machine happens to have kokoro-onnx installed AND a populated real model dir
# (it won't — we redirected the dir), speak() must raise a helpful message.
if not (is_available() and models_present()):
    raised = None
    try:
        asyncio.run(KokoroTTSProvider().speak("hello"))
    except Exception as e:  # noqa: BLE001
        raised = e
    check("speak() raises when not ready", isinstance(raised, RuntimeError), repr(raised))
    msg = str(raised or "").lower()
    check("error message is actionable (mentions kokoro/install/download)",
          ("kokoro" in msg) or ("install" in msg) or ("download" in msg), msg)
else:
    print("  SKIP  speak() failure path — kokoro-onnx + model are installed here")


# ── 3. play_pcm_async input guards (raw-PCM playback path) ─────────────────────
print("\n[3] play_pcm_async guards")

# Empty / None must early-return without touching the audio device.
asyncio.run(play_pcm_async(np.zeros(0, dtype=np.float32), 24_000))
check("empty PCM is a no-op (no exception)", True)
asyncio.run(play_pcm_async(None, 24_000))
check("None PCM is a no-op (no exception)", True)


# ── 4. config: override, status, round-trip ───────────────────────────────────
print("\n[4] config wiring")

check("kokoro is a known TTS provider", "kokoro" in _TTS_PROVIDERS)
check("kokoro_speed parsed as a positive float",
      isinstance(cfg.kokoro_speed, float) and cfg.kokoro_speed > 0, cfg.kokoro_speed)

# CLICKY_TTS override must win in tts_provider() regardless of any key present.
cfg.set_active_tts("kokoro")
check("set_active_tts('kokoro') -> tts_provider() == kokoro", cfg.tts_provider() == "kokoro", cfg.tts_provider())
cfg.set_active_tts("edge_tts")
check("set_active_tts('edge_tts') -> tts_provider() == edge_tts", cfg.tts_provider() == "edge_tts", cfg.tts_provider())

before = cfg.tts_provider()
cfg.set_active_tts("not-a-real-engine")
check("unknown engine is rejected (no change)", cfg.tts_provider() == before, cfg.tts_provider())

status = cfg.tts_status()
check("tts_status() reports edge_tts ready", status.get("edge_tts") == "ready", status)
check("tts_status() includes a kokoro state",
      status.get("kokoro") in ("ready", "needs_download", "needs_install"), status)

cfg.set_kokoro_voice("bm_george")
check("set_kokoro_voice updates cfg.kokoro_voice", cfg.kokoro_voice == "bm_george", cfg.kokoro_voice)
check("set_kokoro_voice mirrors to env",
      os.environ.get("CLICKY_KOKORO_VOICE") == "bm_george", os.environ.get("CLICKY_KOKORO_VOICE"))
check("describe() exposes the kokoro voice for the tray",
      cfg.describe().get("kokoro_voice") == "bm_george", cfg.describe().get("kokoro_voice"))


# ── 5. preferences round-trip ──────────────────────────────────────────────────
print("\n[5] preferences persistence")

d = {}
prefs.set_active_tts(d, "Kokoro")  # mixed case -> normalised
check("set/get active_tts round-trips (lowercased)", prefs.get_active_tts(d) == "kokoro", d)
prefs.set_kokoro_voice(d, "am_adam")
check("set/get kokoro_voice round-trips", prefs.get_kokoro_voice(d) == "am_adam", d)
check("get_active_tts on empty prefs returns None", prefs.get_active_tts({}) is None)

# The real disk path (under temp) should have been written by the cfg setters.
saved = prefs.load_prefs()
check("active_tts persisted to disk", saved.get("active_tts") == "edge_tts", saved.get("active_tts"))
check("kokoro_voice persisted to disk", saved.get("kokoro_voice") == "bm_george", saved.get("kokoro_voice"))


# ── Summary ────────────────────────────────────────────────────────────────────
print()
if FAILURES:
    print(f"FAILED: {len(FAILURES)} check(s) — {', '.join(FAILURES)}")
    sys.exit(1)
print("All Kokoro TTS checks passed.")
