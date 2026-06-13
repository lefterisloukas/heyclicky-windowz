"""Tray-driven STT setup dialog.

Sibling to `ui/provider_setup_dialog.py` (which is LLM-only). Opens when
the user picks a cloud STT engine from the tray that doesn't have its key
set yet, or via the "Configure <active>…" reconfigure path. Edits
`.env.local` via the cfg setters so the user's real keys never land in a
committed file.

Field set per provider (v1: Groq only). Designed to be extended to
Deepgram and OpenAI Whisper in a follow-up without refactor — each
provider's `provider_config` knows its own field table.

  • Groq → API Key * (with "Test Key" button) + Model (read-only label,
    locked to `whisper-large-v3-turbo` per the Groq STT choice).

The Test button hits the OpenAI-compatible `/models` endpoint with the
bearer token — a free, account-aware reachability check that returns the
catalog count on success. Runs in a QThread so the UI stays live.
"""

from __future__ import annotations

import httpx
from typing import Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config import cfg
from ui.design import (
    BLUE_GLOW, ERROR, SUCCESS, SURFACE, TEXT_PRIMARY, TEXT_SECONDARY, BORDER,
)


# Per-provider UI definition. v1 ships with Groq only — adding Deepgram /
# OpenAI Whisper later is just a new entry + a model list.
# `model` is either a literal (read-only label) or callable → str.
_PROVIDER_FIELDS: dict[str, dict] = {
    "groq": {
        "title": "Groq Whisper",
        "key_env": "GROQ_API_KEY",
        "vendor_key_url": "https://console.groq.com/keys",
        "model": "whisper-large-v3-turbo",
        "model_blurb": (
            "Groq's fastest multilingual Whisper model — ~216× real-time, "
            "free dev tier, locked by the integration."
        ),
    },
}


# ── Async-ish key test (QThread + httpx, so the UI stays live) ────────────────

class _KeyTester(QThread):
    """Validate a Groq API key by hitting the OpenAI-compatible `/models`
    catalog. Same auth shape Groq's transcriptions endpoint uses, so a
    green check is a strong signal the dictation path will work too.

    Emits `done(ok: bool, message: str)`.
    """

    done = pyqtSignal(bool, str)

    def __init__(self, api_key: str, parent=None):
        super().__init__(parent)
        self._api_key = (api_key or "").strip()

    def run(self) -> None:
        if not self._api_key:
            self.done.emit(False, "Enter a key first.")
            return
        url = "https://api.groq.com/openai/v1/models"
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            with httpx.Client(timeout=8.0) as client:
                r = client.get(url, headers=headers)
            if r.status_code == 200:
                count = len(r.json().get("data", []))
                self.done.emit(True, f"Key valid — {count} models available.")
            elif r.status_code in (401, 403):
                self.done.emit(False, "Invalid key (401/403).")
            else:
                # Surface the upstream message if it's a short one, else
                # the status code. Never the full body — it's noisy.
                snippet = r.text.strip().splitlines()[0][:120] if r.text else ""
                self.done.emit(False, f"Groq returned {r.status_code}. {snippet}".strip())
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, f"Couldn't reach Groq — {e}")


# ── The dialog itself ────────────────────────────────────────────────────────

class STTSetupDialog(QDialog):
    """Configure one STT cloud provider.

    On accept, returns `result_data()` so the caller in main.py can
    persist via `cfg.set_stt_provider_api_key` + `cfg.set_active_stt`.
    The dialog itself never touches `.env.local` — the cfg layer is the
    single source of truth, exactly like the LLM `ProviderSetupDialog`.
    """

    def __init__(self, provider: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._provider = (provider or "").strip().lower()
        if self._provider not in _PROVIDER_FIELDS:
            raise ValueError(f"STTSetupDialog: no fields for {self._provider!r}")
        self._meta = _PROVIDER_FIELDS[self._provider]
        self._api_key_input: QLineEdit | None = None
        self._tester: _KeyTester | None = None
        self._test_status: QLabel | None = None
        self._result: Optional[dict] = None
        self._build_ui()
        # If a key is already saved, auto-test it on open so the user
        # sees green/green confirmation before they re-paste.
        if cfg.get_stt_provider_config(self._provider).get("api_key_present"):
            self._test_key()

    # ── UI construction ──────────────────────────────────────────────────

    def _build_ui(self) -> None:
        title = self._meta["title"]
        self.setWindowTitle(f"{title} Dictation Setup")
        self.setModal(True)
        self.setMinimumWidth(440)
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
            QLabel#model_value {{
                color: rgb({TEXT_PRIMARY.red()}, {TEXT_PRIMARY.green()}, {TEXT_PRIMARY.blue()});
                font-size: 13px; font-weight: 600;
                padding: 6px 8px;
                background-color: rgba(40, 40, 50, 200);
                border: 1px solid rgba({BORDER.red()}, {BORDER.green()}, {BORDER.blue()}, 180);
                border-radius: 6px;
            }}
            QLabel#model_blurb {{
                color: rgb({TEXT_SECONDARY.red()}, {TEXT_SECONDARY.green()}, {TEXT_SECONDARY.blue()});
                font-size: 11px; font-style: italic;
            }}
            QLineEdit {{
                background-color: rgba(40, 40, 50, 200);
                border: 1px solid rgba({BORDER.red()}, {BORDER.green()}, {BORDER.blue()}, 180);
                border-radius: 6px;
                color: rgb(220, 220, 230);
                padding: 6px 8px;
                font-size: 13px;
                selection-background-color: rgba({BLUE_GLOW.red()}, {BLUE_GLOW.green()}, {BLUE_GLOW.blue()}, 120);
            }}
            QLineEdit:focus {{
                border: 1px solid rgba({BLUE_GLOW.red()}, {BLUE_GLOW.green()}, {BLUE_GLOW.blue()}, 180);
            }}
            QPushButton#test_btn {{
                background-color: rgba(60, 60, 75, 180);
                border: 1px solid rgba({BORDER.red()}, {BORDER.green()}, {BORDER.blue()}, 180);
                border-radius: 6px;
                color: rgb({TEXT_PRIMARY.red()}, {TEXT_PRIMARY.green()}, {TEXT_PRIMARY.blue()});
                font-size: 12px;
                padding: 4px 10px;
            }}
            QPushButton#test_btn:hover {{
                background-color: rgba(80, 80, 95, 220);
            }}
            QPushButton#test_btn:disabled {{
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
        title_lbl = QLabel(f"{title} Dictation Setup")
        title_lbl.setObjectName("title")
        layout.addWidget(title_lbl)

        # API Key field
        key_lbl = QLabel("API Key *")
        key_lbl.setObjectName("field_label")
        layout.addWidget(key_lbl)

        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        key_input = QLineEdit()
        key_input.setEchoMode(QLineEdit.EchoMode.Password)
        prefill_key = cfg.get_stt_provider_config(self._provider).get("api_key_present")
        key_input.setPlaceholderText(
            "Paste your key (leave blank to keep current)"
            if prefill_key else "Paste your Groq key…"
        )
        self._api_key_input = key_input
        key_row.addWidget(key_input, 1)

        test_btn = QPushButton("Test Key")
        test_btn.setObjectName("test_btn")
        test_btn.setFixedWidth(80)
        test_btn.clicked.connect(self._test_key)
        key_row.addWidget(test_btn)
        layout.addLayout(key_row)

        test_status = QLabel("")
        test_status.setObjectName("field_label")
        test_status.setWordWrap(True)
        self._test_status = test_status
        layout.addWidget(test_status)

        # Model field (read-only label + blurb — locked to the chosen model)
        model_lbl = QLabel("Model")
        model_lbl.setObjectName("field_label")
        layout.addWidget(model_lbl)

        model_value = QLabel(str(self._meta["model"]))
        model_value.setObjectName("model_value")
        layout.addWidget(model_value)

        blurb = QLabel(self._meta.get("model_blurb", ""))
        blurb.setObjectName("model_blurb")
        blurb.setWordWrap(True)
        layout.addWidget(blurb)

        # Vendor key link
        vendor_url = self._meta.get("vendor_key_url", "")
        if vendor_url:
            link_row = QHBoxLayout()
            link_row.setContentsMargins(0, 4, 0, 0)
            link_btn = QPushButton(f"Get your {title} key ↗")
            link_btn.setObjectName("link")
            link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            link_btn.clicked.connect(
                lambda: QDesktopServices.openUrl(QUrl(vendor_url))
            )
            link_row.addWidget(link_btn)
            link_row.addStretch(1)
            layout.addLayout(link_row)

        # Buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Save
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        save_btn.setText("Save && Switch")
        save_btn.setDefault(True)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ── Test flow ────────────────────────────────────────────────────────

    def _test_key(self) -> None:
        if self._tester and self._tester.isRunning():
            return
        typed = (self._api_key_input.text() or "").strip() if self._api_key_input else ""
        # Reconfigure: the user may have left the field blank, so reuse the
        # saved key for the test. Same pattern as the LLM dialog.
        if not typed:
            typed = cfg.get_stt_provider_api_key(self._provider) or ""
        if not typed:
            self._set_test_status("Enter a key to test.", kind="info")
            return
        if self._api_key_input is not None:
            self._api_key_input.setEnabled(False)
        self._set_test_status("Testing…", kind="info")
        self._tester = _KeyTester(typed, parent=self)
        self._tester.done.connect(self._on_test_done)
        self._tester.start()

    def _on_test_done(self, ok: bool, message: str) -> None:
        if self._api_key_input is not None:
            self._api_key_input.setEnabled(True)
        self._set_test_status(message, kind=("ok" if ok else "err"))

    def _set_test_status(self, text: str, kind: str) -> None:
        if not self._test_status:
            return
        if kind == "ok":
            color = f"rgb({SUCCESS.red()}, {SUCCESS.green()}, {SUCCESS.blue()})"
        elif kind == "err":
            color = f"rgb({ERROR.red()}, {ERROR.green()}, {ERROR.blue()})"
        else:
            color = f"rgb({TEXT_SECONDARY.red()}, {TEXT_SECONDARY.green()}, {TEXT_SECONDARY.blue()})"
        self._test_status.setText(f"  {text}" if text else "")
        self._test_status.setStyleSheet(
            f"color: {color};"
        )

    # ── Accept / reject ──────────────────────────────────────────────────

    def reject(self) -> None:
        self._stop_tester()
        super().reject()

    def accept(self) -> None:
        self._stop_tester()
        super().accept()

    def _stop_tester(self) -> None:
        t = self._tester
        if t and t.isRunning():
            t.requestInterruption()
            t.quit()
            t.wait(500)

    def _on_accept(self) -> None:
        # Reconfigure shortcut: blank key means "keep my existing key".
        # The cfg setter treats None as a no-op.
        api_key_present = (
            cfg.get_stt_provider_config(self._provider).get("api_key_present", False)
        )
        typed_key = (self._api_key_input.text() or "").strip() if self._api_key_input else ""

        if not typed_key and not api_key_present:
            QMessageBox.warning(
                self, "Missing field", "API Key is required."
            )
            return

        self._result = {
            "api_key": typed_key if typed_key else None,
        }
        self.accept()

    def result_data(self) -> Optional[dict]:
        return self._result
