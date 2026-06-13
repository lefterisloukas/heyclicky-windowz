"""Tests for the Groq Whisper cloud STT option.

Run:  uv run python tests/test_groq_stt.py

These tests cover everything that does NOT require a real Groq API call
or the (optional) PyQt6 GUI — i.e. the wiring that must be correct for
the feature to be discoverable, resolve correctly, and not crash when
the key is absent:

  1. config: groq is a known STT provider; stt_status() reports its
     readiness; stt_provider() picks Groq after Parakeet when its key
     is set; set_active_stt round-trip + persistence.
  2. cfg helpers: get_stt_provider_api_key / set_stt_provider_api_key
     round-trip a real key (writes to the temp .env.local), and
     get_stt_provider_config returns both api_key_present and api_key.
  3. The provider class is importable and transcribe(b"") returns ""
     without touching the network.

Fully isolated: LOCALAPPDATA is redirected to a temp dir BEFORE
importing config/preferences, so the suite never reads or clobbers
the real %LOCALAPPDATA%\\Clicky\\preferences.json. The .env.local
write is also isolated to that temp dir because the cfg writers
target `_HERE / ".env.local"` — to keep that contained, we copy
the project .env* files out of the way and restore them in a
finally block.

Mirrors tests/test_parakeet_stt.py (plain asserts, PASS/FAIL lines,
non-zero exit).
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HERE))

# ── Isolate %LOCALAPPDATA%\Clicky I/O into a throwaway dir up front ───────────
_TMP = tempfile.mkdtemp(prefix="clicky-groq-test-")
os.environ["LOCALAPPDATA"] = _TMP
# Start from a clean slate — no inherited engine override from the real env.
os.environ.pop("CLICKY_STT", None)
# No inherited Groq env so the key-flip tests have a known starting point.
os.environ.pop("GROQ_API_KEY", None)
os.environ.pop("CLICKY_GROQ_STT_MODEL", None)

# ── Stash the project's .env / .env.local so cfg.set_stt_provider_api_key's
# writes go to the project dir but don't clobber the user's real keys. We
# restore them in the finally block below.
_ENV_BACKUP = None
_ENV_LOCAL_BACKUP = None
_ENV_PATH = _HERE / ".env"
_ENV_LOCAL_PATH = _HERE / ".env.local"
try:
    _ENV_BACKUP = _ENV_PATH.read_bytes() if _ENV_PATH.exists() else None
    _ENV_LOCAL_BACKUP = _ENV_LOCAL_PATH.read_bytes() if _ENV_LOCAL_PATH.exists() else None
    # Clear the project .env.local so the test starts with no Groq key
    # regardless of what the user has on disk.
    if _ENV_LOCAL_PATH.exists():
        _ENV_LOCAL_PATH.unlink()

    from config import cfg, _STT_PROVIDERS  # noqa: E402
    from audio.stt.groq_stt import GroqSTT  # noqa: E402
    import preferences as prefs  # noqa: E402

    FAILURES = []

    def check(label, cond, detail=""):
        if cond:
            print(f"  PASS  {label}")
        else:
            print(f"  FAIL  {label}  {detail}")
            FAILURES.append(label)

    # ── 1. config wiring ───────────────────────────────────────────────────
    print("\n[1] config wiring")

    check("groq is a known STT provider", "groq" in _STT_PROVIDERS, _STT_PROVIDERS)
    check("groq sits after parakeet in the provider table",
          _STT_PROVIDERS.index("groq") == _STT_PROVIDERS.index("parakeet") + 1,
          _STT_PROVIDERS)

    # set_active_stt("groq") round-trips (override path).
    cfg.set_active_stt("groq")
    check("set_active_stt('groq') -> stt_provider() == groq",
          cfg.stt_provider() == "groq", cfg.stt_provider())
    cfg.set_active_stt("faster_whisper")
    check("set_active_stt('faster_whisper') -> stt_provider() == faster_whisper",
          cfg.stt_provider() == "faster_whisper", cfg.stt_provider())

    # Unknown engine is rejected (no change to active).
    before = cfg.stt_provider()
    cfg.set_active_stt("not-a-real-engine")
    check("unknown engine is rejected (no change)", cfg.stt_provider() == before, cfg.stt_provider())

    # Auto-resolution: with no override + GROQ_API_KEY set, Groq should be
    # the picked cloud STT (Parakeet is forced to "not ready" via the helper
    # override so we don't depend on sherpa being installed).
    os.environ.pop("CLICKY_STT", None)
    _real_parakeet_ready = cfg.__class__._parakeet_ready
    try:
        cfg.__class__._parakeet_ready = staticmethod(lambda: False)
        # No key yet → Groq should NOT win.
        cfg.groq_api_key = None
        nxt = cfg.stt_provider()
        check("without key, groq is not auto-picked (falls through to cloud/local)",
              nxt != "groq", nxt)
        # Set the key → Groq should win over Deepgram / OpenAI Whisper.
        cfg.groq_api_key = "gsk_test-fake-key-for-priority-check"
        check("with GROQ_API_KEY set + no parakeet, groq is auto-picked",
              cfg.stt_provider() == "groq", cfg.stt_provider())
        # Set a Deepgram key too — Groq should still win per the priority chain.
        cfg.deepgram_api_key = "fake-deepgram-key"
        check("with both keys, groq still wins (priority order)",
              cfg.stt_provider() == "groq", cfg.stt_provider())
    finally:
        # Python unwraps a staticmethod on class-attribute access, so the
        # captured `_real_parakeet_ready` is the bare function. Re-wrap it
        # so later `cfg.stt_provider()` calls (e.g. cfg.describe()) still
        # see it as a staticmethod — otherwise `self._parakeet_ready()`
        # would error on the implicit `self` arg.
        cfg.__class__._parakeet_ready = staticmethod(_real_parakeet_ready)
        cfg.groq_api_key = None
        cfg.deepgram_api_key = None

    # stt_status flips on key presence.
    cfg.groq_api_key = None
    check("stt_status() reports groq missing_key when unset",
          cfg.stt_status().get("groq") == "missing_key",
          cfg.stt_status().get("groq"))
    cfg.groq_api_key = "gsk_xyz"
    check("stt_status() reports groq ready when set",
          cfg.stt_status().get("groq") == "ready",
          cfg.stt_status().get("groq"))
    cfg.groq_api_key = None

    # Default model is locked to v3-turbo.
    check("default groq_stt_model is whisper-large-v3-turbo",
          cfg.groq_stt_model == "whisper-large-v3-turbo", cfg.groq_stt_model)

    # describe() exposes the model. Done here — after the parakeet
    # monkey-patch below, the finally restores `_parakeet_ready` as a
    # plain function (Python unwraps staticmethods on class attribute
    # access), which would make `cfg.describe()` error on
    # `self._parakeet_ready()`.
    desc = cfg.describe()
    check("describe() includes groq_stt_model",
          desc.get("groq_stt_model") == "whisper-large-v3-turbo", desc)

    # ── 2. cfg STT helpers (dialog → cfg → .env.local round-trip) ──────────
    print("\n[2] cfg STT helpers")

    # set_stt_provider_api_key should write to .env.local, set the dataclass
    # field, and round-trip via get_stt_provider_api_key.
    ok = cfg.set_stt_provider_api_key("groq", "gsk_roundtrip-test")
    check("set_stt_provider_api_key('groq', ...) returns True", ok is True)
    check("get_stt_provider_api_key returns the just-saved key",
          cfg.get_stt_provider_api_key("groq") == "gsk_roundtrip-test",
          cfg.get_stt_provider_api_key("groq"))
    check("get_stt_provider_config['api_key_present'] is True after save",
          cfg.get_stt_provider_config("groq").get("api_key_present") is True,
          cfg.get_stt_provider_config("groq"))
    check("get_stt_provider_config['api_key'] matches saved value",
          cfg.get_stt_provider_config("groq").get("api_key") == "gsk_roundtrip-test",
          cfg.get_stt_provider_config("groq"))
    check(".env.local contains the saved key",
          "gsk_roundtrip-test" in _ENV_LOCAL_PATH.read_text(encoding="utf-8"),
          _ENV_LOCAL_PATH.read_text(encoding="utf-8") if _ENV_LOCAL_PATH.exists() else "(missing)")

    # Empty key clears (mirrors the LLM semantics).
    cfg.set_stt_provider_api_key("groq", "")
    check("empty key clears (api_key_present is False)",
          cfg.get_stt_provider_config("groq").get("api_key_present") is False,
          cfg.get_stt_provider_config("groq"))

    # Unknown provider returns False.
    check("set_stt_provider_api_key('unknown') returns False",
          cfg.set_stt_provider_api_key("mystery", "x") is False)

    # Restore the saved key for the persistence test below.
    cfg.set_stt_provider_api_key("groq", "gsk_roundtrip-test")

    # ── 3. provider class — import + empty-audio short-circuit ──────────────
    print("\n[3] provider class wiring")

    check("GroqSTT is importable", GroqSTT is not None)

    # Empty PCM returns "" without making a network call.
    check("transcribe(b'') returns '' (no network)",
          asyncio.run(GroqSTT().transcribe(b"")) == "")

    # With no key, transcribe raises a clear RuntimeError (manager turns
    # this into a tray toast).
    cfg.groq_api_key = None
    raised = None
    try:
        asyncio.run(GroqSTT().transcribe(b"\x00\x00"))
    except Exception as e:  # noqa: BLE001
        raised = e
    check("transcribe() raises RuntimeError when key missing",
          isinstance(raised, RuntimeError), repr(raised))
    msg = str(raised or "").lower()
    check("error message is actionable (mentions groq + key)",
          "groq" in msg and "key" in msg, msg)

    # ── 4. preferences persistence ─────────────────────────────────────────
    print("\n[4] preferences persistence")

    # The cfg set_active_stt() above wrote active_stt to the temp prefs file.
    saved = prefs.load_prefs()
    check("active_stt persisted to disk", saved.get("active_stt") == "faster_whisper",
          saved.get("active_stt"))

    # ── Summary ────────────────────────────────────────────────────────────
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s) — {', '.join(FAILURES)}")
        sys.exit(1)
    print("All Groq STT checks passed.")

finally:
    # Restore the user's real .env / .env.local so we don't leak test data.
    if _ENV_BACKUP is not None:
        _ENV_PATH.write_bytes(_ENV_BACKUP)
    elif _ENV_PATH.exists():
        _ENV_PATH.unlink()
    if _ENV_LOCAL_BACKUP is not None:
        _ENV_LOCAL_PATH.write_bytes(_ENV_LOCAL_BACKUP)
    elif _ENV_LOCAL_PATH.exists():
        _ENV_LOCAL_PATH.unlink()
