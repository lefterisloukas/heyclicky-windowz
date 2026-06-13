"""
Hybrid pointer — Clicky pointing accuracy upgrade.

The original grid-locator was inaccurate because it asked the LLM to guess
pixel coordinates from a numbered grid overlay. Vision models trained on
natural images don't have pixel-precise spatial reasoning, so they'd often
pick a neighboring cell or off-by-one row, sending Clicky's blue cursor to
the wrong button.

This module resolves the two exact tiers; the caller (companion_manager)
falls through to its async vision-LLM locators when both miss:

  Tier 1  Windows UI Automation (UIA)     ~5 ms     pixel-perfect
          Walks the OS accessibility tree, finds elements by name/role.
          Works in every standard UI: Chrome/Edge/Firefox, VS Code, IDEs,
          Office, Electron apps, native Win32, WinUI/UWP, Settings, etc.

  Tier 2  Offline OCR (RapidOCR/ONNX)     ~300 ms   text-perfect
          For canvas apps where UIA gives no tree: Figma, Photoshop, games,
          older Java/Swing UIs. Runs entirely on CPU, no API calls.

  (vision fallback — Claude Computer Use / universal numbered grid — lives in
  companion_manager and only runs when find_target() returns None.)

Public API:
    find_target(query: str) -> Optional[Target]

The caller (companion_manager) treats Target as opaque — it has .center_xy
in PHYSICAL virtual-desktop pixels (the space Win32/UIA/mss report — the
overlay's coordinate contract), ready to feed directly into the overlay
pointer. UIA's BoundingRectangle is already physical in this per-monitor-
DPI-aware process; OCR results get their monitor's physical origin applied.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional, List, Tuple

log = logging.getLogger("clicky.pointer")


@dataclass
class Target:
    """A pointing target with exact PHYSICAL virtual-desktop pixel coords."""
    x: int                # center X
    y: int                # center Y
    bbox: Tuple[int, int, int, int]   # (left, top, right, bottom)
    label: str            # what we matched (button text, control type, etc.)
    source: str           # "uia" | "ocr" | "vision"
    confidence: float     # 0.0–1.0

    @property
    def center_xy(self) -> Tuple[int, int]:
        return (self.x, self.y)


# ──────────────────────────────────────────────────────────────────────────────
#  TIER 1 — Windows UI Automation
# ──────────────────────────────────────────────────────────────────────────────

_INTERACTIVE_TYPES = {
    # Most reliable click targets in UIA
    "Button", "Hyperlink", "MenuItem", "TabItem", "TreeItem", "ListItem",
    "RadioButton", "CheckBox", "ComboBox", "Edit", "Text",
    "Custom",  # often used by Electron / web apps
}


def _normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


# Speech prefixes ("where is the…") and trailing filler stripped off the raw
# transcript before matching. The locate classifier already decided this IS a
# pointing query — here we only have to isolate WHAT to point at.
_PREFIX_RE = re.compile(
    r"^(?:hey\s+clicky[,\s]+)?"
    r"(?:can\s+you\s+|could\s+you\s+|please\s+)?"
    r"(?:show\s+me\s+|tell\s+me\s+)?"
    r"(?:where(?:\s+is|\s+are|'s)?\s+|find\s+|locate\s+|point\s+(?:at|to)\s+|"
    r"highlight\s+|click\s+(?:on\s+)?|how\s+do\s+i\s+(?:find|open|click(?:\s+on)?)\s+)?"
    r"(?:the\s+|a\s+|an\s+|my\s+)?",
    re.IGNORECASE,
)
_SUFFIX_RE = re.compile(
    r"\s*(?:is|located|at|on\s+(?:the\s+|my\s+)?screen|here|please)?\s*[?.!]*\s*$",
    re.IGNORECASE,
)


def _extract_target(query: str) -> str:
    """'where is the settings button?' → 'settings button'.

    The UIA/OCR tiers fuzzy-match against element names, so the speech
    scaffolding ('where is the…') must not reach the scorer — every extra
    word dilutes the overlap score below the match threshold.
    """
    t = (query or "").strip()
    stripped = _SUFFIX_RE.sub("", _PREFIX_RE.sub("", t, count=1))
    return stripped.strip() or t


def _score_match(query: str, element_name: str, element_type: str) -> float:
    """Fuzzy match score 0..1.

    Word overlap is weighted toward covering the ELEMENT NAME, not the query:
    a query 'settings button' must match an element named 'Settings' even
    though half the query words ('button') are descriptive filler.
    """
    q = _normalize(query)
    name = _normalize(element_name)
    if not q or not name:
        return 0.0
    score = 0.0
    if q == name:
        score = 1.0
    elif q in name:
        score = 0.85
    else:
        q_words = set(q.split())
        n_words = set(name.split())
        overlap = len(q_words & n_words)
        if overlap:
            cover_name = overlap / len(n_words)
            cover_query = overlap / len(q_words)
            score = 0.7 * cover_name + 0.3 * cover_query
    if element_type in _INTERACTIVE_TYPES:
        score = min(1.0, score + 0.1)
    return score


def _find_via_uia(query: str, min_score: float = 0.5) -> Optional[Target]:
    """Walk the UIA tree for the foreground window + descendants, find best match."""
    try:
        import uiautomation as auto
    except ImportError:
        log.warning("uiautomation not installed — Tier 1 (UIA) disabled")
        return None

    try:
        # Get the focused (foreground) window — pointing is almost always
        # for the active app, and walking the whole desktop is slow.
        root = auto.GetForegroundControl()
        if root is None:
            root = auto.GetRootControl()
    except Exception as e:
        log.debug("UIA root lookup failed: %s", e)
        return None

    best: Optional[Tuple[float, "auto.Control"]] = None
    # Bounded walk — UIA trees can be huge in Chrome/Electron
    queue: List[Tuple["auto.Control", int]] = [(root, 0)]
    visited = 0
    MAX_NODES = 3500
    MAX_DEPTH = 40

    while queue and visited < MAX_NODES:
        node, depth = queue.pop(0)
        visited += 1
        try:
            name = node.Name or ""
            ctrl_type = node.ControlTypeName or ""
            rect = node.BoundingRectangle  # mss/uia returns Rect
        except Exception:
            continue
        # Skip off-screen / zero-size
        if not rect or rect.width() <= 0 or rect.height() <= 0:
            pass
        else:
            score = _score_match(query, name, ctrl_type)
            # Also try AutomationId and HelpText as backup match sources
            if score < 0.85:
                try:
                    aid = getattr(node, "AutomationId", "") or ""
                    if aid:
                        score = max(score, _score_match(query, aid, ctrl_type) * 0.8)
                except Exception:
                    pass
            if score >= min_score and (best is None or score > best[0]):
                best = (score, node)

        if depth < MAX_DEPTH:
            try:
                for child in node.GetChildren():
                    queue.append((child, depth + 1))
            except Exception:
                continue

    if not best:
        log.debug("UIA: no match for %r (scanned %d nodes)", query, visited)
        return None

    score, node = best
    r = node.BoundingRectangle
    cx = int((r.left + r.right) // 2)
    cy = int((r.top + r.bottom) // 2)
    log.info("UIA hit: %r -> %s [%s] @ (%d,%d) score=%.2f",
             query, node.Name, node.ControlTypeName, cx, cy, score)
    return Target(
        x=cx, y=cy,
        bbox=(int(r.left), int(r.top), int(r.right), int(r.bottom)),
        label=node.Name or node.ControlTypeName,
        source="uia",
        confidence=score,
    )


# ──────────────────────────────────────────────────────────────────────────────
#  TIER 2 — Offline OCR (RapidOCR, ONNX)
# ──────────────────────────────────────────────────────────────────────────────

_ocr_engine = None


def _get_ocr():
    global _ocr_engine
    if _ocr_engine is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _ocr_engine = RapidOCR()
        except ImportError:
            log.warning("rapidocr-onnxruntime not installed — Tier 2 (OCR) disabled")
            return None
        except Exception as e:
            log.warning("OCR engine init failed: %s", e)
            return None
    return _ocr_engine


def _find_via_ocr(query: str, screenshot_path: Optional[str] = None,
                  pil_image=None, min_score: float = 0.5,
                  monitor_index: int = 1) -> Optional[Target]:
    """Run OCR on one monitor, fuzzy-match the query against detected text.

    `monitor_index` is the mss monitor number (1-based) to grab — pass the
    ScreenShot.index of the monitor showing the active window, otherwise OCR
    reads whichever monitor mss lists first and matches text on the wrong
    screen entirely.
    """
    ocr = _get_ocr()
    if ocr is None:
        return None

    # Physical origin of the captured monitor — OCR detections are
    # image-local, so this offset turns them into virtual-desktop coords.
    # (Callers passing their own image are assumed to pass a primary-origin
    # capture; mss reports the true origin when we grab ourselves.)
    origin_x, origin_y = 0, 0
    try:
        if pil_image is None and screenshot_path is None:
            # Capture the requested monitor at full resolution
            import mss
            with mss.mss() as sct:
                if not (1 <= monitor_index < len(sct.monitors)):
                    monitor_index = 1
                mon = sct.monitors[monitor_index]
                origin_x = int(mon.get("left", 0))
                origin_y = int(mon.get("top", 0))
                raw = sct.grab(mon)
                from PIL import Image
                pil_image = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        import numpy as np
        if pil_image is not None:
            img_arr = np.array(pil_image)
        else:
            img_arr = screenshot_path  # RapidOCR accepts paths directly

        result, _ = ocr(img_arr)
        if not result:
            log.debug("OCR returned no detections")
            return None

        best: Optional[Tuple[float, dict]] = None
        for det in result:
            # RapidOCR format: [bbox(4 corners), text, score]
            try:
                box, text, conf = det
            except Exception:
                continue
            if conf < 0.4:
                continue
            score = _score_match(query, text, "")
            if score >= min_score and (best is None or score > best[0]):
                # Compute bbox from 4 corners
                xs = [int(p[0]) for p in box]
                ys = [int(p[1]) for p in box]
                best = (score, {
                    "text": text,
                    "bbox": (min(xs), min(ys), max(xs), max(ys)),
                    "conf": conf,
                })

        if not best:
            log.debug("OCR: no text matched %r", query)
            return None

        score, hit = best
        l, t, r, b = (hit["bbox"][0] + origin_x, hit["bbox"][1] + origin_y,
                      hit["bbox"][2] + origin_x, hit["bbox"][3] + origin_y)
        cx, cy = (l + r) // 2, (t + b) // 2
        log.info("OCR hit: %r -> %r @ (%d,%d) score=%.2f",
                 query, hit["text"], cx, cy, score)
        return Target(
            x=cx, y=cy, bbox=(l, t, r, b),
            label=hit["text"], source="ocr",
            confidence=score * hit["conf"],
        )
    except Exception as e:
        log.warning("OCR tier failed: %s", e)
        return None


# ──────────────────────────────────────────────────────────────────────────────
#  PUBLIC API
# ──────────────────────────────────────────────────────────────────────────────
#
# NOTE: there is deliberately no vision tier in this module. The async vision
# fallback (Claude Computer Use / universal grid locator) lives in
# companion_manager, which runs it only when find_target() returns None — the
# old in-module tier imported a function that never existed and was dead code.

def find_target(
    query: str,
    *,
    screenshot=None,
    pil_image=None,
    llm_provider=None,
    skip_uia: bool = False,
    skip_ocr: bool = False,
    skip_vision: bool = False,
) -> Optional[Target]:
    """Resolve a natural-language pointing query into pixel coordinates.

    Tries UIA → OCR → Vision in order. Returns the first hit with confidence
    >= the tier's threshold. Returns None if all three tiers whiff.

    Args:
        query:        what the user asked Clicky to point at (e.g. "save button",
                      "send icon", "login text field").
        screenshot:   ScreenShot object (from screen.capture) — used by vision tier.
        pil_image:    PIL.Image of the full screen — used by OCR tier. Optional;
                      OCR will capture its own if not provided.
        llm_provider: BaseLLMProvider instance — needed only for vision fallback.
        skip_*:       Force-skip a tier (for testing or perf-sensitive paths).

    Returns:
        Target with .center_xy in physical virtual-desktop pixels, or None.
    """
    if not query or not query.strip():
        return None

    # Strip the speech scaffolding ("where is the…?") so the fuzzy scorer
    # compares the actual target phrase against element names.
    target_phrase = _extract_target(query)
    if target_phrase != query:
        log.debug("Pointer query %r -> target %r", query, target_phrase)

    # Tier 1: UIA — fast, free, often perfect
    if not skip_uia:
        t = _find_via_uia(target_phrase)
        if t is not None and t.confidence >= 0.5:
            return t

    # Tier 2: OCR — text-based fallback for canvas apps. Grab the monitor the
    # caller's screenshot came from (= the active window's monitor), not
    # whichever monitor mss lists first.
    if not skip_ocr:
        mon_idx = getattr(screenshot, "index", 1) if screenshot is not None else 1
        t = _find_via_ocr(target_phrase, pil_image=pil_image, monitor_index=mon_idx)
        if t is not None and t.confidence >= 0.5:
            return t

    # No vision tier here — companion_manager runs the async vision fallback
    # (Computer Use / universal grid) when this returns None. `skip_vision`
    # and `llm_provider` are accepted for call-site compatibility.
    log.info("UIA + OCR pointer tiers missed for query: %r", query)
    return None


__all__ = ["Target", "find_target"]
