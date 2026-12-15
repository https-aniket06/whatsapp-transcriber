# WhatsApp Transcriber for Windows

A native Windows system tray application that automatically transcribes incoming WhatsApp voice notes, audio attachments, and WhatsApp calls locally on your PC. English and French are detected automatically. **Whisper.cpp** runs locally on your machine with no paid API or remote speech processing.

## Architecture & Windows Implementation

* **System Tray & Desktop UI (`windows_app/`)**: Built with **PySide6 (Qt6)** (`QSystemTrayIcon`, `QMainWindow`, `SettingsDialog`) running in the Windows notification area.
* **Local Transcription Engine (`transcriber.py`, `app_engine.py`)**: Uses a SQLite WAL job queue, `ffmpeg.exe` for 16 kHz mono PCM conversion, `whisper-cli.exe` (Whisper.cpp) for offline speech-to-text, and `wacli.exe` for WhatsApp linked-device sync.
* **Cross-Platform OS Layer (`platform_utils.py`)**:
  * **File Locking**: Uses Windows `msvcrt.locking` (`LK_LOCK` / `LK_NBLCK` / `LK_UNLCK`) in place of Unix `fcntl.flock`.
  * **Process & Pipe Supervision**: Uses Win32 `OpenProcess` / `GetExitCodeProcess`, `PeekNamedPipe`, `CREATE_NO_WINDOW` subprocess flags, and `taskkill /F /T` cleanup.
  * **Windows Startup**: Registers launch-at-login in the Windows Registry (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`).
* **Call Recording (`windows_app/wasapi_recorder.py`)**: Captures both sides of a WhatsApp Desktop call using **Windows WASAPI Loopback** (system/WhatsApp playback) + **WASAPI Microphone** via `pyaudiowpatch`, downsampling both tracks to 16 kHz mono WAV (`remote.wav` and `microphone.wav`) for speaker-labeled transcription (`app_recordings.py`).
* **Agent Access over MCP (`mcp_server.py`)**: Read-only Model Context Protocol server (`list_contacts`, `list_messages`, `read_transcripts`, `search_transcripts`) for Claude Desktop (`%APPDATA%\Claude\claude_desktop_config.json`), Cursor (`%USERPROFILE%\.cursor\mcp.json`), and VS Code.
* **Telegram Forwarding (`app_telegram.py`)**: Optional BotFather token + chat ID forwarding for newly completed voice notes.

## Running from Source (Windows 10 / 11)

1. Install Python 3.11+ and the Windows dependencies:
   ```powershell
   pip install -r requirements-windows.txt
   ```
2. Place `wacli.exe`, `ffmpeg.exe`, and `whisper-cli.exe` in `tools\` (or configure their paths).
3. Launch the Windows system tray app:
   ```powershell
   python windows_app\main.py
   ```
4. To run the MCP server standalone:
   ```powershell
   python mcp_server.py --data-root "%LOCALAPPDATA%\WhatsAppTranscriber"
   ```

## Packaging a Standalone `.exe`

```powershell
python scripts\build_windows.py
```

This freezes `app_engine.py` into `WAEngine.exe` and `windows_app\main.py` into `WhatsAppTranscriber.exe` under `dist\windows\WhatsAppTranscriber\`.

## Privacy and Local Files

* Linked-device credentials, downloaded audio, the SQLite queue, Whisper model, and rotating logs live in `%LOCALAPPDATA%\WhatsAppTranscriber`.
* Transcripts are saved in `%USERPROFILE%\WhatsApp Transcripts`.
* Speech recognition runs 100% locally on your Windows PC. Telegram forwarding and MCP agent access are opt-in.

## Testing

```powershell
python -m unittest discover -s tests -v
```
