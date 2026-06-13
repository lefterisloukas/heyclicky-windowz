"""Regression tests for the pointing bounding-box rectangle (feat/bboxes-try).

Run:  uv run python tests/test_bbox.py

Clicky now frames the element it points at with a rounded rectangle so the
user can see WHAT it refers to, not just a single point. Coverage:

  Pure logic (no GUI):
    1. `_estimate_bbox` produces a centred box of the configured size that
       encloses the point (the fallback for vision/raw-LLM points).
    2. A `Target` from the hybrid pointer carries a real (left,top,right,
       bottom) rectangle whose centre equals its .x/.y (UIA/OCR path).

  Render (offscreen Qt — proves the box actually paints):
    3. With a bbox set and the buddy dwelling, the overlay paints a clearly
       larger amount of blue (the rectangle perimeter) than with no bbox.
    4. set_point_bbox stores the rect; release_point / _release_lock clear it,
       and the box is only drawn while pointing (not in the follow phase).

This mirrors the style of tests/test_pointing.py (plain asserts, PASS/FAIL
lines, non-zero exit on failure).
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FAILURES = []


def check(label, cond, detail=""):
    if cond:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        FAILURES.append(label)


# ── 1. Pure: estimated box geometry ────────────────────────────────────────────
print("— _estimate_bbox: modest centred fallback box —")
from companion_manager import _estimate_bbox, EST_BBOX_W, EST_BBOX_H

l, t, r, b = _estimate_bbox(1000, 600)
check("estimate centred on the point",
      ((l + r) / 2, (t + b) / 2) == (1000, 600), f"(got centre {(l+r)/2},{(t+b)/2})")
check("estimate has the configured width/height",
      (r - l, b - t) == (EST_BBOX_W, EST_BBOX_H), f"(got {r-l}x{b-t})")
check("estimate encloses its point", l < 1000 < r and t < 600 < b)
# Custom size honoured
l2, t2, r2, b2 = _estimate_bbox(0, 0, w=100, h=40)
check("estimate honours explicit size",
      (r2 - l2, b2 - t2) == (100, 40) and (l2, t2, r2, b2) == (-50, -20, 50, 20))


# ── 2. Pure: Target carries a real rectangle enclosing its centre ──────────────
print("— hybrid_pointer.Target: real bbox encloses centre —")
from ai.hybrid_pointer import Target

tgt = Target(x=150, y=120, bbox=(100, 100, 200, 140),
             label="Save", source="uia", confidence=0.9)
bl, bt, br, bb = tgt.bbox
check("Target.bbox is a 4-tuple", len((bl, bt, br, bb)) == 4)
check("Target centre lies inside its bbox",
      bl <= tgt.x <= br and bt <= tgt.y <= bb)
check("Target.center_xy matches x/y", tgt.center_xy == (150, 120))


# ── 3 + 4. Render: the box actually paints (offscreen Qt) ──────────────────────
print("— overlay: bbox renders + clears (offscreen) —")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QImage
    from ui.overlay import (
        CursorOverlay, CURSOR_BLUE,
        _PHASE_DWELLING, _PHASE_FOLLOW,
    )

    app = QApplication.instance() or QApplication(sys.argv)

    def blue_pixels(widget) -> int:
        """Count visibly-blue pixels in a grab of the widget (the bbox/ring/
        triangle are all CURSOR_BLUE; a long rectangle perimeter dominates)."""
        img = widget.grab().toImage().convertToFormat(
            QImage.Format.Format_ARGB32)
        w, h = img.width(), img.height()
        ptr = img.bits()
        ptr.setsize(img.sizeInBytes())
        arr = np.frombuffer(ptr, np.uint8).reshape((h, w, 4))  # BGRA order
        bch = arr[:, :, 0].astype(int)
        gch = arr[:, :, 1].astype(int)
        rch = arr[:, :, 2].astype(int)
        mask = (bch > 120) & (bch > rch + 40) & (bch > gch + 20)
        return int(mask.sum())

    ov = CursorOverlay()
    win = ov._windows[0]
    geo = win._qscreen.geometry()

    # Put a large box well inside this screen so its perimeter is long.
    box = (geo.x() + 60, geo.y() + 60, geo.x() + 460, geo.y() + 360)
    cx = (box[0] + box[2]) / 2
    cy = (box[1] + box[3]) / 2

    # Drive the controller into the "dwelling on target" state the box draws in.
    def force_dwell():
        ov._flight_phase = _PHASE_DWELLING
        ov._locked_pos = ov._display_pos = type(ov._display_pos)(cx, cy)

    # Baseline: pointing, NO bbox (ring + triangle still draw some blue).
    ov.point_at(cx, cy, "save button")
    ov._bbox = None
    force_dwell()
    base = blue_pixels(win)

    # With the bbox set, the rectangle perimeter should add a lot of blue.
    ov.set_point_bbox(*box)
    check("set_point_bbox stores the rect", ov._bbox == tuple(float(v) for v in box))
    force_dwell()
    with_box = blue_pixels(win)
    check("bbox adds substantial blue vs. point-only",
          with_box > base + 300, f"(base={base}, with_box={with_box})")

    # Not drawn in the follow phase (only while flying/dwelling).
    ov._flight_phase = _PHASE_FOLLOW
    follow = blue_pixels(win)
    check("bbox not painted in follow phase", follow < with_box - 300,
          f"(with_box={with_box}, follow={follow})")

    # release_point clears the box.
    force_dwell()
    ov.set_point_bbox(*box)
    ov.release_point()
    check("release_point clears the bbox", ov._bbox is None)

    # _release_lock also clears it.
    ov.set_point_bbox(*box)
    ov._release_lock()
    check("_release_lock clears the bbox", ov._bbox is None)

except Exception as e:
    import traceback
    print(f"  FAIL  offscreen render check raised: {e}")
    traceback.print_exc()
    FAILURES.append("offscreen-render")


# ── 5. _parse_points: a precise engine detection beats the LLM's POINT tag ─────
# This is the bug behind "it doesn't work well": a thinking model (e.g. minimax)
# echoes its OWN guessed pixels instead of the injected exact coordinate, and
# the old code trusted that guess — yanking the buddy + box to the wrong place
# and replacing the pixel-perfect box with an estimate. Detection must win.
print("— _parse_points: engine detection beats the LLM POINT tag —")
try:
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    from companion_manager import CompanionManager
    from screen.capture import ScreenShot

    mgr = CompanionManager()           # __init__ does NOT open the mic
    pts, boxes = [], []
    mgr.sig_point_at.connect(lambda x, y, lbl: pts.append((x, y)))
    mgr.sig_point_bbox.connect(lambda l, t, r, b: boxes.append((l, t, r, b)))

    # A UIA hit already happened this turn: exact point + real rectangle, box
    # already emitted by the detection path.
    mgr._turn_detected = (1000.0, 800.0)
    mgr._turn_detected_bbox = (960.0, 780.0, 1040.0, 820.0)
    mgr._turn_bbox_emitted = True
    mgr._turn_screenshots = []

    # The LLM streams a DIFFERENT (hallucinated) coordinate in its POINT tag.
    mgr._parse_points("Here it is [POINT:50,40:save button:screen1]")
    check("buddy stays on the engine's coord, ignores the LLM guess",
          pts and pts[-1] == (1000.0, 800.0), f"(got {pts[-1] if pts else None})")
    check("the pixel-perfect box is NOT replaced by an estimate",
          boxes == [], f"(got {boxes})")

    # No engine detection this turn → the LLM tag is all we have: convert its
    # screenshot-space coords to physical and frame with an estimate.
    pts.clear(); boxes.clear()
    mgr._turn_detected = None
    mgr._turn_detected_bbox = None
    mgr._turn_bbox_emitted = False
    mgr._turn_screenshots = [ScreenShot(
        index=1, width=1280, height=720, base64_jpeg="",
        physical_width=2560, physical_height=1440,
        physical_left=0, physical_top=0, dpi_scale=1.0,
        logical_left=0, logical_top=0)]
    mgr._parse_points("[POINT:640,360:link:screen1]")
    check("LLM-only point scales screenshot->physical",
          pts and pts[-1] == (640 / 1280 * 2560, 360 / 720 * 1440),
          f"(got {pts[-1] if pts else None})")
    check("LLM-only point gets exactly one estimated box", len(boxes) == 1)
    check("estimated box is centred on the converted point",
          boxes and ((boxes[0][0] + boxes[0][2]) / 2,
                     (boxes[0][1] + boxes[0][3]) / 2) == (1280.0, 720.0),
          f"(got {boxes[0] if boxes else None})")
except Exception as e:
    import traceback
    print(f"  FAIL  _parse_points check raised: {e}")
    traceback.print_exc()
    FAILURES.append("parse-points")


print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S): {FAILURES}")
    sys.exit(1)
print("ALL TESTS PASSED")
