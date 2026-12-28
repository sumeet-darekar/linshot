"""Obfuscation effects (blur / pixelate) computed from the original capture."""

import math
from collections import OrderedDict

import cairo
import numpy as np
from PIL import Image, ImageFilter


def _crop_rgb(surface, x, y, w, h):
    surface.flush()
    height = surface.get_height()
    stride = surface.get_stride()
    arr = np.frombuffer(surface.get_data(), dtype=np.uint8)
    arr = arr.reshape(height, stride // 4, 4)
    # cairo stores native-endian xRGB, i.e. B, G, R, x on little-endian.
    return Image.fromarray(np.ascontiguousarray(arr[y:y + h, x:x + w, 2::-1]))


def _to_surface(img):
    rgb = np.asarray(img.convert("RGB"))
    h, w = rgb.shape[:2]
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    stride = surf.get_stride()
    dst = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(h, stride // 4, 4)
    dst[:, :w, 0] = rgb[..., 2]
    dst[:, :w, 1] = rgb[..., 1]
    dst[:, :w, 2] = rgb[..., 0]
    dst[:, :w, 3] = 255
    surf.mark_dirty()
    return surf


def blur(surface, x, y, w, h, radius):
    """Gaussian-blurred copy of the given region of `surface`."""
    sw, sh = surface.get_width(), surface.get_height()
    pad = int(math.ceil(radius * 2.5))
    px1, py1 = max(0, x - pad), max(0, y - pad)
    px2, py2 = min(sw, x + w + pad), min(sh, y + h + pad)
    img = _crop_rgb(surface, px1, py1, px2 - px1, py2 - py1)
    # Blurring a reduced copy is much faster and visually identical.
    f = max(1, int(radius // 5))
    if f > 1:
        small = img.resize((max(1, img.width // f), max(1, img.height // f)),
                           Image.BOX)
        small = small.filter(ImageFilter.GaussianBlur(radius / f))
        img = small.resize(img.size, Image.BICUBIC)
    else:
        img = img.filter(ImageFilter.GaussianBlur(radius))
    img = img.crop((x - px1, y - py1, x - px1 + w, y - py1 + h))
    return _to_surface(img)


def pixelate(surface, x, y, w, h, block):
    """Mosaic copy of the given region, with `block`-pixel cells."""
    block = max(2, int(round(block)))
    img = _crop_rgb(surface, x, y, w, h)
    cols, rows = math.ceil(w / block), math.ceil(h / block)
    small = img.resize((cols, rows), Image.BOX)
    big = small.resize((cols * block, rows * block), Image.NEAREST)
    return _to_surface(big.crop((0, 0, w, h)))


class EffectCache:
    """Remembers recent effect patches so redraws stay cheap."""

    def __init__(self, base, limit=24):
        self.base = base
        self.limit = limit
        self._cache = OrderedDict()

    def get(self, kind, x, y, w, h, amount):
        key = (kind, x, y, w, h, round(amount, 2))
        hit = self._cache.get(key)
        if hit is not None:
            self._cache.move_to_end(key)
            return hit
        fn = blur if kind == "blur" else pixelate
        surf = fn(self.base, x, y, w, h, amount)
        self._cache[key] = surf
        while len(self._cache) > self.limit:
            self._cache.popitem(last=False)
        return surf
