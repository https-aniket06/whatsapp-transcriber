import os
import sys
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from windows_app.engine_client import (
    EngineClient,
    launch_at_startup_enabled,
    set_launch_at_startup,
)
from windows_app.wasapi_recorder import WasapiCallRecorder


def create_waveform_icon() -> QtGui.QIcon:
    """Draw a crisp 64x64 waveform icon for the Windows system tray and window."""
    pixmap = QtGui.QPixmap(64, 64)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.setBrush(QtGui.QColor("#25D366"))
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)

    painter.setBrush(QtGui.QColor("#FFFFFF"))
    bars = [(14, 24, 6, 16), (23, 16, 6, 32), (32, 10, 6, 44), (41, 18, 6, 28), (50, 26, 6, 12)]
    for x, y, w, h in bars:
        painter.drawRoundedRect(x, y, w, h, 3, 3)
    painter.end()
    return QtGui.QIcon(pixmap)


class SettingsDialog(QtWidgets.QDialog):
    """Settings dialog for Windows Startup, Telegram forwarding, and MCP Agent Access."""

    def __init__(self, client: EngineClient, parent=None):
        super().__init__(parent)
        self.client = client
        self.setWindowTitle("Settings — WhatsApp Transcriber")
        self.resize(520, 400)

        layout = QtWidgets.QVBoxLayout(self)
        tabs = QtWidgets.QTabWidget()
        layout.addWidget(tabs)

        # General Tab
        general = QtWidgets.QWidget()
        gen_layout = QtWidgets.QVBoxLayout(general)
        self.startup_cb = QtWidgets.QCheckBox("Launch automatically when Windows starts (HKCU Run)")
        self.startup_cb.setChecked(launch_at_startup_enabled())
        self.startup_cb.toggled.connect(self._toggle_startup)
        gen_layout.addWidget(self.startup_cb)

        data_label = QtWidgets.QLabel(f"Data directory:\n{self.client.data_dir}")
        data_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        gen_layout.addWidget(data_label)
        gen_layout.addStretch()
        tabs.addTab(general, "General")

        # Telegram Tab
        telegram = QtWidgets.QWidget()
        tg_form = QtWidgets.QFormLayout(telegram)
        self.tg_token = QtWidgets.QLineEdit()
        self.tg_token.setPlaceholderText("123456:ABC-DEF... (from @BotFather)")
        self.tg_token.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.tg_chat = QtWidgets.QLineEdit()
        self.tg_chat.setPlaceholderText("Numeric chat or channel ID")
        tg_form.addRow("Bot Token:", self.tg_token)
        tg_form.addRow("Chat ID:", self.tg_chat)

        tg_btns = QtWidgets.QHBoxLayout()
        save_tg = QtWidgets.QPushButton("Save & Connect")
        save_tg.clicked.connect(self._save_telegram)
        disc_tg = QtWidgets.QPushButton("Disconnect")
        disc_tg.clicked.connect(self._disconnect_telegram)
        tg_btns.addWidget(save_tg)
        tg_btns.addWidget(disc_tg)
        tg_form.addRow(tg_btns)
        self.tg_status = QtWidgets.QLabel("")
        tg_form.addRow(self.tg_status)
        tabs.addTab(telegram, "Telegram")

        # Agent Access (MCP) Tab
        mcp = QtWidgets.QWidget()
        mcp_layout = QtWidgets.QVBoxLayout(mcp)
        mcp_layout.addWidget(
            QtWidgets.QLabel(
                "Paste this JSON into Claude Desktop (%APPDATA%\\Claude\\claude_desktop_config.json)\n"
                "or Cursor (%USERPROFILE%\\.cursor\\mcp.json) to expose transcripts read-only:"
            )
        )
        self.mcp_text = QtWidgets.QPlainTextEdit(self.client.mcp_config_json())
        self.mcp_text.setReadOnly(True)
        mcp_layout.addWidget(self.mcp_text)
        copy_mcp = QtWidgets.QPushButton("Copy MCP JSON Config")
        copy_mcp.clicked.connect(self._copy_mcp)
        mcp_layout.addWidget(copy_mcp)
        tabs.addTab(mcp, "Agent Access (MCP)")

        close_btn = QtWidgets.QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn, alignment=QtCore.Qt.AlignmentFlag.AlignRight)

    def _toggle_startup(self, checked: bool) -> None:
        try:
            set_launch_at_startup(checked)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Startup Error", str(exc))

    def _save_telegram(self) -> None:
        try:
            self.client.telegram_update(self.tg_token.text().strip(), self.tg_chat.text().strip())
            self.tg_status.setText("Telegram forwarding connected.")
        except Exception as exc:
            self.tg_status.setText(f"Error: {exc}")

    def _disconnect_telegram(self) -> None:
        try:
            self.client.telegram_update(disconnect=True)
            self.tg_status.setText("Telegram forwarding disconnected.")
        except Exception as exc:
            self.tg_status.setText(f"Error: {exc}")

    def _copy_mcp(self) -> None:
        QtWidgets.QApplication.clipboard().setText(self.mcp_text.toPlainText())
        QtWidgets.QMessageBox.information(self, "Copied", "MCP JSON config copied to clipboard.")


class TranscriberWindow(QtWidgets.QMainWindow):
    """Main Windows desktop window for WhatsApp Transcriber."""

    def __init__(self, client: EngineClient, recorder: WasapiCallRecorder, tray: QtWidgets.QSystemTrayIcon):
        super().__init__()
        self.client = client
        self.recorder = recorder
        self.tray = tray
        self._current_job_ids: list[str] = []
        self._transcript_dir: Path | None = None

        self.setWindowTitle("WhatsApp Transcriber for Windows")
        self.setWindowIcon(create_waveform_icon())
        self.resize(780, 560)

        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QVBoxLayout(central)

        # Top Bar
        top = QtWidgets.QHBoxLayout()
        self.status_label = QtWidgets.QLabel("Status: Checking...")
        self.status_label.setStyleSheet("font-weight: bold;")
        top.addWidget(self.status_label)
        top.addStretch()

        self.pause_btn = QtWidgets.QPushButton("Pause")
        self.pause_btn.clicked.connect(self.toggle_pause)
        top.addWidget(self.pause_btn)

        refresh_btn = QtWidgets.QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh_state)
        top.addWidget(refresh_btn)

        folder_btn = QtWidgets.QPushButton("Transcripts Folder")
        folder_btn.clicked.connect(self.open_transcripts_folder)
        top.addWidget(folder_btn)

        settings_btn = QtWidgets.QPushButton("Settings")
        settings_btn.clicked.connect(self.open_settings)
        top.addWidget(settings_btn)
        root.addLayout(top)

        # Split View: Contacts (Left) + Transcript Preview (Right)
        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        self.search_box = QtWidgets.QLineEdit()
        self.search_box.setPlaceholderText("Filter contacts...")
        self.search_box.textChanged.connect(self.load_contacts)
        left_layout.addWidget(self.search_box)

        self.contacts_list = QtWidgets.QListWidget()
        self.contacts_list.currentItemChanged.connect(self.on_contact_selected)
        left_layout.addWidget(self.contacts_list)
        splitter.addWidget(left)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        self.transcript_view = QtWidgets.QPlainTextEdit()
        self.transcript_view.setReadOnly(True)
        self.transcript_view.setPlaceholderText("Select a contact to view and copy their transcripts.")
        right_layout.addWidget(self.transcript_view)

        copy_btn = QtWidgets.QPushButton("Copy for Agent (Ctrl+C)")
        copy_btn.setShortcut(QtGui.QKeySequence("Ctrl+C"))
        copy_btn.clicked.connect(self.copy_transcript)
        right_layout.addWidget(copy_btn, alignment=QtCore.Qt.AlignmentFlag.AlignRight)
        splitter.addWidget(right)
        splitter.setSizes([260, 520])
        root.addWidget(splitter, stretch=1)

        # Bottom Call Recording Bar (WASAPI)
        rec_bar = QtWidgets.QHBoxLayout()
        self.rec_status = QtWidgets.QLabel("WASAPI Call Recorder: Idle")
        rec_bar.addWidget(self.rec_status)
        rec_bar.addStretch()
        self.rec_btn = QtWidgets.QPushButton("Record Call")
        self.rec_btn.clicked.connect(self.toggle_recording)
        rec_bar.addWidget(self.rec_btn)
        root.addLayout(rec_bar)

        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._update_recording_timer)
        self._timer.start(500)

        self.refresh_state()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        event.ignore()
        self.hide()
        self.tray.showMessage(
            "WhatsApp Transcriber",
            "Running in the system tray. Right-click the icon to quit.",
            QtWidgets.QSystemTrayIcon.MessageIcon.Information,
            2500,
        )

    def refresh_state(self) -> None:
        try:
            st = self.client.status()
            conn = st.get("connection", "stopped")
            paused = st.get("paused", False)
            self._paused = bool(paused)
            if st.get("output"):
                self._transcript_dir = Path(st["output"])
            self.pause_btn.setText("Resume" if paused else "Pause")
            if not st.get("configured"):
                self.status_label.setText("Status: Setup required (run manage.py or configure data dir)")
            elif paused:
                self.status_label.setText("Status: Paused")
            else:
                self.status_label.setText(f"Status: {conn.capitalize()}")
            self.load_contacts()
        except Exception as exc:
            self.status_label.setText(f"Status: {exc}")

    def load_contacts(self) -> None:
        self.contacts_list.clear()
        try:
            res = self.client.list_people(self.search_box.text().strip())
            for person in res.get("people", []):
                name = person.get("name") or person.get("key")
                count = person.get("count", 0)
                item = QtWidgets.QListWidgetItem(f"{name} ({count})")
                item.setData(QtCore.Qt.ItemDataRole.UserRole, person.get("key"))
                self.contacts_list.addItem(item)
        except Exception:
            pass

    def on_contact_selected(self, current: QtWidgets.QListWidgetItem | None, _previous) -> None:
        if current is None:
            return
        key = current.data(QtCore.Qt.ItemDataRole.UserRole)
        if not key:
            return
        try:
            msgs = self.client.contact_messages(key).get("messages", [])
            self._current_job_ids = [m["id"] for m in msgs[:20] if "id" in m]
            if not self._current_job_ids:
                self.transcript_view.setPlainText("")
                return
            agent_res = self.client.agent_text(self._current_job_ids)
            self.transcript_view.setPlainText(agent_res.get("text", ""))
        except Exception as exc:
            self.transcript_view.setPlainText(f"Could not load transcripts: {exc}")

    def copy_transcript(self) -> None:
        text = self.transcript_view.toPlainText()
        if text:
            QtWidgets.QApplication.clipboard().setText(text)

    def toggle_pause(self) -> None:
        try:
            self.client.set_paused(not getattr(self, "_paused", False))
            self.refresh_state()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Error", str(exc))

    def open_transcripts_folder(self) -> None:
        target = self._transcript_dir or (Path.home() / "WhatsApp Transcripts")
        target.mkdir(parents=True, exist_ok=True)
        os.startfile(str(target))

    def open_settings(self) -> None:
        SettingsDialog(self.client, self).exec()

    def toggle_recording(self) -> None:
        if self.recorder.is_recording:
            rec_id = self.recorder.stop()
            self.rec_btn.setText("Record Call")
            self.rec_status.setText("WASAPI Call Recorder: Transcribing...")
            if rec_id:
                def transcribe_bg():
                    try:
                        self.client.call(["recordings", "process", "--id", rec_id], timeout=600)
                        QtCore.QMetaObject.invokeMethod(
                            self,
                            "refresh_state",
                            QtCore.Qt.ConnectionType.QueuedConnection,
                        )
                    except Exception as exc:
                        print(f"Recording transcription error: {exc}", file=sys.stderr)
                threading.Thread(target=transcribe_bg, daemon=True).start()
        else:
            try:
                self.recorder.start()
                self.rec_btn.setText("Stop & Transcribe")
            except Exception as exc:
                QtWidgets.QMessageBox.warning(self, "WASAPI Recording Error", str(exc))

    def _update_recording_timer(self) -> None:
        if self.recorder.is_recording:
            secs = int(self.recorder.elapsed_seconds)
            self.rec_status.setText(f"WASAPI Call Recorder: Recording {secs // 60:02d}:{secs % 60:02d}")
        elif self.rec_status.text().startswith("WASAPI Call Recorder: Recording"):
            self.rec_status.setText("WASAPI Call Recorder: Idle")


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("WhatsApp Transcriber")

    client = EngineClient()
    recorder = WasapiCallRecorder(client.data_dir)
    tray = QtWidgets.QSystemTrayIcon(create_waveform_icon(), app)
    window = TranscriberWindow(client, recorder, tray)

    menu = QtWidgets.QMenu()
    open_action = menu.addAction("Open Transcriber")
    open_action.triggered.connect(lambda: (window.show(), window.activateWindow()))
    rec_action = menu.addAction("Start / Stop Call Recording")
    rec_action.triggered.connect(window.toggle_recording)
    folder_action = menu.addAction("Open Transcripts Folder")
    folder_action.triggered.connect(window.open_transcripts_folder)
    menu.addSeparator()
    quit_action = menu.addAction("Quit")

    def quit_app():
        if recorder.is_recording:
            recorder.stop()
        client.stop_worker()
        tray.hide()
        app.quit()

    quit_action.triggered.connect(quit_app)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: (window.show(), window.activateWindow())
        if reason == QtWidgets.QSystemTrayIcon.ActivationReason.Trigger
        else None
    )
    tray.show()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
