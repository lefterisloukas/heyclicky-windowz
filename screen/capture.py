"""
Multi-monitor screenshot helper.

The tricky part is keeping THREE coordinate systems straight:

  1. PHYSICAL  — what mss.grab() returns. Real GPU pixels. e.g. 2560x1440.
  2. LOGICAL   — what Qt widgets use after DPI scaling. e.g. 1707x960
                 on a 150%-DPI 2560x1440 display. Per-monitor, NOT global:
                 each monitor has its own scale factor.
  3. DOWNSCALED — what we send to the LLM (1280-wide JPEG to keep tokens low).

The overlay's coordinate contract is PHYSICAL virtual-desktop pixels — the
one space that is uniform across mixed-DPI monitors (Win32 GetCursorPos,
UIA and mss all agree on it). The element detectors return coords in that
space, with the monitor's physical-origin offset applied; the overlay
converts to each screen's logical space at paint time.

ScreenShot carries every number needed to convert between the spaces.
"""

import base64
import ctypes
import ctypes.wintypes
import io
from dataclasses import dataclass
from typing import List

import mss
import mss.tools
from PIL import Image


@dataclass
class ScreenShot:
    index: int

    # Downscaled image actually sent to the LLM
    width: int            # downscaled width (pixels in JPEG)
    height: int           # downscaled height
    base64_jpeg: str

    # Real (physical) monitor size and origin in mss virtual-screen coords
    physical_width: int
    physical_height: int
    physical_left: int    # mss-reported origin (physical px)
    physical_top: int

    # DPI scale (physical / logical). 1.0 on normal displays, 1.5 on 150% DPI.
    dpi_scale: float

    # Convenience: where this monitor's top-left sits in LOGICAL screen space
    logical_left: int
    logical_top: int


def _query_dpi_scale() -> float:
    """Best-effort SYSTEM DPI scale (the primary monitor's at session start).

    Informational only — with mixed per-monitor scales no single number can
    convert physical→logical, which is why the pointing pipeline stays in
    physical px. Returns 1.0 if anything goes wrong.

    NOTE: deliberately no SetProcessDPIAware() call here — Qt already makes
    the process per-monitor-DPI-aware, and the legacy call would lock the
    process into system-DPI awareness if capture ever ran before Qt boots,
    silently changing what GetCursorPos/UIA report.
    """
    try:
        # GetDpiForSystem returns DPI as integer (96 = 100%, 144 = 150%)
        u = ctypes.windll.user32
        gdfs = getattr(u, "GetDpiForSystem", None)
        if gdfs:
            return max(1.0, gdfs() / 96.0)
        return 1.0
    except Exception:
        return 1.0


def capture_all_screens(max_width: int = 1280) -> List[ScreenShot]:
    """Capture all monitors. Each ScreenShot carries everything needed
    to convert detection coords back into logical screen space."""
    dpi = _query_dpi_scale()
    results = []
    with mss.mss() as sct:
        # mss monitor index 0 is the combined virtual screen; 1+ are real monitors
        for i, monitor in enumerate(sct.monitors[1:], start=1):
            raw = sct.grab(monitor)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

            phys_w, phys_h = img.width, img.height
            phys_left = int(monitor.get("left", 0))
            phys_top  = int(monitor.get("top",  0))

            # Downscale only the JPEG we send to the LLM — keep physical numbers intact
            if img.width > max_width:
                ratio = max_width / img.width
                img = img.resize(
                    (max_width, int(img.height * ratio)),
                    Image.Resampling.LANCZOS,
                )

            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=75, optimize=True)
            encoded = base64.b64encode(buf.getvalue()).decode("utf-8")

            results.append(ScreenShot(
                index=i,
                width=img.width,
                height=img.height,
                base64_jpeg=encoded,
                physical_width=phys_w,
                physical_height=phys_h,
                physical_left=phys_left,
                physical_top=phys_top,
                dpi_scale=dpi,
                logical_left=int(round(phys_left / dpi)),
                logical_top=int(round(phys_top  / dpi)),
            ))

    return results


def capture_primary() -> ScreenShot:
    """Capture only the primary monitor."""
    screens = capture_all_screens()
    return screens[0] if screens else None


def shot_for_foreground(shots: List[ScreenShot],
                        _rect: tuple | None = None) -> ScreenShot:
    """Pick the screenshot of the monitor showing the foreground window.

    The pointing pipeline previously always analyzed shots[0] — whichever
    monitor mss happens to list first, which is NOT necessarily the primary
    and almost never guaranteed to be where the user is working. On a
    multi-monitor setup that sent the locator a screenshot of the wrong
    screen entirely.

    `_rect` injects a fake (left, top, right, bottom) window rect for tests.
    Falls back to shots[0] when the rect can't be resolved.
    """
    if not shots:
        return None
    rect = _rect
    if rect is None:
        try:
            u = ctypes.windll.user32
            hwnd = u.GetForegroundWindow()
            r = ctypes.wintypes.RECT()
            if not hwnd or not u.GetWindowRect(hwnd, ctypes.byref(r)):
                return shots[0]
            rect = (r.left, r.top, r.right, r.bottom)
        except Exception:
            return shots[0]
    cx = (rect[0] + rect[2]) // 2
    cy = (rect[1] + rect[3]) // 2
    for s in shots:
        if (s.physical_left <= cx < s.physical_left + s.physical_width and
                s.physical_top <= cy < s.physical_top + s.physical_height):
            return s
    return shots[0]


def screen_count() -> int:
    with mss.mss() as sct:
        return len(sct.monitors) - 1  # subtract virtual combined monitor
