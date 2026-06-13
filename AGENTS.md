# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Clicky is a Windows (PyQt6) AI teaching companion that lives next to the cursor. Hold a hotkey or say "Clicky", ask about the screen, and it points at UI elements, explains, and walks through steps. Windows port of [farzaa/clicky](https://github.com/farzaa/clicky). Windows-only — it uses Win32 APIs (UI Automation, DPI, window-title detection) throughout.

## Commands

```bash
# Run (the only "run" there is — this is a tray app, not a CLI).
# Use uv so it runs inside the project venv — do NOT call bare `python`:
uv run python main.py

# Dependencies — two parallel systems coexist:
uv sync                          # uv is the source of truth (pyproject.toml + uv.lock) — use this
pip install -r requirements.txt  # pip path, used for the build and by contributors
# requirements-student.txt is a superset pinned for the zero-key/Ollama student setup

# Build the distributable .exe (Windows, needs pyinstaller)
build.bat                # → dist\Clicky\Clicky.exe (portable folder)
build.bat installer      # → dist\Setup-Clicky.exe (needs Inno Setup 6)
```

There is **no automated test suite and no linter configured.** "Testing" is the manual, top-to-bottom feature checklist in `TESTING.md` — run `uv run python main.py` and walk through it. When you change a feature, verify it against the matching `TESTING.md` section. The 10-step "Quick Smoke Test" at the bottom is the fastest sanity check.

## Architecture

`main.py` is pure wiring: it constructs four long-lived objects and connects them entirely through Qt signals. Read `main.py` first to understand control flow — it is the wiring diagram.

- **`CompanionManager`** (`companion_manager.py`, ~1300 lines) — the orchestrator and async state machine. Owns the mic listener, STT/LLM/TTS pipeline, all tutor features, per-app memory, and pointing. This is where almost all behavior lives.
- **`CursorOverlay`** (`ui/overlay.py`) — a transparent, click-through Qt window covering all monitors. Draws the blue buddy, bezier-arc pointing flights, highlight ring, the element bounding-box rectangle, speech bubble, whiteboard annotations, and the listening/thinking visuals.
- **`CompanionPanel`** (`ui/panel.py`) — optional chat panel with the model dropdown and drag-drop document target. Hidden by default.
- **`TrayManager`** (`ui/tray.py`) — the system tray icon and the full context menu (provider switch, tutor-mode toggles, recording, journal, Ollama models).

### Threading + signal rule (critical)

The mic listener, STT, LLM calls, and TTS all run on background threads. **Every cross-thread update to the UI must go through a `pyqtSignal`** — never touch a Qt widget directly from a worker thread, or you get crashes. The `manager.sig_*` signals in `main.py` are the contract; follow that pattern for any new manager→UI communication.

### Provider abstraction + runtime switching

`config.py` holds a singleton `cfg = Config()` that reads `.env` then `.env.local` (the latter overrides — that's where real keys usually live). It detects which providers are usable and resolves the active one:

- **LLM priority chain:** Claude → OpenAI → GitHub Copilot → Gemini → OpenCode → Ollama.
- Runtime switching is done by setting **env vars** (`CLICKY_ACTIVE_LLM`, `CLICKY_OLLAMA_VISION_MODEL`, etc.) via `cfg.set_active_llm()` / `cfg.set_ollama_model()` — not by mutating fields. The tray's switcher writes these; next query picks them up. No restart.
- **The tray is the front door.** `cfg.provider_status()` returns a per-provider status (`ready` / `missing_key` / `needs_daemon`) for ALL six providers, and the tray's Model submenu always lists them — no conditional gating on key presence. Missing-key rows route clicks to `ProviderSetupDialog` (`ui/provider_setup_dialog.py`) instead of bare-switching; that dialog edits `.env.local` via `cfg.set_provider_api_key` / `cfg.set_provider_base_url` and auto-fetches the live model catalog on open so the Model field becomes a real dropdown. The chat panel is intentionally NOT in scope for the inline key flow — it just shows whatever the cached/fallback list has. To re-edit an existing provider's config, the user picks "Configure <active>…" in the tray.
- STT/TTS/search providers resolve the same way (`cfg.stt_provider()`, etc.) with their own fallback order, ending in a free/local option (Faster-Whisper, Edge TTS, DuckDuckGo).

Providers are self-contained per directory and share an ABC:
- `ai/` — LLM providers, all subclassing `ai/base_provider.py`'s `BaseLLMProvider`.
- `audio/stt/` and `audio/tts/` — STT/TTS providers, each with its own `base_*.py` ABC.

To add a provider, implement the ABC and register it in the resolver in `config.py` (+ the tray menu). Ollama uses **two model slots** — a vision model (screen-aware queries) and a text model (Code Mode / journal Q&A) — selectable independently.

### Pointing pipeline (the hard part)

Pointing resolves a natural-language target ("the search bar") to exact **physical** virtual-desktop pixels. `ai/hybrid_pointer.py` is the current entry point, a three-tier resolver, fastest/most-accurate first:

1. **Windows UI Automation (UIA)** — walks the OS accessibility tree, ~5 ms, pixel-perfect. Works in Chrome/Edge, VS Code, Office, Electron, native Win32.
2. **Offline OCR** (RapidOCR/ONNX) — for canvas apps with no UIA tree (Figma, Photoshop, games), CPU-only.
3. **Vision-LLM grid fallback** — `ai/element_locator.py` (Claude Computer Use) and `ai/universal_locator.py` (provider-agnostic two-stage numbered grid). Only used when UIA + OCR both miss.

The non-obvious correctness issue is the **coordinate transform**. The app-wide contract is **physical virtual-desktop pixels** — the one space that is uniform across mixed-DPI monitors and that Win32 `GetCursorPos`, UIA and mss all agree on. Every tier returns physical coordinates (with the monitor's physical origin applied); LLM-emitted tag coordinates are converted from the downscaled-JPEG space by `companion_manager._tag_to_physical`. The overlay runs **one window per QScreen** (a single spanning window gets only ONE devicePixelRatio, which is exactly the mixed-DPI drift bug) and converts physical → per-screen logical at paint time: `local = (physical − screen_origin) / screen_dpr`. If pointing lands in the wrong place, suspect a producer leaking logical/JPEG-space coordinates, not the LLM.

### Tutor features

Each feature in `tutor_features/` is one self-contained file (journal/spaced-repetition, PDF/DOCX context, OCR, code-mode detection, lesson recording, multilang, workflow capture, collab). `tutor.py` holds the query classifiers, the privacy guard (skips screenshots on password-manager/banking windows), and prompt building. Most features are toggled from the tray and gated by a `manager.set_*` flag.

`skills/` is a user-extensible voice-trigger system: regex-triggered Python handlers auto-loaded from `~/.clicky/skills/` at startup. `skills/example_self_mode.py` is the template.

### Persistent state

Everything user-generated lives under `%LOCALAPPDATA%\Clicky\`: `journal.db` (SQLite Q&A log + SM-2 spaced repetition), `github_token.json` (Copilot OAuth), `recordings/`, model-list caches, and diagnostics dumps. Per-app conversation memory (keyed by active window title, capped at 20 messages) lives in the manager, not on disk.

## Conventions

- Python 3.11+, type hints, `async/await` for I/O.
- New tutor features → one file in `tutor_features/`. New providers → the matching `ai/` or `audio/` subdir, subclassing the local ABC.
- Features degrade gracefully when an optional dependency or binary is missing (Tesseract, pywhispercpp, pynput, ffmpeg) — match this: wrap the import, fall back, surface a tray toast telling the user what to install rather than crashing.

## Docs

| File | Title | Read fully when… |
|---|---|---|
| `docs/DESIGN_SYSTEM.md` | Design system inventory | styling, theming, or visual-token work in `ui/` — i.e. adding/changing a color, font, geometry, animation, stylesheet rule, widget look, or per-state color in the panel / tray menu / overlay / setup wizard. Consult the **color tokens** before inventing a new `rgb(...)` literal, the **font / geometry / animation tokens** before hard-coding one, the **PANEL_QSS rules** before adding a widget that needs styling, and the **inline overrides** section to see which widgets still bypass the global stylesheet (and could be migrated into it). |
