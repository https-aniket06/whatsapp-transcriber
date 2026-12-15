import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from platform_utils import default_data_dir, start_subprocess_kwargs, stop_process_tree

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_REG_NAME = "WhatsAppTranscriber"


def launch_at_startup_enabled() -> bool:
    """Return True if WhatsApp Transcriber is registered in HKCU Run."""
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APP_REG_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, APP_REG_NAME)
            return True
    except OSError:
        return False


def set_launch_at_startup(enabled: bool) -> None:
    """Register or remove WhatsApp Transcriber from Windows user startup (HKCU Run)."""
    if sys.platform != "win32":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APP_REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}"'
            else:
                cmd = f'"{sys.executable}" "{ROOT_DIR / "windows_app" / "main.py"}"'
            winreg.SetValueEx(key, APP_REG_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, APP_REG_NAME)
            except FileNotFoundError:
                pass


class EngineClient:
    """Subprocess bridge to app_engine.py for status, pairing, history, and worker lifecycle."""

    def __init__(self, data_dir: Path | None = None, tools_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self.tools_dir = Path(tools_dir) if tools_dir else (ROOT_DIR / "tools")
        self._worker: subprocess.Popen | None = None
        self._worker_lock = threading.Lock()

    def _base_cmd(self) -> list[str]:
        if getattr(sys, "frozen", False):
            engine_exe = Path(sys.executable).parent / "WAEngine.exe"
            if engine_exe.exists():
                return [str(engine_exe), "--tools", str(self.tools_dir), "--data", str(self.data_dir)]
        return [
            sys.executable,
            str(ROOT_DIR / "app_engine.py"),
            "--tools",
            str(self.tools_dir),
            "--data",
            str(self.data_dir),
        ]

    def call(self, args: list[str], stdin_data: dict | None = None, timeout: float = 30.0) -> dict:
        """Run a synchronous app_engine.py command and parse its JSON output."""
        cmd = [*self._base_cmd(), *args]
        payload = json.dumps(stdin_data) if stdin_data is not None else None
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            **start_subprocess_kwargs(),
        )
        try:
            stdout, stderr = proc.communicate(input=payload, timeout=timeout)
        except subprocess.TimeoutExpired:
            stop_process_tree(proc)
            raise TimeoutError("Engine command timed out.") from None
        if proc.returncode != 0:
            raise RuntimeError((stderr or stdout or "Engine error").strip())
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        return json.loads(lines[-1]) if lines else {}

    def status(self) -> dict:
        return self.call(["status"])

    def set_paused(self, paused: bool) -> dict:
        return self.call(["pause", "--value", "true" if paused else "false"])

    def list_people(self, query: str = "") -> dict:
        return self.call(["history", "people"], stdin_data={"query": query})

    def contact_messages(self, contact_key: str) -> dict:
        return self.call(["history", "messages"], stdin_data={"contact": contact_key})

    def agent_text(self, job_ids: list[str]) -> dict:
        return self.call(["history", "agent-text"], stdin_data={"ids": job_ids})

    def telegram_update(self, token: str | None = None, chat_id: str | None = None, disconnect: bool = False) -> dict:
        body = {"disconnect": True} if disconnect else {"token": token, "chat_id": chat_id}
        return self.call(["telegram"], stdin_data=body)

    def start_worker(self, on_event) -> None:
        """Start the background transcription worker and stream JSON events."""
        with self._worker_lock:
            if self._worker and self._worker.poll() is None:
                return
            proc = subprocess.Popen(
                [*self._base_cmd(), "run"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                **start_subprocess_kwargs(),
            )
            self._worker = proc

        def reader():
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    on_event(json.loads(line))
                except json.JSONDecodeError:
                    on_event({"event": "log", "message": line})
            code = proc.wait()
            on_event({"event": "stopped", "code": code})

        threading.Thread(target=reader, daemon=True).start()

    def stop_worker(self) -> None:
        with self._worker_lock:
            proc = self._worker
            self._worker = None
        if proc is not None:
            stop_process_tree(proc)

    def mcp_config_json(self) -> str:
        """Return ready-to-paste mcpServers JSON for Claude Desktop / Cursor on Windows."""
        python_cmd = sys.executable
        server_script = str(ROOT_DIR / "mcp_server.py")
        entry = {
            "command": python_cmd,
            "args": [server_script, "--data-root", str(self.data_dir)],
        }
        return json.dumps({"mcpServers": {"transcriber": entry}}, indent=2)
