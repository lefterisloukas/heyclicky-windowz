"""
Clicky's blue buddy cursor — faithful port of the original macOS overlay.

Matches clicky-main/leanring-buddy/OverlayWindow.swift:
  - Flat solid blue equilateral triangle (#3380FF), 16×16, rotated -35°
  - Sits at (+35, +25) relative to the real cursor
  - Soft blue drop shadow (radius ~8)
  - States cross-fade in place:
      idle / speaking → triangle
      listening       → 5-bar waveform
      thinking        → rotating arc spinner
      pointing        → triangle + speech bubble ("found it!" etc.)

Multi-monitor architecture (v2):
  CursorOverlay   — QObject controller. Owns the 60 FPS tick, the spring /
                    flight / dwell state machine, and ALL positional state.
                    Public slots are unchanged from the old QWidget version.
  _ScreenOverlay  — one frameless click-through QWidget per QScreen.

Why one window per screen: Qt gives a window exactly ONE devicePixelRatio.
A single window spanning monitors with different scale factors (e.g. a 175%
primary + 100% secondary) therefore paints every position on the "other"
monitor at the wrong physical pixels — the error grows linearly with the
distance from the window origin, which is exactly the "buddy disconnects
from the cursor" bug. Per-screen windows each use their own screen's native
DPR, so painting is exact on every monitor.

COORDINATE CONTRACT: every position handed to this module — point_at(),
set_point_bbox(), add_arrow/add_circle/add_underline/add_text() — is in
PHYSICAL virtual-desktop pixels (the space Win32 GetCursorPos, UI Automation,
and mss all report). Physical space is uniform and gap-free across monitors, so the
spring and bezier-flight math needs no per-screen special-casing. The
physical → logical conversion happens exactly once, at paint time:

    window_local = (physical - screen_native_origin) / screen_dpr

On Windows, Qt keeps screen *positions* in native pixels and scales only
their sizes (the "islands" model), so screen.geometry().topLeft() IS the
screen's native origin.
"""

import ctypes
import math
import random
import time
from typing import Optional

from PyQt6.QtWidgets import QWidget, QApplication
from PyQt6.QtCore import Qt, QObject, QTimer, QPointF, QRectF
from PyQt6.QtGui import (
    QPainter, QColor, QPen, QBrush, QPainterPath, QFont,
)


MODE_IDLE      = "idle"
MODE_LISTENING = "listening"
MODE_THINKING  = "thinking"
MODE_SPEAKING  = "speaking"


# Exactly matches Swift source: buddyX = swiftUIPosition.x + 35; buddyY = +25
# (logical design units — scaled by the cursor screen's DPR at runtime)
OFFSET_X = 35
OFFSET_Y = 25

# Triangle bounding box edge (Swift: frame(width: 16, height: 16))
TRI_SIZE = 16
# Swift: .rotationEffect(.degrees(-35))
TRI_ROTATION_DEG = -35.0

# #3380FF
CURSOR_BLUE = QColor(0x33, 0x80, 0xFF)

# ── Element opacity tokens ────────────────────────────────────────────────────
# Content elements (ring stroke, annotations, bubble pill) are SOLID — only
# the soft glow halos stay translucent. The original values (ring 190,
# annotations 220, glows 35-85) read as washed-out / "too transparent" over
# busy screen content.
RING_INNER_ALPHA  = 255          # crisp highlight ring stroke
RING_HALO_ALPHA   = 90           # soft halo around the ring
ANNOTATION_ALPHA  = 255          # arrows / circles / underlines / labels
BUBBLE_GLOW_ALPHA = 110          # halo behind the speech-bubble pill
# (radius multiplier, alpha) glow layers behind the buddy triangle
GLOW_LAYERS       = ((2.2, 50), (1.6, 80), (1.15, 120))
# Smaller two-layer glow behind the waveform / thinking spinner
SMALL_GLOW_LAYERS = ((2.0, 60), (1.3, 100))

# Pointing phrases from the original
POINTER_PHRASES = (
    "right here!", "this one!", "over here!",
    "click this!", "here it is!", "found it!",
)

# Teacher-pace pointing timings (seconds)
# Flight duration scales with distance but stays slow enough to follow visually.
FLY_DURATION_MIN = 1.6
FLY_DURATION_MAX = 2.8
DWELL_SECONDS    = 4.0    # sits on the element while the LLM explains
RETURN_DURATION  = 1.4

# Highlight ring base radius (logical design units)
RING_RADIUS = 26.0

# Bounding-box rectangle (frames the detected element). Logical design units;
# the corner radius / stroke widths stay logical so the frame looks identical
# on every monitor, while the rect's position+size are physical (the element's
# real extent). Pulses in sync with the highlight ring.
BBOX_CORNER_RADIUS = 9.0    # rounded-corner radius
BBOX_STROKE        = 2.5    # crisp outline width
BBOX_HALO_STROKE   = 5.0    # soft outer halo width
BBOX_PULSE_GROW    = 3.0    # max outward "breathe" (px) at the pulse peak

# Pointing state machine
_PHASE_FOLLOW    = "follow"
_PHASE_FLYING    = "flying"
_PHASE_DWELLING  = "dwelling"
_PHASE_RETURNING = "returning"


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _physical_cursor_pos() -> QPointF:
    """Real cursor position in PHYSICAL virtual-desktop pixels.

    Qt6 makes the process per-monitor-DPI-aware, so Win32 GetCursorPos
    returns true physical pixels. We deliberately avoid QCursor.pos():
    Qt logical space is non-uniform across mixed-DPI monitors ("islands"
    with dead zones between them), which bends spring/flight math that
    crosses a screen seam.
    """
    pt = _POINT()
    try:
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return QPointF(float(pt.x), float(pt.y))
    except Exception:
        # Non-Windows / API failure: fall back to Qt (correct on single-DPI)
        from PyQt6.QtGui import QCursor
        qp = QCursor.pos()
        return QPointF(float(qp.x()), float(qp.y()))


def _screen_physical_rect(screen) -> QRectF:
    """A QScreen's bounds in physical virtual-desktop pixels.

    Qt preserves the native origin on Windows and scales only the size.
    """
    geo = screen.geometry()
    dpr = screen.devicePixelRatio() or 1.0
    return QRectF(float(geo.x()), float(geo.y()),
                  geo.width() * dpr, geo.height() * dpr)


class _ScreenOverlay(QWidget):
    """Transparent click-through window covering exactly one QScreen.

    Holds no state of its own — paints the controller's (physical-space)
    scene through this screen's own origin/DPR transform. Elements that
    fall outside this screen simply clip away, so a buddy on screen A and
    a highlight ring on screen B both render correctly, and a flight that
    crosses the seam is drawn by each window in turn.
    """

    def __init__(self, ctl: "CursorOverlay", screen):
        super().__init__()
        self._ctl = ctl
        self._qscreen = screen
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setScreen(screen)
        self.setGeometry(screen.geometry())

    # ── Painting ──────────────────────────────────────────────────────────

    def paintEvent(self, event):
        ctl = self._ctl
        geo = self._qscreen.geometry()
        # The widget's own DPR is what the painter actually maps with; it
        # matches the screen's once the window is associated correctly.
        dpr = self.devicePixelRatioF() or self._qscreen.devicePixelRatio() or 1.0
        ox, oy = float(geo.x()), float(geo.y())

        def L(px: float, py: float) -> tuple[float, float]:
            """physical virtual-desktop px → this window's logical px"""
            return ((px - ox) / dpr, (py - oy) / dpr)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Bounding box + ring go UNDER the buddy, only while pointing
        pointing = ctl._flight_phase in (_PHASE_DWELLING, _PHASE_FLYING)
        if ctl._bbox is not None and pointing:
            self._draw_bbox(p, L, dpr)
        if ctl._ring is not None and pointing:
            self._draw_ring(p, L, dpr)

        # Whiteboard annotations — drawn under the buddy too
        if ctl._annotations:
            self._draw_annotations(p, L, dpr)

        cx, cy = L(ctl._display_pos.x(), ctl._display_pos.y())

        if ctl._mode == MODE_LISTENING:
            self._draw_waveform(p, cx, cy)
        elif ctl._mode == MODE_THINKING:
            self._draw_spinner(p, cx, cy)
        else:
            # idle, speaking, pointing
            self._draw_triangle(p, cx, cy)

        if ctl._locked_pos is not None and ctl._bubble_text:
            self._draw_bubble(p, cx, cy, ctl._bubble_text)

        p.end()

    def _draw_annotations(self, p, L, dpr):
        """Render arrows / circles / underlines / text labels with TTL fade.

        Positions and content-anchored sizes (radius, underline width) are
        physical → divided by dpr; stylistic strokes/fonts stay logical so
        they look identical on every screen.
        """
        ctl = self._ctl
        now = time.monotonic()
        keep = []
        for ann in ctl._annotations:
            age = now - ann["born"]
            if age > ann["ttl"]:
                continue
            keep.append(ann)
            # Fade alpha in last 25% of TTL
            alpha = 1.0
            if age > ann["ttl"] * 0.75:
                alpha = max(0.0, 1.0 - (age - ann["ttl"] * 0.75) / (ann["ttl"] * 0.25))
            col = QColor(CURSOR_BLUE)
            col.setAlpha(int(ANNOTATION_ALPHA * alpha))
            kind = ann["kind"]
            if kind == "arrow":
                x1, y1, x2, y2 = ann["args"]
                self._paint_arrow(p, *L(x1, y1), *L(x2, y2), col)
            elif kind == "circle":
                x, y, r = ann["args"]
                self._paint_annotation_circle(p, *L(x, y), r / dpr, col)
            elif kind == "underline":
                x, y, w = ann["args"]
                self._paint_underline(p, *L(x, y), w / dpr, col)
            elif kind == "text":
                x, y, txt = ann["args"]
                self._paint_text(p, *L(x, y), txt, col)
        ctl._annotations = keep

    def _paint_arrow(self, p, x1, y1, x2, y2, col):
        pen = QPen(col, 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        # Arrowhead
        ang = math.atan2(y2 - y1, x2 - x1)
        head_len = 14
        for sign in (-1, 1):
            ax = x2 - head_len * math.cos(ang + sign * math.radians(28))
            ay = y2 - head_len * math.sin(ang + sign * math.radians(28))
            p.drawLine(QPointF(x2, y2), QPointF(ax, ay))

    def _paint_annotation_circle(self, p, x, y, r, col):
        pen = QPen(col, 3)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(x, y), r, r)

    def _paint_underline(self, p, x, y, w, col):
        pen = QPen(col, 4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(x, y), QPointF(x + w, y))

    def _paint_text(self, p, x, y, text, col):
        font = QFont("Segoe UI", 11, QFont.Weight.Bold)
        p.setFont(font)
        p.setPen(QPen(col, 1))
        p.drawText(QPointF(x, y), text)

    def _draw_bbox(self, p, L, dpr):
        """Rounded blue rectangle framing the detected element.

        Corners are converted physical → this window's logical px; the box
        gently breathes (grows/shrinks a couple px) in sync with the ring so
        it reads as a live highlight rather than a static border. A soft halo
        sits under a crisp outline, matching the ring's two-layer look.
        """
        ctl = self._ctl
        l_p, t_p, r_p, b_p = ctl._bbox
        lx, ly = L(l_p, t_p)
        rx, ry = L(r_p, b_p)
        # Normalize so width/height are positive regardless of corner order.
        x0, y0 = min(lx, rx), min(ly, ry)
        w, h = abs(rx - lx), abs(ry - ly)

        pulse = (math.sin(ctl._ring_phase) + 1) / 2     # 0..1
        grow = pulse * BBOX_PULSE_GROW
        rect = QRectF(x0 - grow, y0 - grow, w + 2 * grow, h + 2 * grow)

        # Soft outer halo
        glow = QColor(CURSOR_BLUE)
        glow.setAlpha(RING_HALO_ALPHA)
        p.setPen(QPen(glow, BBOX_HALO_STROKE))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(-2, -2, 2, 2),
                          BBOX_CORNER_RADIUS + 2, BBOX_CORNER_RADIUS + 2)

        # Crisp inner outline
        inner = QColor(CURSOR_BLUE)
        inner.setAlpha(RING_INNER_ALPHA)
        p.setPen(QPen(inner, BBOX_STROKE))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, BBOX_CORNER_RADIUS, BBOX_CORNER_RADIUS)

    def _draw_ring(self, p, L, dpr):
        """Pulsing blue ring around the detected UI element."""
        ctl = self._ctl
        rx_p, ry_p, base_r_p = ctl._ring
        rx, ry = L(rx_p, ry_p)
        pulse = (math.sin(ctl._ring_phase) + 1) / 2   # 0..1
        r = base_r_p / dpr + pulse * 6
        # Outer halo
        glow = QColor(CURSOR_BLUE)
        glow.setAlpha(RING_HALO_ALPHA)
        pen = QPen(glow, 4)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(rx, ry), r + 3, r + 3)
        # Crisp inner ring
        inner = QColor(CURSOR_BLUE)
        inner.setAlpha(RING_INNER_ALPHA)
        pen = QPen(inner, 2)
        p.setPen(pen)
        p.drawEllipse(QPointF(rx, ry), r, r)

    def _draw_triangle(self, p, cx, cy):
        """Flat blue equilateral triangle, rotated -35° → cursor-like tilt."""
        ctl = self._ctl
        size = TRI_SIZE
        height = size * math.sqrt(3) / 2

        # Build triangle in local coords, then rotate/translate
        path = QPainterPath()
        path.moveTo(0, -height / 1.5)              # top vertex
        path.lineTo(-size / 2, height / 3)         # bottom-left
        path.lineTo( size / 2, height / 3)         # bottom-right
        path.closeSubpath()

        p.save()
        p.translate(cx, cy)

        # Glow — drawn unrotated so it's a round halo
        glow = QColor(CURSOR_BLUE)
        for i, (r_mul, alpha) in enumerate(GLOW_LAYERS):
            glow.setAlpha(alpha)
            p.setBrush(QBrush(glow))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(0, 0), size * r_mul * 0.5, size * r_mul * 0.5)

        p.rotate(ctl._rotation_deg)
        p.scale(ctl._flight_scale, ctl._flight_scale)
        p.setBrush(QBrush(CURSOR_BLUE))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPath(path)

        p.restore()

    def _draw_waveform(self, p, cx, cy):
        """5 vertical rounded bars reacting to audio (mirrors BlueCursorWaveformView)."""
        ctl = self._ctl
        bar_count = 5
        profile = (0.4, 0.7, 1.0, 0.7, 0.4)
        bar_w = 2.0
        spacing = 2.0
        total_w = bar_count * bar_w + (bar_count - 1) * spacing

        # Glow behind bars
        glow = QColor(CURSOR_BLUE)
        for r_mul, a in SMALL_GLOW_LAYERS:
            glow.setAlpha(a)
            p.setBrush(QBrush(glow))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(cx, cy), 10 * r_mul, 10 * r_mul)

        p.setBrush(QBrush(CURSOR_BLUE))
        p.setPen(Qt.PenStyle.NoPen)

        for i in range(bar_count):
            phase = ctl._phase * 1.8 + i * 0.35
            reactive = ctl._audio_level * 10 * profile[i]
            idle_pulse = (math.sin(phase) + 1) / 2 * 1.5
            h = 3 + reactive + idle_pulse
            x = cx - total_w / 2 + i * (bar_w + spacing)
            y = cy - h / 2
            p.drawRoundedRect(QRectF(x, y, bar_w, h), 1.2, 1.2)

    def _draw_spinner(self, p, cx, cy):
        """Rotating arc — mirrors BlueCursorSpinnerView (trim 0.15 → 0.85)."""
        ctl = self._ctl
        diameter = 14.0
        rect = QRectF(cx - diameter / 2, cy - diameter / 2, diameter, diameter)

        # Glow
        glow = QColor(CURSOR_BLUE)
        for r_mul, a in SMALL_GLOW_LAYERS:
            glow.setAlpha(a)
            p.setBrush(QBrush(glow))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(cx, cy), diameter * r_mul * 0.5, diameter * r_mul * 0.5)

        pen = QPen(CURSOR_BLUE, 2.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        # 70% of the circle (0.15→0.85), rotating
        start_deg = -ctl._spin_phase * 180 / math.pi * 2
        span_deg = 252   # 0.7 * 360
        p.drawArc(rect, int(start_deg * 16) % (360 * 16), int(span_deg * 16))

    def _draw_bubble(self, p, cx, cy, label: str):
        """Speech bubble next to the buddy, matches Swift pill style."""
        ctl = self._ctl
        font = QFont("Segoe UI", 9, QFont.Weight.Medium)
        p.setFont(font)
        fm = p.fontMetrics()

        pad_x, pad_y = 8, 4
        tw = fm.horizontalAdvance(label) + pad_x * 2
        th = fm.height() + pad_y * 2

        # Swift positions bubble at (cursor.x + 10 + bubbleW/2, cursor.y + 18)
        box_x = cx + 10
        box_y = cy + 18 - th / 2

        # Apply scale-bounce entrance around the bubble's left edge
        scale = max(0.01, ctl._bubble_scale)
        p.save()
        p.translate(box_x, box_y + th / 2)
        p.scale(scale, scale)
        p.translate(-box_x, -(box_y + th / 2))

        a = int(255 * ctl._bubble_alpha)
        bg = QColor(CURSOR_BLUE)
        bg.setAlpha(a)
        glow = QColor(CURSOR_BLUE)
        glow.setAlpha(int(BUBBLE_GLOW_ALPHA * ctl._bubble_alpha))

        # Glow
        p.setBrush(QBrush(glow))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(box_x - 4, box_y - 4, tw + 8, th + 8), 9, 9)

        # Pill
        p.setBrush(QBrush(bg))
        p.drawRoundedRect(QRectF(box_x, box_y, tw, th), 6, 6)

        # Text
        text_color = QColor(255, 255, 255, a)
        p.setPen(QPen(text_color, 1))
        p.drawText(QRectF(box_x, box_y, tw, th), Qt.AlignmentFlag.AlignCenter, label)

        p.restore()


class CursorOverlay(QObject):
    """Controller for the per-screen overlay windows. Public API matches the
    old single-window QWidget version, so main.py wiring is unchanged."""

    def __init__(self):
        super().__init__()

        # Spring follow state — ALL positions in physical virtual-desktop px
        self._display_pos = QPointF(0, 0)
        self._vel = QPointF(0, 0)
        self._mode: str = MODE_IDLE
        self._audio_level: float = 0.0
        self._phase: float = 0.0

        # Pointing / speech bubble
        self._locked_pos: Optional[QPointF] = None
        self._bubble_text: str = ""
        self._bubble_alpha: float = 0.0
        self._bubble_scale: float = 0.5
        self._rotation_deg: float = TRI_ROTATION_DEG

        # Bezier flight state (teacher pace)
        self._flight_phase: str = _PHASE_FOLLOW
        self._fly_start_pos = QPointF(0, 0)
        self._fly_end_pos   = QPointF(0, 0)
        self._fly_control   = QPointF(0, 0)
        self._fly_t0: float = 0.0
        self._fly_duration: float = 1.8
        self._flight_scale: float = 1.0
        self._dwell_until: float = 0.0
        # When True, dwell never expires — manager releases after TTS finishes
        self._hold_dwell: bool = False

        # Slow mode — doubles flight + dwell so Clicky feels more like a teacher
        self._slow_mode: bool = False

        # Optional highlight ring around detected element (x, y, radius) —
        # physical px, radius pre-scaled by the target screen's DPR
        self._ring: Optional[tuple] = None
        self._ring_phase: float = 0.0

        # Optional bounding-box rectangle framing the detected element —
        # (left, top, right, bottom) in physical px. Set via set_point_bbox()
        # right after point_at(): pixel-exact for UIA/OCR hits, a modest
        # estimate for vision/LLM points. Drawn under the buddy alongside the
        # ring and cleared together with it.
        self._bbox: Optional[tuple] = None

        # Whiteboard annotations — list of dicts painted each tick.
        # Each item: {"kind": "arrow"|"circle"|"text"|"underline", "args": (...),
        #             "born": time, "ttl": seconds}   (args in physical px)
        self._annotations: list[dict] = []

        # Thinking spinner phase
        self._spin_phase: float = 0.0

        # One transparent click-through window per screen
        self._windows: list[_ScreenOverlay] = []
        self._visible = False
        self._build_windows()
        app = QApplication.instance()
        app.screenAdded.connect(self._on_screens_changed)
        app.screenRemoved.connect(self._on_screens_changed)

        # Seed position so we don't flash at (0, 0)
        qp = _physical_cursor_pos()
        off = self._dpr_at(qp.x(), qp.y())
        self._display_pos = QPointF(qp.x() + OFFSET_X * off, qp.y() + OFFSET_Y * off)

        # 60 FPS
        self._tick_timer = QTimer(self)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start(16)

        # Release bubble / pointing
        self._lock_timer = QTimer(self)
        self._lock_timer.setSingleShot(True)
        self._lock_timer.timeout.connect(self._release_lock)

    # ── Per-screen window management ─────────────────────────────────────────

    def _build_windows(self):
        for w in self._windows:
            try:
                w.close()
                w.deleteLater()
            except Exception:
                pass
        self._windows = []
        for s in QApplication.screens():
            w = _ScreenOverlay(self, s)
            if self._visible:
                w.show()
            self._windows.append(w)
            # Display-scale or resolution changes invalidate our geometry —
            # rebuild. Disconnect first so rebuilds don't stack connections.
            try:
                s.geometryChanged.disconnect(self._on_screens_changed)
            except Exception:
                pass
            s.geometryChanged.connect(self._on_screens_changed)

    def _on_screens_changed(self, *_args):
        self._build_windows()

    def _dpr_at(self, x: float, y: float) -> float:
        """DPR of the screen containing the given PHYSICAL point."""
        for s in QApplication.screens():
            if _screen_physical_rect(s).contains(QPointF(x, y)):
                return s.devicePixelRatio() or 1.0
        prim = QApplication.primaryScreen()
        return (prim.devicePixelRatio() or 1.0) if prim else 1.0

    def show(self):
        self._visible = True
        for w in self._windows:
            w.show()

    # ── Public API ────────────────────────────────────────────────────────────

    def set_mode(self, mode: str):
        self._mode = mode

    def set_audio_level(self, rms: float):
        # Match Swift easing: eased = pow(min(rms*2.85, 1), 0.76)
        norm = max(rms - 0.008, 0.0)
        eased = min(norm * 2.85, 1.0) ** 0.76
        self._audio_level = self._audio_level * 0.55 + eased * 0.45

    def point_at(self, x: float, y: float, label: str = ""):
        """Fly to an on-screen target at teacher pace, dwell, then fly back.

        (x, y) is the EXACT pixel of the UI element in PHYSICAL virtual-
        desktop space (what UIA / mss / GetCursorPos report). The buddy lands
        with the tip of its triangle on that pixel — the highlight ring marks
        the exact spot."""
        # Buddy's tip should sit on the target pixel. The triangle is drawn
        # centred on _display_pos, so we just plant _display_pos there.
        self._locked_pos = QPointF(x, y)
        self._bubble_text = label or random.choice(POINTER_PHRASES)
        self._bubble_scale = 0.5
        self._bubble_alpha = 0.0
        # Halo ring around the actual target pixel (radius scales with the
        # target screen's DPR so it looks the same size everywhere)
        self._ring = (x, y, RING_RADIUS * self._dpr_at(x, y))
        self._ring_phase = 0.0
        self._lock_timer.stop()   # dwell controlled by phase machine, not timer
        self._begin_flight(self._display_pos, self._locked_pos, _PHASE_FLYING)

    def set_point_bbox(self, left: float, top: float,
                       right: float, bottom: float):
        """Frame the current pointing target with a rounded rectangle.

        (left, top, right, bottom) are in PHYSICAL virtual-desktop px — the
        element's real extent from UIA/OCR (pixel-exact), or a modest estimate
        around the point for vision/LLM hits. Call right AFTER point_at(); the
        box is drawn while the buddy flies in and dwells, then cleared with the
        ring when pointing ends. point_at() deliberately does NOT touch the box
        so the LLM's echo of the same POINT tag can't downgrade a real box.
        """
        self._bbox = (float(left), float(top), float(right), float(bottom))

    def set_slow_mode(self, enabled: bool):
        """Doubles flight + dwell duration so students can track the motion."""
        self._slow_mode = enabled

    def set_point_hold(self, hold: bool):
        """Called by manager when TTS starts (True) / ends (False).
        While held, dwell never auto-expires — the buddy stays on the element
        the entire time Clicky speaks."""
        self._hold_dwell = hold
        if hold and self._flight_phase == _PHASE_DWELLING:
            self._dwell_until = float("inf")

    def release_point(self):
        """Manager signals that TTS is done — fly buddy back to cursor now."""
        self._hold_dwell = False
        if self._flight_phase == _PHASE_DWELLING:
            self._dwell_until = 0.0   # expires this tick → triggers return
        # Fade ring + bbox on next paint
        self._ring = None
        self._bbox = None
        # Drop any whiteboard annotations from this lesson too
        self._annotations = []

    # ── Whiteboard annotations (physical px) ────────────────────────────────

    def add_arrow(self, x1: float, y1: float, x2: float, y2: float,
                  ttl: float = 8.0):
        """Draw an arrow from (x1,y1) to (x2,y2). Physical screen coords."""
        self._annotations.append({
            "kind": "arrow", "args": (x1, y1, x2, y2),
            "born": time.monotonic(), "ttl": ttl,
        })

    def add_circle(self, x: float, y: float, radius: float = 30.0,
                   ttl: float = 8.0):
        self._annotations.append({
            "kind": "circle", "args": (x, y, radius),
            "born": time.monotonic(), "ttl": ttl,
        })

    def add_underline(self, x: float, y: float, width: float, ttl: float = 8.0):
        self._annotations.append({
            "kind": "underline", "args": (x, y, width),
            "born": time.monotonic(), "ttl": ttl,
        })

    def add_text(self, x: float, y: float, text: str, ttl: float = 8.0):
        self._annotations.append({
            "kind": "text", "args": (x, y, text),
            "born": time.monotonic(), "ttl": ttl,
        })

    def clear_annotations(self):
        self._annotations = []

    def _begin_flight(self, start: QPointF, end: QPointF, phase: str):
        dx, dy = end.x() - start.x(), end.y() - start.y()
        dist = math.hypot(dx, dy)
        mult = 1.7 if self._slow_mode else 1.0
        # Scale duration by distance so short hops don't feel sluggish
        dur = max(FLY_DURATION_MIN, min(FLY_DURATION_MAX, FLY_DURATION_MIN + dist / 700.0))
        if phase == _PHASE_RETURNING:
            dur = RETURN_DURATION
        dur *= mult
        # Arc up over the midpoint (cap scales with the destination screen's
        # DPR so the swoop looks the same height on every monitor)
        mid = QPointF((start.x() + end.x()) / 2, (start.y() + end.y()) / 2)
        arc_height = min(dist * 0.22, 90.0 * self._dpr_at(end.x(), end.y()))
        self._fly_control   = QPointF(mid.x(), mid.y() - arc_height)
        self._fly_start_pos = QPointF(start.x(), start.y())
        self._fly_end_pos   = QPointF(end.x(), end.y())
        self._fly_t0 = time.monotonic()
        self._fly_duration = dur
        self._flight_phase = phase
        self._vel = QPointF(0, 0)

    def hide_cursor(self):
        self._release_lock()
        self.set_mode(MODE_IDLE)

    # ── Internal ──────────────────────────────────────────────────────────────

    def _release_lock(self):
        self._locked_pos = None
        self._bubble_text = ""
        self._bubble_alpha = 0.0
        self._bubble_scale = 0.5
        self._flight_phase = _PHASE_FOLLOW
        self._flight_scale = 1.0
        self._rotation_deg = TRI_ROTATION_DEG
        self._hold_dwell = False
        self._ring = None
        self._bbox = None

    def _cursor_follow_target(self, real: QPointF) -> QPointF:
        off = self._dpr_at(real.x(), real.y())
        return QPointF(real.x() + OFFSET_X * off, real.y() + OFFSET_Y * off)

    def _repaint_all(self):
        for w in self._windows:
            w.update()

    def _tick(self):
        real = _physical_cursor_pos()

        # ── Pointing phase machine ──
        if self._flight_phase in (_PHASE_FLYING, _PHASE_RETURNING):
            elapsed = time.monotonic() - self._fly_t0
            lp = min(1.0, elapsed / max(0.001, self._fly_duration))
            # Smoothstep easing — gentle start and end, teacher-friendly
            t = lp * lp * (3.0 - 2.0 * lp)
            omt = 1.0 - t
            bx = omt * omt * self._fly_start_pos.x() \
                 + 2 * omt * t * self._fly_control.x() \
                 + t * t * self._fly_end_pos.x()
            by = omt * omt * self._fly_start_pos.y() \
                 + 2 * omt * t * self._fly_control.y() \
                 + t * t * self._fly_end_pos.y()
            self._display_pos = QPointF(bx, by)
            # Rotate to tangent so the triangle "leans into" the flight
            tgx = 2 * omt * (self._fly_control.x() - self._fly_start_pos.x()) \
                  + 2 * t * (self._fly_end_pos.x() - self._fly_control.x())
            tgy = 2 * omt * (self._fly_control.y() - self._fly_start_pos.y()) \
                  + 2 * t * (self._fly_end_pos.y() - self._fly_control.y())
            self._rotation_deg = math.degrees(math.atan2(tgy, tgx)) + 90.0
            # Swoop scale pulse at midpoint
            self._flight_scale = 1.0 + math.sin(lp * math.pi) * 0.25
            # Bubble eases in early in the flight — fully solid by ~1/3 of
            # the way (the old lp*1.4 left it see-through almost the whole
            # flight, which read as washed-out).
            if self._flight_phase == _PHASE_FLYING:
                self._bubble_alpha = min(1.0, lp * 3.0)
                self._bubble_scale = 0.5 + min(1.0, lp * 2.0) * 0.5
            if lp >= 1.0:
                if self._flight_phase == _PHASE_FLYING:
                    self._flight_phase = _PHASE_DWELLING
                    if self._hold_dwell:
                        self._dwell_until = float("inf")
                    else:
                        mult = 1.7 if self._slow_mode else 1.0
                        self._dwell_until = time.monotonic() + DWELL_SECONDS * mult
                    self._flight_scale = 1.0
                    self._rotation_deg = TRI_ROTATION_DEG
                else:  # RETURNING
                    self._release_lock()
            self._phase += 0.10
            self._ring_phase += 0.08   # keep ring + bbox breathing in flight
            self._repaint_all()
            return

        if self._flight_phase == _PHASE_DWELLING:
            # Gentle breathing pulse while the LLM explains
            breathe = 1.0 + 0.05 * math.sin(self._phase * 1.4)
            self._flight_scale = breathe
            self._bubble_alpha = min(1.0, self._bubble_alpha + 0.15)
            self._bubble_scale = self._bubble_scale + (1.0 - self._bubble_scale) * 0.15
            # Stay planted on the element
            self._display_pos = QPointF(self._locked_pos.x(), self._locked_pos.y())
            if time.monotonic() >= self._dwell_until:
                self._begin_flight(self._display_pos,
                                   self._cursor_follow_target(real),
                                   _PHASE_RETURNING)
                # Fade bubble out during return
                self._bubble_alpha = 0.0
            self._phase += 0.10
            self._ring_phase += 0.08   # ring + bbox keep pulsing while dwelling
            self._repaint_all()
            return

        # ── Normal cursor-follow spring ──
        target = self._cursor_follow_target(real)
        stiffness, damping = 0.28, 0.62

        # Spring
        ax = (target.x() - self._display_pos.x()) * stiffness
        ay = (target.y() - self._display_pos.y()) * stiffness
        self._vel = QPointF(self._vel.x() * damping + ax,
                            self._vel.y() * damping + ay)
        self._display_pos = QPointF(
            self._display_pos.x() + self._vel.x(),
            self._display_pos.y() + self._vel.y(),
        )

        self._phase += 0.10
        self._spin_phase += 0.14  # ~0.8s per rev @ 60fps matches Swift
        self._ring_phase += 0.08

        self._repaint_all()
