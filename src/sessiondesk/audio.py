"""Sound of this PC for the visitors (what plays on its speakers / headphones).

WASAPI loopback of the default output device of the Windows session this process
runs in. Sent as small 20 ms chunks of 16-bit PCM at 24 kHz stereo (~770 kbit/s
while something plays; silence is not sent at all).
"""
import struct
import threading
import time
from typing import Callable, Optional

import numpy as np

OUT_RATE = 24000
CHUNK_MS = 20


def pack_chunk(pcm: bytes, rate: int = OUT_RATE, channels: int = 2) -> bytes:
    return struct.pack(">IB", rate, channels) + pcm


class LoopbackAudio:
    def __init__(self, on_chunk: Callable[[bytes], None], on_status: Optional[Callable[[], None]] = None):
        self._on_chunk = on_chunk
        self._on_status = on_status  # device or error changed: tell the viewers
        self.device = ""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.error = ""

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="AudioLoopback", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            self._set("", "Captura de som indisponível neste PC (versão sem o módulo de áudio).")
            return
        while not self._stop.is_set():
            pa = None
            stream = None
            try:
                pa = pyaudio.PyAudio()
                dev = _default_loopback(pa)
                rate = int(dev["defaultSampleRate"])
                ch = max(1, int(dev["maxInputChannels"]))

                # Callback mode: Windows calls us only while something plays (a
                # blocking read would wait forever on a silent PC and never stop).
                def on_data(data, _frames, _time, _status):
                    self._emit(data, rate, ch)
                    return (None, pyaudio.paContinue)

                stream = pa.open(
                    format=pyaudio.paInt16, channels=ch, rate=rate, input=True,
                    input_device_index=dev["index"], frames_per_buffer=rate * CHUNK_MS // 1000,
                    stream_callback=on_data,
                )
                stream.start_stream()
                self._set(str(dev.get("name", "")).replace(" [Loopback]", ""), "")
                # The default device may change (headphones plugged in): follow it.
                while not self._stop.wait(5.0):
                    if _default_changed(pa, dev) or not stream.is_active():
                        break
            except Exception as e:
                self._set("", _explain(e))
                self._stop.wait(2.0)
            finally:
                try:
                    if stream is not None:
                        stream.stop_stream()
                        stream.close()
                except Exception:
                    pass
                try:
                    if pa is not None:
                        pa.terminate()
                except Exception:
                    pass

    def _set(self, device: str, error: str) -> None:
        changed = (device, error) != (self.device, self.error)
        self.device, self.error = device, error
        if changed and self._on_status:
            try:
                self._on_status()
            except Exception:
                pass

    def status(self) -> dict:
        return {"device": self.device, "error": self.error}

    def _emit(self, data: bytes, rate: int, ch: int) -> None:
        a = np.frombuffer(data, dtype=np.int16)
        if not a.size:
            return
        a = a.reshape(-1, ch)
        a = a[:, :2] if ch >= 2 else np.repeat(a, 2, axis=1)
        if not np.any(np.abs(a) > 3):
            return  # silence: nothing to send
        if rate != OUT_RATE:
            if rate == 2 * OUT_RATE:  # 48 kHz: average pairs (also filters a little)
                n = a.shape[0] // 2 * 2
                a = ((a[:n:2].astype(np.int32) + a[1:n:2]) // 2).astype(np.int16)
            else:
                n_out = max(1, round(a.shape[0] * OUT_RATE / rate))
                src = np.arange(a.shape[0])
                dst = np.linspace(0, a.shape[0] - 1, n_out)
                a = np.stack([np.interp(dst, src, a[:, c]) for c in range(2)], axis=1).astype(np.int16)
        try:
            self._on_chunk(pack_chunk(a.astype("<i2").tobytes()))
        except Exception:
            pass


def _explain(e: Exception) -> str:
    text = str(e)
    if "loopback" in text.lower() or "default" in text.lower() or "-9996" in text or "-9998" in text:
        return ("Este usuário do Windows não tem saída de som (comum em sessão de Área de Trabalho "
                "Remota configurada como 'Não reproduzir').")
    return f"Não foi possível capturar o som: {text}"


def _default_loopback(pa) -> dict:
    """Loopback of the device Windows is playing on now.

    PyAudioWPatch matches it by NAME, which picks the wrong one when two outputs
    have the same name (common: two "Alto-falantes (High Definition Audio Device)").
    Loopbacks are listed in the same order as their outputs, so match by position."""
    import pyaudiowpatch as pyaudio

    wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
    default = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
    if default.get("isLoopbackDevice"):
        return default
    outs, loops = [], []
    for i in range(pa.get_device_count()):
        d = pa.get_device_info_by_index(i)
        if d["hostApi"] != wasapi["index"]:
            continue
        if d.get("isLoopbackDevice"):
            if d["name"] == f"{default['name']} [Loopback]":
                loops.append(d)
        elif d["maxOutputChannels"] > 0 and d["name"] == default["name"]:
            outs.append(d)
    pos = next((n for n, d in enumerate(outs) if d["index"] == default["index"]), 0)
    if pos < len(loops):
        return loops[pos]
    return pa.get_default_wasapi_loopback()


def _default_changed(pa, dev) -> bool:
    try:
        return _default_loopback(pa)["index"] != dev["index"]
    except Exception:
        return False
