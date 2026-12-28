import io
import threading
from typing import Optional, Tuple

import mss
from PIL import Image

TILE = 128  # screen is split in TILE x TILE squares; only changed squares are sent


class ScreenCapturer:
    """Captures the WHOLE desktop (all monitors) of the Windows session this process runs in."""

    def __init__(self, jpeg_quality: int = 75, max_width: int = 2560):
        self._jpeg_quality = jpeg_quality
        self._max_width = max_width
        self._lock = threading.Lock()
        self._sct = mss.mss()
        self._mon_index = 0  # 0 = whole desktop; 1..N = a single monitor (AnyDesk-style)
        self._read_monitor()

    def _mon(self) -> dict:
        mons = self._sct.monitors
        if not (0 <= self._mon_index < len(mons)):
            self._mon_index = 0
        return mons[self._mon_index]

    def monitor_sizes(self) -> list[list[int]]:
        """[ [w, h], ... ] for each physical monitor (not the combined desktop)."""
        with self._lock:
            return [[m["width"], m["height"]] for m in self._sct.monitors[1:]]

    def select(self, index: int) -> bool:
        """Choose which monitor to capture (0 = all). Returns True if it changed."""
        with self._lock:
            index = index if 0 <= index < len(self._sct.monitors) else 0
            if index == self._mon_index:
                return False
            self._mon_index = index
            self._read_monitor()
            return True

    def _read_monitor(self) -> None:
        mon = self._mon()  # 0 = virtual screen with every monitor; else one monitor
        self.left = mon["left"]
        self.top = mon["top"]
        self._native_w = mon["width"]
        self._native_h = mon["height"]

    def primary_size(self) -> Tuple[int, int]:
        """Native size of the whole desktop (mouse coordinates use this)."""
        return self._native_w, self._native_h

    def grab(self) -> Image.Image:
        """The selected monitor (or whole desktop), scaled down only if wider than max_width."""
        with self._lock:
            mon = self._mon()
            if (mon["width"], mon["height"], mon["left"], mon["top"]) != (
                self._native_w,
                self._native_h,
                self.left,
                self.top,
            ):
                self._read_monitor()  # resolution / monitor layout changed
            shot = self._sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.rgb)
        w, h = img.size
        if w > self._max_width:
            scale = self._max_width / float(w)
            img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.BILINEAR)
        return img

    def grab_raw(self) -> Tuple[int, int, bytes, object]:
        """Whole desktop as raw BGRA bytes (cheap, ~2 ms): compare these first and
        only build a picture when something changed."""
        with self._lock:
            mon = self._mon()
            if (mon["width"], mon["height"], mon["left"], mon["top"]) != (
                self._native_w,
                self._native_h,
                self.left,
                self.top,
            ):
                self._read_monitor()
            shot = self._sct.grab(mon)
        w, h = shot.size
        return w, h, bytes(shot.raw), shot

    def needs_scaling(self) -> bool:
        return self._native_w > self._max_width

    @staticmethod
    def raw_to_image(w: int, h: int, raw: bytes) -> Image.Image:
        return Image.frombuffer("RGB", (w, h), raw, "raw", "BGRX", 0, 1)

    def encode_tile(self, img: Image.Image, box: Tuple[int, int, int, int]) -> bytes:
        # 4:2:0 chroma (as most remote-desktop tools): ~4x faster to encode and smaller
        # than full-color 4:4:4, with almost no visible difference on screen content.
        buf = io.BytesIO()
        img.crop(box).save(buf, format="JPEG", quality=self._jpeg_quality, subsampling=2)
        return buf.getvalue()

    def reset(self) -> None:
        """Re-open the capture after errors (lock screen, resolution change)."""
        with self._lock:
            try:
                self._sct.close()
            except Exception:
                pass
            try:
                self._sct = mss.mss()
                self._read_monitor()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            self._sct.close()


def changed_tiles(
    prev: Optional[bytes], cur: bytes, w: int, h: int, tile: int = TILE, bpp: int = 3
) -> list[int]:
    """Indexes (row * cols + col) of tiles whose pixels differ between two buffers
    (bpp=3 for RGB, 4 for raw BGRA)."""
    cols = (w + tile - 1) // tile
    rows = (h + tile - 1) // tile
    if prev is None or len(prev) != len(cur):
        return list(range(cols * rows))
    if prev == cur:  # fast path: nothing changed at all
        return []
    stride = w * bpp
    out: list[int] = []
    for r in range(rows):
        y0, y1 = r * tile, min(h, (r + 1) * tile)
        # skip a whole band of rows quickly when it is identical
        band0, band1 = y0 * stride, y1 * stride
        if prev[band0:band1] == cur[band0:band1]:
            continue
        for c in range(cols):
            x0 = c * tile * bpp
            x1 = min(w, (c + 1) * tile) * bpp
            for y in range(y0, y1):
                o = y * stride
                if prev[o + x0 : o + x1] != cur[o + x0 : o + x1]:
                    out.append(r * cols + c)
                    break
    return out
