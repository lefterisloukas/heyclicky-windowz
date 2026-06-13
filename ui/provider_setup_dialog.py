"""Tray-driven provider setup dialog.

Opens when the user picks a provider from the tray that doesn't have its
key set yet (first-time), or via the tray's "Configure <provider>…" item
(reconfigure). Edits `.env.local` via `Config.set_provider_api_key` /
`set_provider_base_url` so the user's real keys never land in a committed
file.

Field set is provider-driven (see `_PROVIDER_FIELDS`):
  • Claude / Gemini → API key + Model
  • OpenAI / OpenCode → API key + Base URL + Model
  • Copilot routes to the OAuth flow in main.py (not this dialog)
  • Ollama is daemon-config, deferred

On open, the dialog auto-fetches available models from the provider's
catalog endpoint so the Model field becomes a dropdown of real options
(account-specific for OpenAI, vendor catalog for the rest). If the fetch
fails (bad key, offline endpoint, missing base URL), the Model field
stays as a text input with the default value and a one-line error.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

import httpx
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QSize
from PyQt6.QtGui import QFont, QDesktopServices
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config import cfg
from ui.design import (
    BLUE_GLOW, ERROR, SUCCESS, SURFACE, TEXT_PRIMARY, TEXT_SECONDARY,
    BORDER, font,
)


# ── Provider-specific field layout ───────────────────────────────────────────
# Order matters: that's the row order in the dialog. `base_url` is optional
# per provider (only OpenAI / OpenCode expose a configurable gateway).
@dataclass(frozen=True)
class _Field:
    key: str
    label: str
    required: bool


_PROVIDER_FIELDS: dict[str, tuple[_Field, ...]] = {
    "claude": (
        _Field("api_key", "API Key *", required=True),
        _Field("model",   "Model *",   required=True),
    ),
    "openai": (
        _Field("api_key",  "API Key *", required=True),
        _Field("base_url", "Base URL",  required=False),
        _Field("model",    "Model *",   required=True),
    ),
    "gemini": (
        _Field("api_key", "API Key *", required=True),
        _Field("model",   "Model *",   required=True),
    ),
    "opencode": (
        _Field("api_key",  "API Key *", required=True),
        _Field("base_url", "Base URL",  required=False),
        _Field("model",    "Model *",   required=True),
    ),
}

# Per-provider default model values. Pre-fills the Model field on open
# (and is what gets saved if the user never types anything).
_DEFAULT_MODEL = {
    "claude":   "claude-sonnet-4-5",
    "openai":   "gpt-4o",
    "gemini":   "gemini-2.5-flash",
    "opencode": "kimi-k2.6",
}

# Per-provider base-URL defaults (only consulted when the field is present).
_DEFAULT_BASE_URL = {
    "openai":   "https://api.openai.com/v1",
    "opencode": "https://opencode.ai/zen/go/v1",
}


# ── Async-ish model fetch (QThread + httpx, so the UI stays live) ────────────

class _ModelFetcher(QThread):
    """Fetch the provider's available-model catalog.

    Emits `done(models: list[str], error: str | None)`. Runs once per
    dialog open — the user can re-trigger from the "↻ Fetch" button.
    """

    done = pyqtSignal(list, object)  # models, error (None on success)

    def __init__(self, provider: str, base_url: str, api_key: str, parent=None):
        super().__init__(parent)
        self._provider = (provider or "").strip().lower()
        self._base_url = (base_url or "").strip().rstrip("/")
        self._api_key  = (api_key  or "").strip()

    def run(self) -> None:
        try:
            models = self._fetch()
            self.done.emit(models, None)
        except Exception as e:
            self.done.emit([], str(e))

    def _fetch(self) -> list[str]:
        if not self._api_key:
            raise ValueError("Enter an API key first.")
        if self._provider == "claude":
            return self._fetch_anthropic()
        if self._provider == "openai":
            return self._fetch_openai_compat()
        if self._provider == "opencode":
            return self._fetch_openai_compat()
        if self._provider == "gemini":
            return self._fetch_gemini()
        raise ValueError(f"Model fetch not supported for {self._provider!r}.")

    def _fetch_anthropic(self) -> list[str]:
        url = "https://api.anthropic.com/v1/models"
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
        }
        with httpx.Client(timeout=8.0) as client:
            r = client.get(url, headers=headers)
            r.raise_for_status()
            data = r.json()
        return [m["id"] for m in data.get("data", []) if m.get("id")]

    def _fetch_openai_compat(self) -> list[str]:
        if not self._base_url:
            raise ValueError("Base URL is empty.")
        url = f"{self._base_url}/models"
        headers = {"Authorization": f"Bearer {self._api_key}"}
        with httpx.Client(timeout=8.0) as client:
            r = client.get(url, headers=headers)
            r.raise_for_status()
            data = r.json()
        return [m["id"] for m in data.get("data", []) if m.get("id")]

    def _fetch_gemini(self) -> list[str]:
        url = "https://generativelanguage.googleapis.com/v1beta/models"
        with httpx.Client(timeout=8.0, params={"key": self._api_key}) as client:
            r = client.get(url)
            r.raise_for_status()
            data = r.json()
        # Strip "models/" prefix that Gemini adds to the `name` field.
        out: list[str] = []
        for m in data.get("models", []):
            n = m.get("name", "")
            out.append(n.split("/", 1)[-1] if n.startswith("models/") else n)
        return [m for m in out if m]


# ── The dialog itself ───────────────────────────────────────────────────────

class ProviderSetupDialog(QDialog):
    """Configure one provider: API key, (optional) base URL, model.

    The dialog is self-contained: it doesn't talk to the manager. On
    accept, it returns the entered values via `result_data()` — main.py
    is responsible for persisting via `cfg.set_provider_api_key` and
    switching providers. The dialog edits `.env.local` ONLY via that
    cfg path (it never touches the file itself), so the data flow is
    one-way and testable.
    """

    def __init__(self, provider: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._provider = (provider or "").strip().lower()
        if self._provider not in _PROVIDER_FIELDS:
            raise ValueError(f"ProviderSetupDialog: no fields for {self._provider!r}")
        self._fields = _PROVIDER_FIELDS[self._provider]
        self._inputs: dict[str, QLineEdit | QComboBox] = {}
        self._fetcher: _ModelFetcher | None = None
        self._result: Optional[dict] = None
        self._build_ui()
        self._auto_fetch()

    # ── UI construction ──────────────────────────────────────────────────

    def _build_ui(self) -> None:
        self.setWindowTitle(f"{self._provider.title()} Setup")
        self.setModal(True)
        self.setMinimumWidth(440)
        # Stay on top of the panel so the user doesn't lose it
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)

        self.setStyleSheet(f"""
            QDialog {{
                background-color: rgb({SURFACE.red()}, {SURFACE.green()}, {SURFACE.blue()});
                color: rgb({TEXT_PRIMARY.red()}, {TEXT_PRIMARY.green()}, {TEXT_PRIMARY.blue()});
            }}
            QLabel#title {{
                font-size: 15px; font-weight: bold;
                color: rgb({TEXT_PRIMARY.red()}, {TEXT_PRIMARY.green()}, {TEXT_PRIMARY.blue()});
            }}
            QLabel#field_label {{
                color: rgb({TEXT_SECONDARY.red()}, {TEXT_SECONDARY.green()}, {TEXT_SECONDARY.blue()});
                font-size: 12px;
            }}
            QLineEdit, QComboBox {{
                background-color: rgba(40, 40, 50, 200);
                border: 1px solid rgba({BORDER.red()}, {BORDER.green()}, {BORDER.blue()}, 180);
                border-radius: 6px;
                color: rgb(220, 220, 230);
                padding: 6px 8px;
                font-size: 13px;
                selection-background-color: rgba({BLUE_GLOW.red()}, {BLUE_GLOW.green()}, {BLUE_GLOW.blue()}, 120);
            }}
            QLineEdit:focus, QComboBox:focus {{
                border: 1px solid rgba({BLUE_GLOW.red()}, {BLUE_GLOW.green()}, {BLUE_GLOW.blue()}, 180);
            }}
            QComboBox::drop-down {{
                border: none; width: 18px;
            }}
            QPushButton#fetch_btn {{
                background-color: rgba(60, 60, 75, 180);
                border: 1px solid rgba({BORDER.red()}, {BORDER.green()}, {BORDER.blue()}, 180);
                border-radius: 6px;
                color: rgb({TEXT_PRIMARY.red()}, {TEXT_PRIMARY.green()}, {TEXT_PRIMARY.blue()});
                font-size: 12px;
                padding: 4px 10px;
            }}
            QPushButton#fetch_btn:hover {{
                background-color: rgba(80, 80, 95, 220);
            }}
            QPushButton#fetch_btn:disabled {{
                color: rgba({TEXT_SECONDARY.red()}, {TEXT_SECONDARY.green()}, {TEXT_SECONDARY.blue()}, 120);
            }}
            QPushButton#link {{
                background: transparent; border: none;
                color: rgb(140, 180, 255); font-size: 12px;
                text-align: left; padding: 0;
            }}
            QPushButton#link:hover {{
                color: rgb(180, 200, 255); text-decoration: underline;
            }}
            QDialogButtonBox QPushButton {{
                background-color: rgba(60, 60, 75, 180);
                border: 1px solid rgba({BORDER.red()}, {BORDER.green()}, {BORDER.blue()}, 180);
                border-radius: 6px;
                color: rgb({TEXT_PRIMARY.red()}, {TEXT_PRIMARY.green()}, {TEXT_PRIMARY.blue()});
                font-size: 12px; padding: 6px 14px; min-width: 70px;
            }}
            QDialogButtonBox QPushButton:default {{
                background-color: rgba({BLUE_GLOW.red()}, {BLUE_GLOW.green()}, {BLUE_GLOW.blue()}, 60);
                border: 1px solid rgba({BLUE_GLOW.red()}, {BLUE_GLOW.green()}, {BLUE_GLOW.blue()}, 180);
                font-weight: 600;
            }}
            QDialogButtonBox QPushButton:hover {{
                background-color: rgba(80, 80, 95, 220);
            }}
            QDialogButtonBox QPushButton:default:hover {{
                background-color: rgba({BLUE_GLOW.red()}, {BLUE_GLOW.green()}, {BLUE_GLOW.blue()}, 90);
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(10)

        # Title
        title = QLabel(f"{self._provider.title()} Setup")
        title.setObjectName("title")
        layout.addWidget(title)

        # Pre-fill from current cfg
        prefill = cfg.get_provider_config(self._provider)

        # Build rows
        for fld in self._fields:
            row_label = QLabel(fld.label)
            row_label.setObjectName("field_label")
            layout.addWidget(row_label)

            if fld.key == "model":
                # Combo is editable so the user can type a model not in
                # the fetched list. Fetched models get appended in
                # `_on_models_fetched`.
                combo = QComboBox()
                combo.setEditable(True)
                combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                default = prefill.get("model") or _DEFAULT_MODEL.get(self._provider, "")
                if default:
                    combo.addItem(default)
                    combo.setCurrentText(default)
                self._inputs["model"] = combo
                # Row = combo + fetch button
                row = QHBoxLayout()
                row.setSpacing(8)
                row.addWidget(combo, 1)
                self._fetch_btn = QPushButton("↻ Fetch")
                self._fetch_btn.setObjectName("fetch_btn")
                self._fetch_btn.setFixedWidth(80)
                self._fetch_btn.clicked.connect(self._auto_fetch)
                row.addWidget(self._fetch_btn)
                layout.addLayout(row)
                self._fetch_status = QLabel("")
                self._fetch_status.setObjectName("field_label")
                self._fetch_status.setWordWrap(True)
                layout.addWidget(self._fetch_status)
            else:
                edit = QLineEdit()
                if fld.key == "api_key":
                    edit.setEchoMode(QLineEdit.EchoMode.Password)
                    edit.setPlaceholderText(
                        "Paste your key (leave blank to keep current)"
                        if prefill.get("api_key_present") else "Paste your key…"
                    )
                elif fld.key == "base_url":
                    edit.setPlaceholderText(
                        _DEFAULT_BASE_URL.get(self._provider, "https://…")
                    )
                    edit.setText(prefill.get("base_url") or "")
                self._inputs[fld.key] = edit
                layout.addWidget(edit)

        # Vendor key link
        vendor_url = prefill.get("vendor_key_url", "")
        if vendor_url:
            link_row = QHBoxLayout()
            link_row.setContentsMargins(0, 4, 0, 0)
            link_btn = QPushButton(f"Get your {self._provider.title()} key ↗")
            link_btn.setObjectName("link")
            link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            link_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(vendor_url)))
            link_row.addWidget(link_btn)
            link_row.addStretch(1)
            layout.addLayout(link_row)

        # Buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Save
        )
        # The Save button is the "Save & Switch" CTA from the spec.
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        save_btn.setText("Save && Switch" if self._provider != "ollama" else "Save")
        save_btn.setDefault(True)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ── Fetch flow ───────────────────────────────────────────────────────

    def _auto_fetch(self) -> None:
        # Don't kick off two fetches in parallel
        if self._fetcher and self._fetcher.isRunning():
            return
        api_key = self._inputs.get("api_key", QLineEdit()).text().strip()
        # For Gemini + Claude the base URL is fixed; for OpenAI/OpenCode
        # we read the current text-field value (pre-filled on open).
        if self._provider in ("openai", "opencode"):
            base_url = self._inputs.get("base_url", QLineEdit()).text().strip()
        else:
            base_url = ""

        if not api_key and not cfg.get_provider_config(self._provider).get("api_key_present"):
            self._fetch_status.setText("Enter a key to fetch available models.")
            return

        # If the API-key field is empty BUT the user already has one
        # saved, use the saved value for the fetch (so reconfigure works
        # without re-pasting the key).
        if not api_key:
            key_env = {
                "claude": cfg.anthropic_api_key,
                "openai": cfg.openai_api_key,
                "gemini": cfg.google_api_key,
                "opencode": cfg.opencode_api_key,
            }.get(self._provider, "")
            api_key = key_env or ""

        self._fetch_btn.setEnabled(False)
        self._fetch_status.setText("Fetching models…")
        self._fetch_status.setStyleSheet(
            f"color: rgb({TEXT_SECONDARY.red()}, {TEXT_SECONDARY.green()}, {TEXT_SECONDARY.blue()});"
        )

        self._fetcher = _ModelFetcher(self._provider, base_url, api_key, parent=self)
        self._fetcher.done.connect(self._on_models_fetched)
        self._fetcher.start()

    def _on_models_fetched(self, models: list[str], error) -> None:
        self._fetch_btn.setEnabled(True)
        if error:
            self._fetch_status.setText(f"Couldn't fetch models — using default. ({error})")
            self._fetch_status.setStyleSheet(
                f"color: rgb({ERROR.red()}, {ERROR.green()}, {ERROR.blue()});"
            )
            return
        combo = self._inputs.get("model")
        if not isinstance(combo, QComboBox):
            return
        # Preserve the current text (the user might have started typing).
        current = combo.currentText().strip()
        combo.blockSignals(True)
        combo.clear()
        for mid in models:
            combo.addItem(mid)
        if current:
            # Re-add as a custom entry if not in the list
            if combo.findText(current) < 0:
                combo.insertItem(0, current)
            combo.setCurrentText(current)
        elif combo.count():
            combo.setCurrentIndex(0)
        combo.blockSignals(False)
        if models:
            self._fetch_status.setText(f"Loaded {len(models)} models from the provider.")
            self._fetch_status.setStyleSheet(
                f"color: rgb({SUCCESS.red()}, {SUCCESS.green()}, {SUCCESS.blue()});"
            )
        else:
            self._fetch_status.setText("Provider returned no models.")

    # ── Accept / reject ──────────────────────────────────────────────────

    def reject(self) -> None:
        # Stop any in-flight model fetch so a cancelled dialog doesn't
        # leak a QThread waiting on its httpx timeout.
        self._stop_fetcher()
        super().reject()

    def accept(self) -> None:
        self._stop_fetcher()
        super().accept()

    def _stop_fetcher(self) -> None:
        f = self._fetcher
        if f and f.isRunning():
            f.requestInterruption()
            f.quit()
            f.wait(500)   # bounded — don't hang UI on a stalled endpoint

    def _on_accept(self) -> None:
        api_key_present = cfg.get_provider_config(self._provider).get("api_key_present", False)
        out: dict = {}
        for fld in self._fields:
            w = self._inputs.get(fld.key)
            if isinstance(w, QLineEdit):
                value = w.text().strip()
            elif isinstance(w, QComboBox):
                value = w.currentText().strip()
            else:
                value = ""
            # Reconfigure special-case: leaving the API key blank means
            # "keep my existing key". Sentinel `None` tells the caller
            # not to write that field at all. First-time flow (no key on
            # open) still blocks blank api_key via the required check.
            if fld.key == "api_key" and not value and api_key_present:
                out[fld.key] = None
                continue
            if fld.required and not value:
                QMessageBox.warning(
                    self, "Missing field",
                    f"{fld.label.replace(' *', '')} is required."
                )
                return
            out[fld.key] = value
        self._result = out
        self.accept()

    def result_data(self) -> Optional[dict]:
        """The entered values (None if the user cancelled)."""
        return self._result
