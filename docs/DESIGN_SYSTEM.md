# Design System

Source of truth: `ui/design.py`. Other UI files (`ui/panel.py`, `ui/tray.py`, `ui/overlay.py`, `ui/setup_wizard.py`) may apply inline `setStyleSheet()` calls outside the global stylesheet — those are documented under "Inline overrides" below.

---

## Color tokens

Defined as `QColor` constants in `ui/design.py`.

### Palette

| Token | RGB | Use |
|---|---|---|
| `BLUE_GLOW` | `rgb(0, 120, 255)` | Primary accent (waveform, hotkey button border, provider badge, breadcrumb border, tray thinking icon) |
| `BLUE_GLOW_DIM` | `rgba(0, 80, 200, 160)` | Dim accent variant (not widely used in current code) |
| `SURFACE` | `rgb(18, 18, 22)` | Panel background |
| `SURFACE_RAISED` | `rgb(28, 28, 34)` | Elevated surface variant (not yet used by current code) |
| `BORDER` | `rgb(60, 60, 75)` | Panel / card borders |
| `TEXT_PRIMARY` | `rgb(240, 240, 245)` | Main text |
| `TEXT_SECONDARY` | `rgb(140, 140, 160)` | Status text, de-emphasized labels |
| `TEXT_MUTED` | `rgb(80, 80, 100)` | Muted captions |
| `SUCCESS` | `rgb(50, 200, 100)` | Success states |
| `WARNING` | `rgb(255, 180, 0)` | Warning states |
| `ERROR` | `rgb(255, 70, 70)` | Error states |

### State colors

Used by the panel status dot, tray icon, and overlay mode. State names match `AppState` in `ui/panel.py` and `MODE_*` in `ui/overlay.py`.

| Token | RGB | State |
|---|---|---|
| `STATE_IDLE` | `rgb(80, 80, 100)` | Waiting for input |
| `STATE_LISTENING` | `rgb(50, 200, 100)` | Recording mic |
| `STATE_THINKING` | `rgb(0, 120, 255)` | LLM streaming |
| `STATE_SPEAKING` | `rgb(255, 140, 0)` | TTS playing |

### Cursor / overlay blue

`ui/overlay.py` defines its own constant (separate from the panel palette):

| Name | RGB | Use |
|---|---|---|
| `CURSOR_BLUE` | `rgb(0x33, 0x80, 0xFF)` ≈ `rgb(51, 128, 255)` | Cursor buddy body, bezier flights, highlight ring, speech bubble glow |

### Provider-badge text accent

Hard-coded `rgb(140, 180, 255)` — a lighter shade of `BLUE_GLOW`. Used for the provider badge text and the breadcrumb "🗣 You" label.

### Other inline colors (not in tokens)

| Value | Where | Context |
|---|---|---|
| `rgb(220, 220, 230)` | `PANEL_QSS` `QLabel#response`, tray menu, minimize button, model combo | Body text (between `TEXT_PRIMARY` and `TEXT_SECONDARY`) |
| `rgb(200, 200, 215)` | Model combo box text | (slightly dimmer than primary body text) |
| `rgb(100, 100, 120)` | "Model:" label, scrollbar handle | Muted caption / scrollbar |
| `rgba(40, 40, 50, 200)` | Model combo box background | Slightly raised surface |
| `rgba(80, 80, 95, 220)` | Minimize button hover | Raised on hover |
| `rgba(60, 60, 75, 180)` | Divider line | (matches `BORDER` with alpha) |
| `rgb(22, 22, 28)` | Tray menu background | Slightly different from `SURFACE` (`rgb(18, 18, 22)`) |
| `rgb(55, 55, 70)` | Tray menu border / separator | Close to `BORDER` but distinct |

---

## Font tokens

All fonts are **Segoe UI** (set in `ui.design.font()`).

| Token | Size | Weight | Use |
|---|---|---|---|
| `FONT_LABEL` | 12 | Normal | Field labels ("Model:") |
| `FONT_STATUS` | 13 | Medium | Status row text |
| `FONT_TITLE` | 15 | Bold | Panel title "Clicky" |
| `FONT_RESPONSE` | 13 | Normal | Streaming response body |

The panel's breadcrumb label and tray menu items specify their own font sizes inline (`11px`, `12px`, `13px`).

---

## Geometry tokens

| Token | Value | Use |
|---|---|---|
| `PANEL_WIDTH` | 340 | Panel widget width |
| `PANEL_HEIGHT` | 480 | Panel widget height |
| `PANEL_RADIUS` | 16 | Panel rounded corners |
| `CURSOR_RADIUS` | 18 | Cursor buddy / overlay widget radius |

### Other inline geometry (not in tokens)

| Value | Where | Context |
|---|---|---|
| `border-radius: 8px` | Provider badge, breadcrumb, tray menu, tray separator | Standard card / pill radius |
| `border-radius: 10px` | Hotkey button | Slightly larger CTA radius |
| `border-radius: 12px` | Minimize button (—"") | Circle-ish pill |
| `border-radius: 6px` | Model combo box, progress bar chunk | Tight control radius |
| `border-radius: 4px` | Tray menu selected item | Snappy hover highlight |
| `border-radius: 2px` | Vertical scrollbar handle | Slim thumb |

---

## Animation tokens

| Token | Value | Use |
|---|---|---|
| `ANIM_FAST_MS` | 150 | Snappy transitions |
| `ANIM_SLOW_MS` | 400 | Slower transitions |
| `CURSOR_ANIM_MS` | 600 | Cursor flight default |

Cursor flight duration is also scaled by distance and the slow-mode multiplier (`×1.7` when `set_slow_mode(True)`).

---

## Global stylesheet (`PANEL_QSS`)

Applied to the `QWidget#panel` root. Documented in the order it appears in `ui/design.py`.

### `QWidget#panel`
- `background-color: rgb(18, 18, 22)` (= `SURFACE`, fully opaque — no bleed-through from the screen behind the panel)
- `border: 1px solid rgba(60, 60, 75, 180)` (= `BORDER` with alpha)
- `border-radius: 16px` (= `PANEL_RADIUS`)

### `QLabel` (default)
- `color: rgb(240, 240, 245)` (= `TEXT_PRIMARY`)
- `background: transparent`

### `QLabel#title`
- `font-size: 15px`, bold
- `color: rgb(240, 240, 245)` (= `TEXT_PRIMARY`)

### `QLabel#status`
- `font-size: 12px`
- `color: rgb(140, 140, 160)` (= `TEXT_SECONDARY`)

### `QLabel#response`
- `font-size: 13px` (= `FONT_RESPONSE`)
- `color: rgb(220, 220, 230)`
- `padding: 8px`

### `QLabel#response_header`
- `font-size: 13px`
- `color: rgb(240, 240, 245)` (= `TEXT_PRIMARY`)
- `background-color: rgba(0, 120, 255, 20)` (= `BLUE_GLOW` with 8% alpha)
- `border: 1px solid rgba(0, 120, 255, 80)` (= `BLUE_GLOW` with 31% alpha)
- `border-radius: 8px`
- `padding: 8px 10px`
- `margin: 0 0 6px 0`

The breadcrumb's "🗣 You" label is rendered as rich text inside this label using `<span style='color: rgb(140,180,255); font-size: 11px;'><b>…</b></span>` (matching the provider-badge text accent). The transcript is in a plain `<span style='color: rgb(240,240,245);'>…</span>`.

### `QPushButton#hotkey_btn`
- `background-color: rgba(0, 120, 255, 30)` (= `BLUE_GLOW` with 12% alpha)
- `border: 1.5px solid rgba(0, 120, 255, 180)` (= `BLUE_GLOW` with 71% alpha)
- `border-radius: 10px`
- `color: rgb(240, 240, 245)` (= `TEXT_PRIMARY`)
- `font-size: 13px`, weight 600
- `padding: 10px 20px`
- Hover: `background-color: rgba(0, 120, 255, 60)`
- Pressed: `background-color: rgba(0, 120, 255, 100)`

### `QScrollArea`
- `background: transparent`, `border: none`

### `QScrollBar:vertical`
- `background: transparent`, `width: 4px`
- Handle: `background: rgba(100, 100, 120, 120)`, `border-radius: 2px`

---

## Inline overrides (not in `PANEL_QSS`)

These are applied via `setStyleSheet()` directly on widgets, not through the design tokens. They should be migrated into `PANEL_QSS` if/when the same visual pattern gets a second use site.

### `ui/panel.py`

**Provider badge** (`ProviderBadge.__init__`):
- `background: rgba(0,120,255,25); border: 1px solid rgba(0,120,255,100); border-radius: 8px; color: rgb(140,180,255); font-size: 11px; padding: 2px 8px`

**Minimize button** (the "—" pill):
- `background: rgba(60,60,75,180); color: rgb(220,220,230); border: none; border-radius: 12px; font-size: 14px; font-weight: bold`
- Hover: `background: rgba(80,80,95,220)`

**Header divider** (`QFrame`):
- `color: rgba(60,60,75,180)` (= `BORDER` with alpha, used as 1px line)

**Status dot** (the `●` indicator):
- `color: rgb({STATE_*.r},{STATE_*.g},{STATE_*.b}); font-size: 10px`
- Recolored at runtime from `STATE_IDLE` → `STATE_LISTENING` → `STATE_THINKING` → `STATE_SPEAKING` as the manager transitions

**"Model:" label** (above the model combo box):
- `color: rgb(100,100,120); font-size: 11px`

**Model combo box** (`QComboBox`):
- `background: rgba(40,40,50,200); border: 1px solid rgba(60,60,75,180); border-radius: 6px; color: rgb(200,200,215); padding: 2px 6px; font-size: 11px`

**Waveform bars** (custom `paintEvent`, not stylesheet):
- Per-bar color: `QColor(0, 120, 255, alpha)` with alpha derived from the current audio level (peak `min(1.0, rms * 3)`, alpha `max(80, int(level * 255))`)
- Bar geometry: `bar_w = max(3, (w - 4*12) / 12)`, rounded ends with `bar_w // 2`

**Panel background** (custom `paintEvent`, not stylesheet):
- Brush `QColor(18, 18, 22, 255)` (= `SURFACE`, fully opaque — matches the QSS rule above)
- Pen `QColor(60, 60, 75, 180), 1` (= `BORDER` with alpha)
- Drawn as a `QPainter.drawRoundedRect(self.rect(), PANEL_RADIUS, PANEL_RADIUS)` (16px) — duplicates the `QWidget#panel` QSS rule, but exists because the panel also has `WA_TranslucentBackground` which Qt uses for the custom paint path

### `ui/tray.py`

**Tray menu** (`QMenu.setStyleSheet`):
- `QMenu { background: rgb(22,22,28); border: 1px solid rgb(55,55,70); border-radius: 8px; color: rgb(220,220,230); font-size: 13px; }`
- `QMenu::item:selected { background: rgb(0,90,200); border-radius: 4px; }`
- `QMenu::separator { height: 1px; background: rgb(55,55,70); margin: 4px 8px; }`

**Tray icon** (custom paint in `_make_tray_icon(color)`):
- Filled circle of the supplied color
- Per-state colors: idle `rgb(80, 80, 120)` (note: not the same as `STATE_IDLE = rgb(80, 80, 100)` — the icon uses a slightly bluer shade), listening `rgb(50, 200, 100)`, thinking `rgb(0, 120, 255)`, speaking `rgb(255, 140, 0)`

### `ui/overlay.py`

**Cursor / flights / bubble / highlight ring**: all use `CURSOR_BLUE = QColor(0x33, 0x80, 0xFF)` (= `rgb(51, 128, 255)`). The speech bubble text uses `QColor(255, 255, 255, a)` (pure white, alpha-faded with the bubble's appearance).

Per-element alpha values are named module constants in `ui/overlay.py` (tune these, never inline literals). Content elements are deliberately **solid**; only glow halos are translucent:

| Token | Value | Use |
|---|---|---|
| `RING_INNER_ALPHA` | 255 | Highlight-ring stroke (solid) |
| `RING_HALO_ALPHA` | 90 | Soft halo around the ring **and around the bounding box** |
| `ANNOTATION_ALPHA` | 255 | Whiteboard arrows / circles / underlines / labels (TTL fade still applies) |
| `BUBBLE_GLOW_ALPHA` | 110 | Halo behind the speech-bubble pill (pill itself is solid `CURSOR_BLUE`) |
| `GLOW_LAYERS` | (2.2, 50), (1.6, 80), (1.15, 120) | Triangle-buddy glow halo (radius ×, alpha) |
| `SMALL_GLOW_LAYERS` | (2.0, 60), (1.3, 100) | Waveform / spinner glow |

**Bounding-box rectangle** (frames the pointed-at element; drawn under the buddy alongside the ring, only during the flying/dwelling phases). Uses `CURSOR_BLUE` with the ring's two alphas (`RING_HALO_ALPHA` halo under a `RING_INNER_ALPHA` outline) and pulses via the shared `_ring_phase`. Geometry is a logical-unit token set so the frame looks identical on every monitor while its position/size stay physical (the element's real extent):

| Token | Value | Use |
|---|---|---|
| `BBOX_CORNER_RADIUS` | 9.0 | Rounded-corner radius |
| `BBOX_STROKE` | 2.5 | Crisp outline width |
| `BBOX_HALO_STROKE` | 5.0 | Soft outer-halo width |
| `BBOX_PULSE_GROW` | 3.0 | Max outward "breathe" (px) at the pulse peak |

The bubble fades in over the first ~1/3 of the pointing flight (`lp * 3.0`) and at `+0.15`/frame while dwelling, so it reads as solid almost immediately.

### `ui/setup_wizard.py`

**Setup wizard** uses a **separate palette** (not shared with the main app — has its own dark theme with `background: #0e1014` etc.):
- Dialog bg: `#0e1014`, text: `#e8eaed`
- Primary button: `background: #1f6feb`, hover `#2f7fff`, disabled `#333 / #888`
- Secondary button: `transparent` text `#a0a3a8`, border `1px solid #2a2d33`, hover text `#e8eaed` border `#444`
- Progress bar track: `background: #1a1d22; border: 1px solid #2a2d33; border-radius: 6px; height: 12px; text-align: center; color: #e8eaed; font-size: 11px`
- Progress bar chunk: `background: #1f6feb; border-radius: 6px`

The wizard palette is intentionally isolated and does not use the `ui.design` tokens.

---

## Window-level attributes

**`ui/panel.py:_setup_window`** sets the panel as a translucent, frameless, always-on-top tool window:
- `Qt.WindowType.FramelessWindowHint | WindowStaysOnTopHint | Tool`
- `Qt.WidgetAttribute.WA_TranslucentBackground`
- Fixed size `PANEL_WIDTH × PANEL_HEIGHT` (340 × 480)
- `objectName = "panel"`
- Accepts drag-and-drop for documents

Child containers inside a `WA_TranslucentBackground` widget must explicitly opt in to translucency (e.g. `response_container.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)`) — otherwise Qt falls back to the OS default background and the widget shows through to the desktop.

---

## Provider badge

`PROVIDER_LABELS` in `ui/panel.py` maps provider ids to display names shown in the badge:
- `"claude"   → "Claude"`
- `"openai"   → "GPT-4o"`
- `"gemini"   → "Gemini"`
- `"copilot"  → "Copilot"`
- `"opencode" → "OpenCode"`
- `"ollama"   → f"Ollama ({cfg.ollama_model})"`

The badge itself is styled inline (see "Provider badge" above). The label updates when `refresh_for_provider(provider)` is called.
