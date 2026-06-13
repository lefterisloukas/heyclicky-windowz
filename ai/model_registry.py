"""
Live model discovery + caching for Claude, OpenAI, Gemini, and OpenCode.

Each provider exposes a "list models" endpoint we hit on demand:
  • Anthropic:  GET /v1/models                    (key in x-api-key)
  • OpenAI:     GET /v1/models                    (key in Authorization)
  • Gemini:     GET /v1beta/models?key=...        (key in query)
  • OpenCode:   GET {OPENCODE_BASE_URL}/models    (no auth needed; vision
                flags enriched from models.dev since the gateway's endpoint
                carries no capability metadata)

Cached per-provider to %LOCALAPPDATA%\\Clicky\\models_<provider>.json with a
30-day TTL — long enough that you don't refetch constantly, short enough
that new model releases land within a month without manual refresh.

GitHub Copilot has its own (separate) implementation in github_copilot_provider.py
because Copilot's flow is more complex (token exchange + per-seat filtering).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Optional

import httpx

from config import cfg


CACHE_TTL_SECONDS = 30 * 24 * 60 * 60   # 30 days


# Curated fallback lists — used when the live endpoint is unreachable AND
# the on-disk cache is empty. Reasonable defaults so Clicky still works
# offline / on first run before refresh completes.
_FALLBACKS: dict[str, list[dict]] = {
    "claude": [
        {"id": "claude-sonnet-4-6",          "label": "Claude Sonnet 4.6", "vision": True},
        {"id": "claude-opus-4-7",            "label": "Claude Opus 4.7",   "vision": True},
        {"id": "claude-haiku-4-5-20251001",  "label": "Claude Haiku 4.5",  "vision": True},
    ],
    "openai": [
        {"id": "gpt-4o",        "label": "GPT-4o",       "vision": True},
        {"id": "gpt-4o-mini",   "label": "GPT-4o mini",  "vision": True},
        {"id": "gpt-4-turbo",   "label": "GPT-4 Turbo",  "vision": True},
    ],
    "gemini": [
        {"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash", "vision": True},
        {"id": "gemini-2.5-pro",   "label": "Gemini 2.5 Pro",   "vision": True},
        {"id": "gemini-2.0-flash", "label": "Gemini 2.0 Flash", "vision": True},
    ],
    "opencode": [
        # Vision (image + video). thinking=True ⇒ model emits <think>…</think>
        # blocks; non-thinkers are preferred for Clicky's latency-first screen
        # tutor flow. All verified empirically against the Go gateway with a
        # real 1280x720 JPEG, the production system prompt, and history
        # (probe_vision.py / probe_realistic2.py for vision, probe_thinking.py
        # for thinking). See _OPENCODE_KNOWN_NOT_VISION for what's excluded
        # and why.
        # Order here is the order they appear in the dropdown (cached sort
        # mirrors it on cache miss); fastest non-thinker first.
        {"id": "mimo-v2.5",        "label": "MiMo V2.5",         "vision": True,  "thinking": False},
        {"id": "mimo-v2-omni",     "label": "MiMo V2 Omni",      "vision": True,  "thinking": False},
        {"id": "qwen3.5-plus",     "label": "Qwen 3.5 Plus",     "vision": True,  "thinking": False},
        {"id": "qwen3.6-plus",     "label": "Qwen 3.6 Plus",     "vision": True,  "thinking": False},
        {"id": "qwen3.7-plus",     "label": "Qwen 3.7 Plus",     "vision": True,  "thinking": False},
        {"id": "minimax-m3",       "label": "MiniMax M3",        "vision": True,  "thinking": True},
        # Text-only (vision broken on the Go gateway — see
        # _OPENCODE_KNOWN_NOT_VISION). Provider falls back to the
        # "can't see the screen" path; still useful for text-only questions.
        # kimi-* — streaming + vision returns empty content; non-streaming
        # returns 1024 tokens of preamble. Both are unusable for screen tutor.
        {"id": "kimi-k2.5",        "label": "Kimi K2.5",         "vision": False, "thinking": False},
        {"id": "kimi-k2.6",        "label": "Kimi K2.6",         "vision": False, "thinking": False},
        {"id": "mimo-v2-pro",      "label": "MiMo V2 Pro",       "vision": False, "thinking": False},
        {"id": "mimo-v2.5-pro",    "label": "MiMo V2.5 Pro",     "vision": False, "thinking": False},
        {"id": "glm-5.1",          "label": "GLM 5.1",           "vision": False, "thinking": False},
        {"id": "qwen3.7-max",      "label": "Qwen 3.7 Max",      "vision": False, "thinking": False},
        {"id": "deepseek-v4-pro",  "label": "DeepSeek V4 Pro",   "vision": False, "thinking": False},
        {"id": "deepseek-v4-flash","label": "DeepSeek V4 Flash", "vision": False, "thinking": False},
        {"id": "minimax-m2.5",     "label": "MiniMax M2.5",      "vision": False, "thinking": False},
    ],
}


def _data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = Path(base) / "Clicky"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cache_path(provider: str) -> Path:
    return _data_dir() / f"models_{provider}.json"


# ─── Per-provider live fetchers ───────────────────────────────────────────────

async def _fetch_claude() -> list[dict]:
    if not cfg.anthropic_api_key:
        return []
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(
            "https://api.anthropic.com/v1/models",
            headers={
                "x-api-key": cfg.anthropic_api_key,
                "anthropic-version": "2023-06-01",
            },
        )
    r.raise_for_status()
    data = r.json().get("data", [])
    out = []
    for m in data:
        mid = m.get("id") or m.get("name")
        if not mid:
            continue
        # All current Claude models are vision-capable; future ones likely too.
        out.append({
            "id": mid,
            "label": m.get("display_name") or mid,
            "vision": True,
        })
    # Newest first (Anthropic returns newest first already, but be defensive)
    out.sort(key=lambda m: m["id"], reverse=True)
    return out


async def _fetch_openai() -> list[dict]:
    if not cfg.openai_api_key:
        return []
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {cfg.openai_api_key}"},
        )
    r.raise_for_status()
    data = r.json().get("data", [])
    out = []
    # Filter to chat-completion-capable models. OpenAI's /v1/models returns
    # everything (embeddings, TTS, image-gen, audio, etc.) so we whitelist by
    # known prefixes. Vision flag is true for the gpt-4o family + o3-vision.
    chat_prefixes = ("gpt-4", "gpt-5", "o1", "o3", "o4", "chatgpt-")
    vision_prefixes = ("gpt-4o", "gpt-4-turbo", "gpt-4-vision", "gpt-5",
                       "o1-", "o3-", "o4-")
    seen = set()
    for m in data:
        mid = m.get("id")
        if not mid or mid in seen:
            continue
        if not mid.startswith(chat_prefixes):
            continue
        # Skip dated snapshots — they're noise. Keep only the alias forms.
        if any(c.isdigit() and "-" in mid[mid.index(c):] for c in mid if False):
            pass
        # Drop fine-tune / preview-snapshot variants like ".../2024-08-06"
        if mid.count("-") >= 4 and any(seg.isdigit() for seg in mid.split("-")):
            continue
        seen.add(mid)
        out.append({
            "id": mid,
            "label": mid,
            "vision": mid.startswith(vision_prefixes),
        })
    out.sort(key=lambda m: m["id"])
    return out


async def _fetch_gemini() -> list[dict]:
    if not cfg.google_api_key:
        return []
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"key": cfg.google_api_key},
        )
    r.raise_for_status()
    data = r.json().get("models", [])
    out = []
    for m in data:
        # Names look like "models/gemini-2.5-flash" — strip the prefix
        full = m.get("name", "")
        mid = full.replace("models/", "")
        methods = m.get("supportedGenerationMethods", [])
        if "generateContent" not in methods:
            continue   # skip embedding-only / TTS-only models
        if not mid:
            continue
        out.append({
            "id": mid,
            "label": m.get("displayName") or mid,
            # All Gemini 1.5+ models accept images as input
            "vision": "vision" in mid or "gemini-1.5" in mid or "gemini-2" in mid
                      or "gemini-3" in mid,
        })
    # Sort: newer first (rough heuristic — versions in name)
    out.sort(key=lambda m: m["id"], reverse=True)
    return out


# Verified vision-capable OpenCode models (image + video input).
# Used as the baseline for _opencode_vision_ids(); models.dev's `attachment`
# flag can add more on top, but models in _OPENCODE_KNOWN_NOT_VISION are
# stripped out (verified empirically against the Go gateway with a real JPEG).
# Sources: kimi.com, mimo.xiaomi.com, minimax.io, apidog.com + probe_vision.py
_OPENCODE_KNOWN_VISION = {
    "mimo-v2.5",
    "mimo-v2-omni",
    "qwen3.5-plus",
    "qwen3.6-plus",
    "qwen3.7-plus",
    "minimax-m3",
}

# Models verified to NOT accept image input on the Go gateway. Excluded
# from the vision set even if models.dev claims `attachment=True` — the
# gateway's provider (e.g. Xiaomi for MiMo, Moonshot for Kimi) returns
# an error, hallucinates a refusal, or streams empty content.
#   mimo-v2.5-pro  → 400 "No endpoints found that support image input"
#   mimo-v2-pro    → 200 "I don't see an image in our conversation" (8s)
#   kimi-k2.5      → 200 streaming: empty content (probe_realistic2.py)
#   kimi-k2.6      → 200 streaming: empty content (probe_realistic2.py)
#                   (non-streaming returns 1024 tokens of preamble, no answer)
_OPENCODE_KNOWN_NOT_VISION = {
    "mimo-v2-pro",
    "mimo-v2.5-pro",
    "kimi-k2.5",
    "kimi-k2.6",
}

# Verified reasoning/thinking-capable OpenCode models (emit <think>…</think>
# blocks inline into `content`). These are SLOWER on Clicky's hot path because
# they run an extra CoT pass before the visible answer, and that pass is
# invisible to the user (THINK_RE in companion_manager.py strips it).
# Empirical benchmark against the Go gateway (probe_thinking.py):
#   kimi-k2.5     1.46s  non-thinker
#   kimi-k2.6     1.47s  non-thinker
#   mimo-v2.5     2.10s  non-thinker
#   mimo-v2-omni  2.56s  non-thinker
#   mimo-v2-pro   3.26s  non-thinker
#   qwen3.5-plus  5.14s  non-thinker
#   qwen3.6-plus  5.72s  non-thinker
#   qwen3.7-plus  3.84s  non-thinker
#   minimax-m3    1.89s  THINKER (factual) — but adds hidden <think> overhead
# Non-thinkers are preferred; only add a model here after direct verification.
_OPENCODE_KNOWN_THINKING = {
    "minimax-m3",
}


async def _opencode_vision_ids() -> set:
    """Build the set of vision-capable model ids across both OpenCode tiers.

    Merge order:
      1. Start with our hardcoded verified set (_OPENCODE_KNOWN_VISION).
      2. Add anything models.dev lists with `attachment=True` (catches
         new models we haven't tested).
      3. Strip anything in _OPENCODE_KNOWN_NOT_VISION — the gateway
         provider (Xiaomi for MiMo, etc.) may disagree with models.dev.
    """
    ids = set(_OPENCODE_KNOWN_VISION)
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get("https://models.dev/api.json")
        r.raise_for_status()
        data = r.json()
        for prov_key in ("opencode-go", "opencode"):
            models = (data.get(prov_key) or {}).get("models") or {}
            for mid, m in models.items():
                if isinstance(m, dict) and m.get("attachment"):
                    ids.add(mid)
    except Exception:
        pass
    ids -= _OPENCODE_KNOWN_NOT_VISION
    return ids


async def _opencode_thinking_ids() -> set:
    """Build the set of reasoning-capable model ids across both OpenCode tiers.

    Same merge strategy as _opencode_vision_ids — verified set wins over
    models.dev's `reasoning` flag because models.dev is sometimes wrong and
    the cost of a false positive (marking a fast model as slow) is high.
    """
    ids = set(_OPENCODE_KNOWN_THINKING)
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get("https://models.dev/api.json")
        r.raise_for_status()
        data = r.json()
        for prov_key in ("opencode-go", "opencode"):
            models = (data.get(prov_key) or {}).get("models") or {}
            for mid, m in models.items():
                if isinstance(m, dict) and m.get("reasoning"):
                    ids.add(mid)
    except Exception:
        pass
    return ids


async def _fetch_opencode() -> list[dict]:
    # No key → provider not selectable → don't hit the network at startup.
    # (The /models endpoint itself doesn't require auth.)
    if not cfg.opencode_api_key:
        return []
    base = cfg.opencode_base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {cfg.opencode_api_key}"}
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(f"{base}/models", headers=headers)
    r.raise_for_status()
    data = r.json().get("data", [])

    vision_ids = await _opencode_vision_ids()
    thinking_ids = await _opencode_thinking_ids()
    out = []
    seen = set()
    for m in data:
        mid = m.get("id")
        if not mid or mid in seen:
            continue
        seen.add(mid)
        vision = mid in vision_ids if vision_ids else True
        # Default False on unknown (latency-first) — false negatives are cheap
        # (model emits <think>…</think> and THINK_RE silently strips them).
        thinking = mid in thinking_ids
        out.append({"id": mid, "label": mid, "vision": vision, "thinking": thinking})
    # Vision-capable first (Clicky is a screen tutor); within each vision group
    # sort non-thinkers first (latency-first).
    out.sort(key=lambda m: (not m["vision"], m.get("thinking", False), m["id"]))
    return out


_FETCHERS = {
    "claude":   _fetch_claude,
    "openai":   _fetch_openai,
    "gemini":   _fetch_gemini,
    "opencode": _fetch_opencode,
}


# ─── Public API ───────────────────────────────────────────────────────────────

def cached_models(provider: str) -> list[dict]:
    """Read on-disk cache, falling back to a curated list if missing.

    For each model in the cache that's also in `_FALLBACKS`, the fallback
    values WIN for every capability field (vision, thinking, etc.) — the
    fallback is manually verified against the actual gateway, and the
    cache can carry stale or wrong values (e.g. a model marked vision=True
    by models.dev but actually returning 400 on image input). Models in
    the cache that aren't in the fallback (live-API additions we haven't
    tested) pass through unchanged.
    """
    p = _cache_path(provider)
    if p.exists():
        try:
            blob = json.loads(p.read_text())
            ms = blob.get("models", [])
            if ms:
                fb = {m["id"]: m for m in _FALLBACKS.get(provider, [])}
                for m in ms:
                    src = fb.get(m.get("id"))
                    if not src:
                        continue
                    for k, v in src.items():
                        if k == "id":
                            continue
                        m[k] = v
                return ms
        except Exception:
            pass
    return list(_FALLBACKS.get(provider, []))


def cache_is_stale(provider: str, ttl: int = CACHE_TTL_SECONDS) -> bool:
    p = _cache_path(provider)
    if not p.exists():
        return True
    try:
        blob = json.loads(p.read_text())
        return (time.time() - float(blob.get("fetched_at", 0))) > ttl
    except Exception:
        return True


async def refresh(provider: str) -> list[dict]:
    """Fetch live + write to cache. Returns the new model list (raises on error)."""
    fetcher = _FETCHERS.get(provider)
    if not fetcher:
        raise ValueError(f"No live model fetcher for provider '{provider}'")
    models = await fetcher()
    if not models:
        # No key → no models. Don't overwrite cache with empty list.
        return cached_models(provider)
    blob = {"fetched_at": time.time(), "models": models}
    _cache_path(provider).write_text(json.dumps(blob, indent=2))
    return models


async def refresh_all_stale() -> dict[str, int]:
    """Refresh every provider whose cache is stale. Returns counts per provider."""
    results = {}
    for provider in _FETCHERS:
        if cache_is_stale(provider):
            try:
                ms = await refresh(provider)
                results[provider] = len(ms)
            except Exception as e:
                results[provider] = -1   # signals failure
    return results


def model_ids(provider: str) -> list[str]:
    return [m["id"] for m in cached_models(provider)]


def best_default(provider: str) -> Optional[str]:
    """Pick a sensible default model from the cache.

    Preference order for Clicky's latency-first screen tutor:
      1. Vision-capable, EXPLICITLY non-thinking (`thinking is False`)
      2. Vision-capable, thinking
      3. Any vision-capable model (incl. untested `thinking=None`)
      4. Anything at all
    Treating `None` as "unknown, not safe to prefer" means we never silently
    default to a model that might be a slow reasoner.
    """
    models = cached_models(provider)
    for m in models:
        if m.get("vision") and m.get("thinking") is False:
            return m["id"]
    for m in models:
        if m.get("vision") and m.get("thinking"):
            return m["id"]
    for m in models:
        if m.get("vision"):
            return m["id"]
    return models[0]["id"] if models else None


# ─── CLI: `python -m ai.model_registry [show|refresh] [provider]` ─────────────

if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) >= 2 else "show"
    target = sys.argv[2] if len(sys.argv) >= 3 else None

    if cmd == "show":
        for prov in (target,) if target else _FETCHERS:
            stale = "stale" if cache_is_stale(prov) else "fresh"
            print(f"\n[{prov}] {stale}")
            for m in cached_models(prov):
                v = "👁" if m.get("vision") else "  "
                print(f"  {v} {m['id']}")
    elif cmd == "refresh":
        async def _run():
            for prov in (target,) if target else _FETCHERS:
                try:
                    ms = await refresh(prov)
                    print(f"[{prov}] refreshed {len(ms)} models")
                except Exception as e:
                    print(f"[{prov}] FAILED: {e}")
        asyncio.run(_run())
    else:
        print("Usage: python -m ai.model_registry [show|refresh] "
              "[claude|openai|gemini|opencode]")
