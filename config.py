import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv

from preferences import (
    get_active_llm as _prefs_get_active_llm,
    get_active_stt as _prefs_get_active_stt,
    get_active_tts as _prefs_get_active_tts,
    get_kokoro_voice as _prefs_get_kokoro_voice,
    get_provider_model as _prefs_get_provider_model,
    load_prefs as _prefs_load,
    save_prefs as _prefs_save,
    set_active_llm as _prefs_set_active_llm,
    set_active_stt as _prefs_set_active_stt,
    set_active_tts as _prefs_set_active_tts,
    set_kokoro_voice as _prefs_set_kokoro_voice,
    set_provider_model as _prefs_set_provider_model,
)

# The TTS engines the tray + tts_provider() know about. edge_tts is the free
# online default; kokoro is the offline local alternative; openai / elevenlabs
# are key-gated premium options.
_TTS_PROVIDERS = ("edge_tts", "kokoro", "openai", "elevenlabs")

# The STT engines the tray + stt_provider() know about. parakeet is the offline
# local default (when ready); groq is the fast cloud Whisper lane; faster_whisper
# is the always-available fallback.
_STT_PROVIDERS = ("parakeet", "groq", "deepgram", "openai", "whisper_cpp", "faster_whisper")

# Per-STT-provider env-var name for the API key. Used by
# `set_stt_provider_api_key` / `get_stt_provider_api_key` so the STT
# setup dialog can round-trip a real key through `.env.local` and the
# running process without each call site knowing the env name.
_STT_KEY_ENV: dict[str, str] = {
    "groq": "GROQ_API_KEY",
}

# Load env files in priority order. .env.local overrides .env (Next.js convention,
# which is how many users — including this one — keep their real keys).
_HERE = Path(__file__).parent
for _name in (".env", ".env.local"):
    _p = _HERE / _name
    if _p.exists():
        load_dotenv(_p, override=True)


# ── .env.local writer (used by the tray setup dialog) ───────────────────────
# The dialog edits `.env.local` (NOT `.env`) so the user's real keys never
# land in a committed file. We replace the matching KEY=... line if present
# and append otherwise. Values are quoted defensively in case they contain
# `=` or whitespace.

def _env_local_path() -> Path:
    return _HERE / ".env.local"


def _set_env_local(key: str, value: str) -> None:
    """Write/replace a single KEY=value line in `.env.local`. Creates the
    file if it doesn't exist. No-op if the key has no env mapping (Copilot
    uses OAuth, Ollama uses OLLAMA_HOST etc.)."""
    if not key:
        return
    p = _env_local_path()
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    prefix = f"{key}="
    out_lines: list[str] = []
    replaced = False
    for line in lines:
        stripped = line.lstrip()
        # Match "KEY=" (allow leading whitespace / `export `). Don't touch
        # commented-out lines so the user can leave themselves a hint.
        if not replaced and (
            stripped.startswith(prefix)
            or stripped.startswith(f"export {prefix}")
        ):
            out_lines.append(f'{key}="{value}"')
            replaced = True
        else:
            out_lines.append(line)
    if not replaced:
        out_lines.append(f'{key}="{value}"')
    p.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    # Make the new value visible to the running process immediately.
    os.environ[key] = value


# ── Saved-preferences → env-var bridge ───────────────────────────────────────
# The active LLM / model env vars (CLICKY_ACTIVE_LLM, CLICKY_OPENCODE_MODEL,
# CLICKY_OLLAMA_*) are read by llm_provider() / get_*_model() at the moment of
# decision. Hydrating them here — at module import, before any caller can ask
# "which provider is active?" — means the existing call sites work unchanged.

# Provider key ↔ (prefs key, env-var name). Used both for hydration and for the
# generic set_provider_model() helper below.
_PROVIDER_KEYS = ("claude", "openai", "gemini", "opencode", "copilot", "ollama")

# Vendor landing pages for "Get your key" links in the setup dialog.
_VENDOR_KEY_URL = {
    "claude":  "https://console.anthropic.com/settings/keys",
    "openai":  "https://platform.openai.com/api-keys",
    "gemini":  "https://aistudio.google.com/apikey",
    "opencode": "https://opencode.ai",
}

# Hardcoded model defaults — used by the setup dialog (and as a last-ditch
# fallback when no model is set anywhere).
_PROVIDER_MODEL_DEFAULT = {
    "claude":   "claude-sonnet-4-5",
    "openai":   "gpt-4o",
    "gemini":   "gemini-2.5-flash",
    "opencode": "kimi-k2.6",
}


def _parse_float(raw: str | None, default: float) -> float:
    """Lenient float parse for env knobs — a typo can never crash startup."""
    try:
        v = float((raw or "").strip())
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def _provider_env(provider: str) -> str:
    return f"CLICKY_{(provider or '').strip().upper()}_MODEL"


def _provider_key_env(provider: str) -> str | None:
    """The env-var name where this provider's API key lives (None = no env key)."""
    return {
        "claude":   "ANTHROPIC_API_KEY",
        "openai":   "OPENAI_API_KEY",
        "gemini":   "GOOGLE_API_KEY",
        "opencode": "OPENCODE_API_KEY",
    }.get((provider or "").strip().lower())


def _provider_base_url_env(provider: str) -> str | None:
    """Env-var name for this provider's base URL (None = not configurable)."""
    return {
        "openai":   "OPENAI_BASE_URL",
        "opencode": "OPENCODE_BASE_URL",
    }.get((provider or "").strip().lower())


def _hydrate_from_prefs() -> None:
    prefs = _prefs_load()
    name = _prefs_get_active_llm(prefs)
    if name:
        os.environ["CLICKY_ACTIVE_LLM"] = name.lower()
    for prov in _PROVIDER_KEYS:
        m = _prefs_get_provider_model(prefs, prov)
        if m:
            os.environ[_provider_env(prov)] = m
    for kind, env_key in (
        ("vision", "CLICKY_OLLAMA_VISION_MODEL"),
        ("text",   "CLICKY_OLLAMA_TEXT_MODEL"),
    ):
        m = _prefs_get_provider_model(prefs, f"ollama_{kind}")
        if m:
            os.environ[env_key] = m
    # TTS engine + Kokoro voice — read by tts_provider() / the Kokoro provider
    # at the moment of decision, same as the LLM knobs above.
    tts = _prefs_get_active_tts(prefs)
    if tts:
        os.environ["CLICKY_TTS"] = tts.lower()
    kvoice = _prefs_get_kokoro_voice(prefs)
    if kvoice:
        os.environ["CLICKY_KOKORO_VOICE"] = kvoice
    # STT engine — read by stt_provider() at the moment of decision.
    stt = _prefs_get_active_stt(prefs)
    if stt:
        os.environ["CLICKY_STT"] = stt.lower()


_hydrate_from_prefs()


@dataclass
class Config:
    # LLM
    anthropic_api_key: Optional[str] = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY") or None)
    openai_api_key: Optional[str] = field(default_factory=lambda: os.getenv("OPENAI_API_KEY") or None)
    google_api_key: Optional[str] = field(default_factory=lambda: os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or None)
    # OpenCode (opencode.ai Zen/Go gateway — OpenAI-compatible).
    # Default base URL is the Go flat-rate plan; pay-per-token users set
    # OPENCODE_BASE_URL=https://opencode.ai/zen/v1 (same API shape).
    opencode_api_key: Optional[str] = field(default_factory=lambda: os.getenv("OPENCODE_API_KEY") or None)
    opencode_base_url: str = field(default_factory=lambda: os.getenv("OPENCODE_BASE_URL") or "https://opencode.ai/zen/go/v1")
    opencode_model: str = field(default_factory=lambda: os.getenv("OPENCODE_MODEL", "kimi-k2.6"))
    ollama_host: str = field(default_factory=lambda: os.getenv("OLLAMA_HOST", "http://localhost:11434"))
    # Legacy single-model knob — still respected as a fallback for both slots
    # below. New users should prefer OLLAMA_VISION_MODEL / OLLAMA_TEXT_MODEL.
    ollama_model: str = field(default_factory=lambda: os.getenv("OLLAMA_MODEL", "llama3.2-vision"))
    # Two-slot model selection: vision = screen-aware queries, text = Code Mode
    # / journal Q&A / no-screenshot replies. Either can be overridden at runtime
    # via cfg.set_ollama_model("vision"|"text", name).
    ollama_vision_model: str = field(default_factory=lambda: os.getenv("OLLAMA_VISION_MODEL", "") or os.getenv("OLLAMA_MODEL", "llama3.2-vision"))
    ollama_text_model:   str = field(default_factory=lambda: os.getenv("OLLAMA_TEXT_MODEL", "") or "llama3.2:3b")

    # STT
    deepgram_api_key: Optional[str] = field(default_factory=lambda: os.getenv("DEEPGRAM_API_KEY") or None)
    # Groq STT — fast cloud Whisper lane. Key goes in GROQ_API_KEY. The model
    # id is env-overridable (CLICKY_GROQ_STT_MODEL) but defaults to v3-turbo
    # per the integration choice — see audio/stt/groq_stt.py for the rationale.
    groq_api_key: Optional[str] = field(default_factory=lambda: os.getenv("GROQ_API_KEY") or None)
    groq_stt_model: str = field(
        default_factory=lambda: os.getenv("CLICKY_GROQ_STT_MODEL", "") or "whisper-large-v3-turbo"
    )
    whisper_model: str = field(default_factory=lambda: os.getenv("WHISPER_MODEL", "base"))

    # TTS
    elevenlabs_api_key: Optional[str] = field(default_factory=lambda: os.getenv("ELEVENLABS_API_KEY") or None)
    elevenlabs_voice_id: str = field(default_factory=lambda: os.getenv("ELEVENLABS_VOICE_ID", ""))
    # Kokoro — offline neural TTS (no key). Voice id + playback speed.
    kokoro_voice: str = field(default_factory=lambda: os.getenv("CLICKY_KOKORO_VOICE", "") or "af_heart")
    kokoro_speed: float = field(default_factory=lambda: _parse_float(os.getenv("CLICKY_KOKORO_SPEED"), 1.0))

    # Search
    tavily_api_key: Optional[str] = field(default_factory=lambda: os.getenv("TAVILY_API_KEY") or None)

    # App
    hotkey: str = field(default_factory=lambda: os.getenv("CLICKY_HOTKEY", "ctrl+alt+space"))

    def llm_provider(self) -> str:
        """Returns the active LLM provider (runtime override > priority chain).

        Priority chain: Claude > OpenAI > GitHub Copilot > Gemini > OpenCode
        > Ollama.
        """
        override = os.environ.get("CLICKY_ACTIVE_LLM", "").strip().lower()
        if override in self.available_llm_providers():
            return override
        if self.anthropic_api_key:
            return "claude"
        if self.openai_api_key:
            return "openai"
        try:
            from ai.github_copilot_provider import is_authenticated as _gh_ok
            if _gh_ok():
                return "copilot"
        except Exception:
            pass
        if self.google_api_key:
            return "gemini"
        if self.opencode_api_key:
            return "opencode"
        return "ollama"

    def available_llm_providers(self) -> list[str]:
        """All providers the user can switch to right now.

        NOTE: This is a "ready-only" view — providers missing a key are
        excluded. The tray's Model submenu wants the *full* picture, so it
        iterates `provider_status()` instead. Kept here because the runtime
        `CLICKY_ACTIVE_LLM` override check at the top of `llm_provider()`
        shouldn't accept overrides to a not-yet-configured provider.
        """
        return [n for n, s in self.provider_status().items() if s == "ready"]

    def provider_status(self) -> dict[str, str]:
        """Per-provider status for the tray Model submenu.

        Returns the full set of known providers in display order, mapped to
        one of:
          - "ready"        → key is present, can be used right now
          - "missing_key"  → cloud provider, but the API key isn't set
          - "needs_daemon" → local provider (Ollama) but the daemon isn't
                              running on `OLLAMA_HOST`
        The tray renders an indicator + hint per status, and routes
        `missing_key` clicks to the setup dialog (not the bare provider
        switch). That way the tray is the front door — the user never has
        to edit `.env` to add a provider.
        """
        out: dict[str, str] = {}
        out["claude"] = "ready" if self.anthropic_api_key else "missing_key"
        out["openai"] = "ready" if self.openai_api_key else "missing_key"
        try:
            from ai.github_copilot_provider import is_authenticated as _gh_ok
            out["copilot"] = "ready" if _gh_ok() else "missing_key"
        except Exception:
            out["copilot"] = "missing_key"
        out["gemini"]   = "ready" if self.google_api_key else "missing_key"
        out["opencode"] = "ready" if self.opencode_api_key else "missing_key"
        # Ollama: always "ready" in the menu — we deliberately do NOT call
        # `is_ollama_running()` here. That helper does a blocking HTTP GET
        # with a 1.5s timeout, and `provider_status()` is reached on the
        # LLM query hot path (via `llm_provider()` → `available_llm_providers()`).
        # Doing the check there would add 1.5s to every query when the
        # daemon is down. The actual "Ollama isn't running" error is
        # surfaced lazily — at query time by the Ollama provider itself,
        # and by `companion_manager.refresh_ollama_models` when the user
        # picks it from the tray. The tray shows `● ollama` regardless;
        # clicking it is safe.
        out["ollama"] = "ready"
        return out

    def set_active_llm(self, name: str) -> None:
        """Runtime switch — next query uses this provider."""
        os.environ["CLICKY_ACTIVE_LLM"] = name.lower()
        prefs = _prefs_load()
        _prefs_set_active_llm(prefs, name)
        _prefs_save(prefs)

    def stt_provider(self) -> str:
        # Explicit choice (tray / env) wins. An explicit parakeet is honored even
        # if the model isn't downloaded yet — the provider/manager handle the
        # one-time download + toast, so we never silently substitute against a
        # deliberate pick.
        forced = os.getenv("CLICKY_STT", "").strip().lower()
        if forced in _STT_PROVIDERS:
            return forced
        # Parakeet is the default when it's actually ready (package + model on
        # disk) — it beats cloud too (offline, free, nothing leaves the machine).
        # Before the user opts in (which triggers the download), it isn't ready,
        # so we fall through to the existing chain and the app works out of the box.
        if self._parakeet_ready():
            return "parakeet"
        # Groq is the fastest cloud Whisper lane (~216× real-time on v3-turbo)
        # so it beats Deepgram/OpenAI Whisper on latency. Slot it ahead of the
        # other cloud keys so a saved GROQ_API_KEY flips dictation onto Groq
        # automatically — the user can always override from the tray.
        if self.groq_api_key:
            return "groq"
        if self.deepgram_api_key:
            return "deepgram"
        if self.openai_api_key:
            return "openai"
        # Prefer whisper.cpp (GPU-accelerated, same engine as Handy) when the
        # pywhispercpp package is installed; otherwise fall back to faster-whisper.
        try:
            import pywhispercpp  # noqa: F401
            return "whisper_cpp"
        except ImportError:
            return "faster_whisper"

    @staticmethod
    def _parakeet_ready() -> bool:
        """True only when the sherpa-onnx package AND the model files are present.
        Cheap — never imports onnxruntime/sherpa (find_spec + file checks)."""
        try:
            from audio.stt.parakeet_stt import is_available, models_present
            return is_available() and models_present()
        except Exception:
            return False

    def set_active_stt(self, name: str) -> None:
        """Runtime switch of the dictation engine. Next utterance uses it.
        No restart — the manager drops its cached provider on switch."""
        n = (name or "").strip().lower()
        if n not in _STT_PROVIDERS:
            return
        os.environ["CLICKY_STT"] = n
        prefs = _prefs_load()
        _prefs_set_active_stt(prefs, n)
        _prefs_save(prefs)

    def stt_status(self) -> dict:
        """Per-engine readiness for the tray Dictation submenu. Mirrors
        tts_status(). Cheap — never imports onnxruntime/sherpa.

          parakeet:            'ready' | 'needs_download' | 'needs_install'
          faster_whisper:      always 'ready' (bundled dependency)
          whisper_cpp:         'ready' if pywhispercpp installed else 'needs_install'
          deepgram / openai:   'ready' if key present else 'missing_key'
        """
        out = {}
        try:
            from audio.stt.parakeet_stt import is_available, models_present
            if not is_available():
                out["parakeet"] = "needs_install"
            elif not models_present():
                out["parakeet"] = "needs_download"
            else:
                out["parakeet"] = "ready"
        except Exception:
            out["parakeet"] = "needs_install"
        out["faster_whisper"] = "ready"
        try:
            import pywhispercpp  # noqa: F401
            out["whisper_cpp"] = "ready"
        except ImportError:
            out["whisper_cpp"] = "needs_install"
        out["deepgram"] = "ready" if self.deepgram_api_key else "missing_key"
        out["openai"]   = "ready" if self.openai_api_key else "missing_key"
        out["groq"]     = "ready" if self.groq_api_key else "missing_key"
        return out

    def tts_provider(self) -> str:
        # Explicit choice (tray / env) wins over the key-based fallback so the
        # user can force Kokoro or Edge even when a premium key is present.
        forced = os.getenv("CLICKY_TTS", "").strip().lower()
        if forced in _TTS_PROVIDERS:
            return forced
        if self.elevenlabs_api_key:
            return "elevenlabs"
        if self.openai_api_key:
            return "openai"
        return "edge_tts"

    def set_active_tts(self, name: str) -> None:
        """Runtime switch of the spoken-voice engine. Next utterance uses it.
        No restart — the manager drops its cached provider on switch."""
        n = (name or "").strip().lower()
        if n not in _TTS_PROVIDERS:
            return
        os.environ["CLICKY_TTS"] = n
        prefs = _prefs_load()
        _prefs_set_active_tts(prefs, n)
        _prefs_save(prefs)

    def set_kokoro_voice(self, voice: str) -> None:
        """Runtime switch of the Kokoro voice id. Persists across restarts."""
        v = (voice or "").strip()
        os.environ["CLICKY_KOKORO_VOICE"] = v
        self.kokoro_voice = v or "af_heart"
        prefs = _prefs_load()
        _prefs_set_kokoro_voice(prefs, v)
        _prefs_save(prefs)

    def tts_status(self) -> dict:
        """Per-engine readiness for the tray Voice submenu. Mirrors
        provider_status() for LLMs. Cheap — never imports onnxruntime.

          edge_tts:           always 'ready' (free, no key, no install)
          kokoro:             'ready' | 'needs_download' | 'needs_install'
          openai / elevenlabs:'ready' if key present else 'missing_key'
        """
        out = {"edge_tts": "ready"}
        try:
            from audio.tts.kokoro_tts_provider import is_available, models_present
            if not is_available():
                out["kokoro"] = "needs_install"
            elif not models_present():
                out["kokoro"] = "needs_download"
            else:
                out["kokoro"] = "ready"
        except Exception:
            out["kokoro"] = "needs_install"
        out["openai"]     = "ready" if self.openai_api_key else "missing_key"
        out["elevenlabs"] = "ready" if self.elevenlabs_api_key else "missing_key"
        return out

    def search_provider(self) -> str:
        if self.tavily_api_key:
            return "tavily"
        return "duckduckgo"

    def describe(self) -> dict:
        """Human-readable summary of active providers for the setup panel."""
        return {
            "llm": self.llm_provider(),
            "stt": self.stt_provider(),
            "tts": self.tts_provider(),
            "kokoro_voice": self.kokoro_voice,
            "search": self.search_provider(),
            "ollama_model": self.ollama_model,
            "ollama_vision_model": self.get_ollama_model("vision"),
            "ollama_text_model":   self.get_ollama_model("text"),
            "opencode_model": self.get_opencode_model(),
            "opencode_base_url": self.opencode_base_url,
            "groq_stt_model": self.groq_stt_model,
        }

    # ── OpenCode runtime model selection ─────────────────────────────────

    def get_opencode_model(self) -> str:
        """Active OpenCode model (runtime override > OPENCODE_MODEL > default)."""
        runtime = os.environ.get("CLICKY_OPENCODE_MODEL", "").strip()
        return runtime or self.opencode_model

    def set_opencode_model(self, name: str) -> None:
        """Runtime switch — next query uses this model. No restart needed."""
        os.environ["CLICKY_OPENCODE_MODEL"] = (name or "").strip()
        if name:
            self.opencode_model = name
        prefs = _prefs_load()
        _prefs_set_provider_model(prefs, "opencode", name)
        _prefs_save(prefs)

    # ── Ollama runtime model selection ───────────────────────────────────

    def get_ollama_model(self, kind: str = "vision") -> str:
        """Return the active model for the given kind ("vision" | "text").

        Reads runtime override from CLICKY_OLLAMA_VISION_MODEL /
        CLICKY_OLLAMA_TEXT_MODEL first, then the dataclass field, then the
        legacy single-model knob.
        """
        env_key = "CLICKY_OLLAMA_VISION_MODEL" if kind == "vision" else "CLICKY_OLLAMA_TEXT_MODEL"
        runtime = os.environ.get(env_key, "").strip()
        if runtime:
            return runtime
        return self.ollama_vision_model if kind == "vision" else self.ollama_text_model

    def set_ollama_model(self, kind: str, name: str) -> None:
        """Runtime switch for vision/text Ollama model. Persists for the session."""
        if kind not in ("vision", "text"):
            return
        env_key = "CLICKY_OLLAMA_VISION_MODEL" if kind == "vision" else "CLICKY_OLLAMA_TEXT_MODEL"
        os.environ[env_key] = (name or "").strip()
        # Mirror onto the dataclass so describe() picks it up immediately
        if kind == "vision":
            self.ollama_vision_model = name
        else:
            self.ollama_text_model = name
        prefs = _prefs_load()
        _prefs_set_provider_model(prefs, f"ollama_{kind}", name)
        _prefs_save(prefs)

    # ── Generic per-provider model setter (used by the panel dropdown) ─────

    def set_provider_model(self, provider: str, model: str) -> None:
        """Runtime switch for the active model of any provider.

        Used by the panel's model dropdown — providers whose model name is
        not exposed in the tray (claude / openai / gemini / copilot) go
        through here. Persists to preferences.json so the choice survives
        a restart.
        """
        prov = (provider or "").strip().lower()
        if prov not in _PROVIDER_KEYS:
            return
        os.environ[_provider_env(prov)] = (model or "").strip()
        prefs = _prefs_load()
        _prefs_set_provider_model(prefs, prov, model)
        _prefs_save(prefs)

    def get_provider_model(self, provider: str) -> str:
        """Active model for `provider` (runtime override > saved prefs > dataclass)."""
        prov = (provider or "").strip().lower()
        runtime = os.environ.get(_provider_env(prov), "").strip()
        if runtime:
            return runtime
        # Fall back to the dataclass field where applicable.
        if prov == "opencode":
            return self.opencode_model
        if prov == "ollama":
            return self.ollama_model
        return ""

    # ── Per-provider API-key + base-URL editing (used by the tray setup dialog)

    def get_provider_config(self, provider: str) -> dict:
        """Snapshot of a provider's current config — for pre-filling the
        setup dialog on reconfigure. Keys: `api_key_present` (bool, never
        the actual key), `base_url`, `model`, `vendor_key_url`."""
        prov = (provider or "").strip().lower()
        base_env = _provider_base_url_env(prov)
        return {
            "api_key_present": bool({
                "claude":   self.anthropic_api_key,
                "openai":   self.openai_api_key,
                "gemini":   self.google_api_key,
                "opencode": self.opencode_api_key,
            }.get(prov)),
            "base_url": (os.environ.get(base_env, "").strip() if base_env else ""),
            "model":    self.get_provider_model(prov)
                        or _PROVIDER_MODEL_DEFAULT.get(prov, ""),
            "vendor_key_url": _VENDOR_KEY_URL.get(prov, ""),
        }

    def set_provider_api_key(self, provider: str, key: str) -> bool:
        """Save an API key to `.env.local` and re-hydrate the dataclass field.

        Returns True on success, False if the provider has no env-key
        mapping (Copilot, Ollama). The dialog clears the key when the user
        submits an empty string (treat as 'remove my key').
        """
        prov = (provider or "").strip().lower()
        env_key = _provider_key_env(prov)
        if not env_key:
            return False
        # Re-read in case the user opened a second dialog instance while a
        # first one was mid-write.
        load_dotenv(_env_local_path(), override=True)
        new_value = (key or "").strip()
        _set_env_local(env_key, new_value)
        # Mirror onto the dataclass so any code reading `cfg.anthropic_api_key`
        # etc. sees the new value without a restart.
        if prov == "claude":
            self.anthropic_api_key = new_value or None
        elif prov == "openai":
            self.openai_api_key = new_value or None
        elif prov == "gemini":
            self.google_api_key = new_value or None
        elif prov == "opencode":
            self.opencode_api_key = new_value or None
        return True

    def set_provider_base_url(self, provider: str, url: str) -> bool:
        """Save a base URL to `.env.local` + env. Returns False if the
        provider has no configurable base URL (Claude, Gemini, Copilot)."""
        prov = (provider or "").strip().lower()
        env_key = _provider_base_url_env(prov)
        if not env_key:
            return False
        load_dotenv(_env_local_path(), override=True)
        new_value = (url or "").strip()
        _set_env_local(env_key, new_value)
        if prov == "opencode":
            self.opencode_base_url = new_value or "https://opencode.ai/zen/go/v1"
        # OpenAI: the SDK reads OPENAI_BASE_URL from env on construction,
        # and the next `_get_llm()` in the manager will rebuild the client,
        # so no dataclass mirror is needed.
        return True

    # ── Per-STT-provider API-key editing (used by the STT setup dialog) ───
    # Mirror of the LLM `set_provider_api_key` / `get_provider_config` pair,
    # scoped to STT cloud providers. v1 has only `groq`; the table-driven
    # shape makes adding Deepgram / OpenAI Whisper a one-line change later.

    def get_stt_provider_api_key(self, provider: str) -> str:
        """The current key for an STT cloud provider (empty string if unset).
        Used by the STT setup dialog's 'Test Key' button — reconfigure
        flows leave the field blank, so we need the saved value to retest
        without re-pasting."""
        prov = (provider or "").strip().lower()
        if prov == "groq":
            return self.groq_api_key or ""
        return ""

    def get_stt_provider_config(self, provider: str) -> dict:
        """Snapshot of an STT cloud provider's current config — for pre-filling
        the setup dialog. `api_key_present` is bool (never the actual key);
        `api_key` is the actual key, used by the dialog's Test button."""
        prov = (provider or "").strip().lower()
        return {
            "api_key_present": bool(self.get_stt_provider_api_key(prov)),
            "api_key":         self.get_stt_provider_api_key(prov),
        }

    def set_stt_provider_api_key(self, provider: str, key: str) -> bool:
        """Save an STT cloud provider's key to `.env.local` and re-hydrate the
        dataclass field. Returns False if the provider has no env-key mapping.

        An empty `key` clears the saved key (treated as 'remove my key') —
        matches the LLM `set_provider_api_key` semantics.
        """
        prov = (provider or "").strip().lower()
        env_key = _STT_KEY_ENV.get(prov)
        if not env_key:
            return False
        # Re-read in case the dialog stack overlaps with another writer.
        load_dotenv(_env_local_path(), override=True)
        new_value = (key or "").strip()
        _set_env_local(env_key, new_value)
        if prov == "groq":
            self.groq_api_key = new_value or None
        return True


# Singleton
cfg = Config()
