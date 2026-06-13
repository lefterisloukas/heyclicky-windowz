"""Persistent user preferences for Clicky.

Stores the user's last-used LLM provider, the per-provider model choice,
and the boolean state of every tray toggle so they survive across
restarts. Lives at %LOCALAPPDATA%\\Clicky\\preferences.json.

Design notes:
- Atomic writes: write to preferences.json.tmp in the same dir then
  Path.replace onto the final name. On Windows, Path.replace overwrites
  the target atomically (since Python 3.3) so a crash mid-write can
  never leave a half-written JSON.
- Corrupt or missing file is non-fatal: load_prefs() returns {} and
  callers fall back to defaults.
- Saves are best-effort. A failing disk write must never crash the tray.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

_log = logging.getLogger("clicky.preferences")


def prefs_path() -> Path:
    """Return the path to preferences.json, creating the parent dir if needed."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    p = Path(base) / "Clicky" / "preferences.json"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        _log.warning("Could not create %s: %s", p.parent, e)
    return p


def load_prefs() -> dict:
    """Return the saved preferences dict, or {} on missing/corrupt file."""
    path = prefs_path()
    try:
        if not path.exists():
            return {}
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            _log.warning("preferences.json root is not a dict, ignoring")
            return {}
        return data
    except (OSError, json.JSONDecodeError) as e:
        _log.warning("Could not read preferences.json (%s), ignoring", e)
        return {}


def save_prefs(d: dict) -> None:
    """Atomically write preferences.json. Best-effort — never raises."""
    path = prefs_path()
    try:
        parent = path.parent
        # NamedTemporaryFile with delete=False so we control the rename.
        fd, tmp_name = tempfile.mkstemp(
            prefix="preferences.", suffix=".json.tmp", dir=str(parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(d, f, indent=2, sort_keys=True)
                f.write("\n")
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        os.replace(tmp_name, path)
    except OSError as e:
        _log.warning("Could not write preferences.json: %s", e)


# ── Tiny typed helpers ───────────────────────────────────────────────────────
# These keep callers from having to know the exact JSON shape and let us
# change the schema later without touching every call site.

_DEFAULT_TOGGLES: dict[str, bool] = {
    "web_search": True,
    "wake_word":  True,
    "slow_mode":  False,
    "quiz_mode":  False,
    "privacy":    True,
    "code_mode":  True,
    "multilang":  True,
    "journal":    True,
    "ocr":        True,
}


def get_active_llm(prefs: dict) -> str | None:
    v = prefs.get("active_llm")
    return v if isinstance(v, str) and v.strip() else None


def get_provider_model(prefs: dict, provider: str) -> str | None:
    models = prefs.get("models")
    if not isinstance(models, dict):
        return None
    v = models.get(provider.lower())
    return v if isinstance(v, str) and v.strip() else None


def get_toggle(prefs: dict, key: str) -> bool:
    toggles = prefs.get("toggles")
    if not isinstance(toggles, dict):
        return _DEFAULT_TOGGLES.get(key, False)
    v = toggles.get(key)
    if isinstance(v, bool):
        return v
    return _DEFAULT_TOGGLES.get(key, False)


def set_toggle(d: dict, key: str, value: bool) -> None:
    toggles = d.setdefault("toggles", {})
    if isinstance(toggles, dict):
        toggles[key] = bool(value)


def set_active_llm(d: dict, name: str) -> None:
    d["active_llm"] = (name or "").strip().lower()


def set_provider_model(d: dict, provider: str, model: str) -> None:
    models = d.setdefault("models", {})
    if isinstance(models, dict):
        models[provider.lower()] = (model or "").strip()


def get_active_tts(prefs: dict) -> str | None:
    """The user's last-chosen TTS engine (edge_tts / kokoro / openai / elevenlabs)."""
    v = prefs.get("active_tts")
    return v if isinstance(v, str) and v.strip() else None


def set_active_tts(d: dict, name: str) -> None:
    d["active_tts"] = (name or "").strip().lower()


def get_active_stt(prefs: dict) -> str | None:
    """The user's last-chosen STT engine (parakeet / deepgram / openai / whisper_cpp / faster_whisper)."""
    v = prefs.get("active_stt")
    return v if isinstance(v, str) and v.strip() else None


def set_active_stt(d: dict, name: str) -> None:
    d["active_stt"] = (name or "").strip().lower()


def get_kokoro_voice(prefs: dict) -> str | None:
    v = prefs.get("kokoro_voice")
    return v if isinstance(v, str) and v.strip() else None


def set_kokoro_voice(d: dict, voice: str) -> None:
    d["kokoro_voice"] = (voice or "").strip()
