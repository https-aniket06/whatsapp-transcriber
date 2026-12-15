import json
import math
import struct
import threading
import time
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path

from platform_utils import default_data_dir

RATE = 16000
MAX_SECONDS = 59 * 60


def _rms_int16(data: bytes) -> float:
    count = len(data) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", data[: count * 2])
    return math.sqrt(sum(s * s for s in samples) / count)


def _downsample_to_16k_mono(pcm_bytes: bytes, src_rate: int, src_channels: int) -> bytes:
    """Convert interleaved int16 PCM at src_rate/src_channels to 16 kHz mono int16 PCM."""
    if src_channels < 1:
        src_channels = 1
    total_samples = len(pcm_bytes) // 2
    frames = total_samples // src_channels
    if frames == 0:
        return b""
    samples = struct.unpack(f"<{frames * src_channels}h", pcm_bytes[: frames * src_channels * 2])
    if src_channels == 1:
        mono = samples
    else:
        mono = [
            sum(samples[i * src_channels + ch] for ch in range(src_channels)) // src_channels
            for i in range(frames)
        ]
    if src_rate == RATE:
        return struct.pack(f"<{len(mono)}h", *mono)
    step = src_rate / RATE
    out = []
    pos = 0.0
    n = len(mono)
    while int(pos) < n:
        out.append(mono[int(pos)])
        pos += step
    return struct.pack(f"<{len(out)}h", *out)


class WasapiCallRecorder:
    """Records WhatsApp system playback (WASAPI Loopback) and microphone into dual 16 kHz WAV tracks."""

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._recording_id: str | None = None
        self._started_monotonic: float = 0.0
        self._error: str | None = None

    @property
    def is_recording(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def elapsed_seconds(self) -> float:
        if not self.is_recording:
            return 0.0
        return max(0.0, time.monotonic() - self._started_monotonic)

    @property
    def current_id(self) -> str | None:
        return self._recording_id

    def start(self) -> str:
        """Start dual-track WASAPI loopback + microphone capture. Returns recording UUID."""
        if self.is_recording:
            raise RuntimeError("A recording is already active.")
        try:
            import pyaudiowpatch as pyaudio
        except ImportError as exc:
            raise RuntimeError(
                "pyaudiowpatch is required for Windows WASAPI call recording. Install it with: pip install pyaudiowpatch"
            ) from exc

        rec_id = str(uuid.uuid4())
        folder = self.data_dir / "recordings" / rec_id
        folder.mkdir(parents=True, exist_ok=True)
        started_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest_path = folder / "manifest.json"
        manifest_path.write_text(
            json.dumps({"id": rec_id, "state": "recording", "started_at": started_iso, "duration": 0.0}),
            encoding="utf-8",
        )

        self._stop_event.clear()
        self._recording_id = rec_id
        self._started_monotonic = time.monotonic()
        self._error = None

        def worker():
            pa = pyaudio.PyAudio()
            remote_wav = None
            mic_wav = None
            loop_stream = None
            mic_stream = None
            try:
                wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                default_speakers = pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
                if not default_speakers.get("isLoopbackDevice", False):
                    loopback = pa.get_wasapi_loopback_analogue(default_speakers)
                else:
                    loopback = default_speakers
                default_mic = pa.get_device_info_by_index(wasapi_info["defaultInputDevice"])

                loop_rate = int(loopback["defaultSampleRate"])
                loop_ch = max(1, int(loopback["maxInputChannels"]))
                mic_rate = int(default_mic["defaultSampleRate"])
                mic_ch = max(1, int(default_mic["maxInputChannels"]))

                remote_wav = wave.open(str(folder / "remote.wav"), "wb")
                remote_wav.setnchannels(1)
                remote_wav.setsampwidth(2)
                remote_wav.setframerate(RATE)

                mic_wav = wave.open(str(folder / "microphone.wav"), "wb")
                mic_wav.setnchannels(1)
                mic_wav.setsampwidth(2)
                mic_wav.setframerate(RATE)

                loop_stream = pa.open(
                    format=pyaudio.paInt16,
                    channels=loop_ch,
                    rate=loop_rate,
                    input=True,
                    input_device_index=int(loopback["index"]),
                    frames_per_buffer=int(loop_rate * 0.05),
                )
                mic_stream = pa.open(
                    format=pyaudio.paInt16,
                    channels=mic_ch,
                    rate=mic_rate,
                    input=True,
                    input_device_index=int(default_mic["index"]),
                    frames_per_buffer=int(mic_rate * 0.05),
                )

                while not self._stop_event.is_set():
                    if time.monotonic() - self._started_monotonic >= MAX_SECONDS:
                        break
                    loop_avail = loop_stream.get_read_available()
                    if loop_avail > 0:
                        raw_loop = loop_stream.read(loop_avail, exception_on_overflow=False)
                        remote_wav.writeframes(_downsample_to_16k_mono(raw_loop, loop_rate, loop_ch))
                    mic_avail = mic_stream.get_read_available()
                    if mic_avail > 0:
                        raw_mic = mic_stream.read(mic_avail, exception_on_overflow=False)
                        mic_wav.writeframes(_downsample_to_16k_mono(raw_mic, mic_rate, mic_ch))
                    time.sleep(0.03)
            except Exception as exc:
                self._error = str(exc)
            finally:
                for stream in (loop_stream, mic_stream):
                    if stream is not None:
                        try:
                            stream.stop_stream()
                            stream.close()
                        except Exception:
                            pass
                for wf in (remote_wav, mic_wav):
                    if wf is not None:
                        try:
                            wf.close()
                        except Exception:
                            pass
                pa.terminate()
                duration = round(time.monotonic() - self._started_monotonic, 2)
                manifest = {
                    "id": rec_id,
                    "state": "ready" if self._error is None else "failed",
                    "started_at": started_iso,
                    "duration": duration,
                }
                if self._error:
                    manifest["capture_error"] = self._error
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()
        return rec_id

    def stop(self) -> str | None:
        """Stop active WASAPI capture and return the completed recording UUID."""
        if not self.is_recording:
            return self._recording_id
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        rec_id = self._recording_id
        self._thread = None
        return rec_id
