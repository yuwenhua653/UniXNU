# SPDX-License-Identifier: MIT
"""Render two original opaque PNGs for the 414 x 896 pt, 2x phone catalog.

No host images, fonts, network requests or optional Python packages. The
asymmetric arcs and off-centre highlight make an upside-down, cropped or
wrong-appearance layer easy to distinguish on both lock and home screens.
"""
from functools import lru_cache
from math import sin
import struct
import zlib


def _chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def _colors(stops):
    """Precompute an RGB gradient with a narrow rim and soft falloff."""
    result = []
    for (a, first), (b, last) in zip(stops, stops[1:]):
        for i in range(a, b):
            u = (i-a)/(b-a)
            u *= u*(3-2*u)
            result.append(tuple(round(x + u*(y-x)) for x, y in zip(first, last)))
    return result + [stops[-1][1]]


@lru_cache(maxsize=2)
def wallpaper_png(dark=False):
    width, height = 828, 1792
    # Each gradient is parameterized by signed distance to a sweeping
    # contour. A second, rotated contour cuts across the lower third.
    sky = _colors([
        (0, (9, 12, 39) if dark else (44, 52, 137)),
        (420, (43, 33, 96) if dark else (137, 116, 212)),
        (740, (97, 43, 96) if dark else (248, 145, 147)),
        (1024, (214, 96, 108) if dark else (255, 214, 153))])
    wave = _colors([
        (0, (243, 167, 182) if dark else (255, 246, 224)),
        (5, (161, 110, 207) if dark else (245, 196, 227)),
        (70, (92, 85, 199) if dark else (179, 149, 244)),
        (320, (29, 40, 125) if dark else (74, 80, 210)),
        (700, (7, 17, 61) if dark else (26, 44, 138)),
        (1024, (5, 11, 28) if dark else (18, 32, 94))])
    sea = _colors([
        (0, (146, 235, 250) if dark else (217, 255, 251)),
        (4, (70, 184, 209) if dark else (148, 239, 245)),
        (105, (29, 120, 171) if dark else (55, 172, 223)),
        (368, (16, 42, 101) if dark else (31, 82, 180)),
        (768, (4, 19, 49) if dark else (20, 35, 115)),
        (1024, (7, 12, 33) if dark else (18, 24, 79))])
    rowlen = width*3
    raw = bytearray()
    # PNG Sub filtering keeps the pair small even at the full catalog resolution.
    columns = [(x + .5)/width for x in range(width)]
    crests = [(.79 - .56*x + .082*sin(5.4*x - 1.0),
               .54 + .38*x - .10*sin(4.9*x + .25)) for x in columns]
    pixels = bytearray(rowlen)
    # A vertical wash behind two narrow, contour-following rims keeps
    # the scanlines compressible without reducing display resolution.
    for y in range(height):
        v = (y + .5)/height
        sky_color = sky[min(1024, int(v*1450))]
        sea_index = min(1024, int(14 + max(0., v-.46)*1630))
        wave_index = min(1024, int(16 + max(0., v-.15)*1220))
        for x, (a, b) in enumerate(crests):
            if v >= b:
                color = sea[min(sea_index, int((v-b)*height)*50)]
            elif v >= a:
                color = wave[min(wave_index, int((v-a)*height)*46)]
            else:
                color = sky_color
            j = 3*x
            pixels[j], pixels[j+1], pixels[j+2] = color
        raw.append(1)
        raw.extend(pixels[:3])
        raw.extend((n-p)&255 for n, p in zip(pixels[3:], pixels))
    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', header) +
            _chunk(b'sRGB', b'\x00') + _chunk(b'IDAT', zlib.compress(raw, 9)) + _chunk(b'IEND', b''))
