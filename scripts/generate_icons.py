"""Generate the site icons from the provisional monogram: a Cormorant Garamond "W" on the brand black.

Run from the repository root after `npm ci` (the font comes from node_modules/@fontsource):

    python scripts/generate_icons.py

Outputs, committed to the repository:
    static/images/favicon.svg             vector favicon (the letter is a path, no font needed)
    static/images/favicon.ico             16, 32 and 48 px, for browsers and crawlers without SVG support
    static/images/apple-touch-icon.png    180 px, home screen icon on iPhone and iPad
    static/images/icon-192.png            web app manifest
    static/images/icon-512.png            web app manifest
    static/images/icon-maskable-512.png   web app manifest, Android adaptive icon (letter inside the safe zone)

Replace this script's drawing with the master logo file once it is delivered.
"""
import struct
import zlib
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
FONT = ROOT / "node_modules/@fontsource/cormorant-garamond/files/cormorant-garamond-latin-600-normal.woff"
OUT = ROOT / "static/images"

NOIR = "#171312"  # static/css/tokens.css --noir
CREME = "#f6f0e8"  # static/css/tokens.css --creme
LETTER = "W"
SUPERSAMPLE = 8
CURVE_STEPS = 12


def woff_tables(path):
    data = path.read_bytes()
    signature, _flavor, _length, count = struct.unpack(">4sIIH", data[:14])
    if signature != b"wOFF":
        raise ValueError(f"{path} is not a WOFF 1.0 file")
    tables = {}
    for index in range(count):
        tag, offset, compressed, original, _checksum = struct.unpack(">4sIIII", data[44 + 20 * index : 64 + 20 * index])
        raw = data[offset : offset + compressed]
        tables[tag.decode()] = zlib.decompress(raw) if compressed < original else raw
    return tables


def glyph_index(cmap, codepoint):
    count = struct.unpack(">H", cmap[2:4])[0]
    for index in range(count):
        platform, encoding, offset = struct.unpack(">HHI", cmap[4 + 8 * index : 12 + 8 * index])
        if (platform, encoding) in ((3, 1), (0, 3)) and struct.unpack(">H", cmap[offset : offset + 2])[0] == 4:
            sub = cmap[offset:]
            segments = struct.unpack(">H", sub[6:8])[0] // 2
            ends = struct.unpack(f">{segments}H", sub[14 : 14 + 2 * segments])
            base = 16 + 2 * segments
            starts = struct.unpack(f">{segments}H", sub[base : base + 2 * segments])
            deltas = struct.unpack(f">{segments}h", sub[base + 2 * segments : base + 4 * segments])
            ranges_at = base + 4 * segments
            ranges = struct.unpack(f">{segments}H", sub[ranges_at : ranges_at + 2 * segments])
            for segment in range(segments):
                if starts[segment] <= codepoint <= ends[segment]:
                    if ranges[segment] == 0:
                        return (codepoint + deltas[segment]) & 0xFFFF
                    at = ranges_at + 2 * segment + ranges[segment] + 2 * (codepoint - starts[segment])
                    found = struct.unpack(">H", sub[at : at + 2])[0]
                    return (found + deltas[segment]) & 0xFFFF if found else 0
    raise ValueError(f"U+{codepoint:04X} is not in the font")


def glyph_contours(tables, glyph):
    long_offsets = struct.unpack(">h", tables["head"][50:52])[0] == 1
    loca = tables["loca"]
    if long_offsets:
        start, end = struct.unpack(">II", loca[4 * glyph : 4 * glyph + 8])
    else:
        start, end = (2 * value for value in struct.unpack(">HH", loca[2 * glyph : 2 * glyph + 4]))
    data = tables["glyf"][start:end]
    contour_count = struct.unpack(">h", data[:2])[0]
    if contour_count < 0:
        raise ValueError("composite glyphs are not supported")
    ends = struct.unpack(f">{contour_count}H", data[10 : 10 + 2 * contour_count])
    at = 10 + 2 * contour_count
    at += 2 + struct.unpack(">H", data[at : at + 2])[0]
    points = ends[-1] + 1
    flags = []
    while len(flags) < points:
        flag = data[at]
        at += 1
        flags.append(flag)
        if flag & 8:
            flags.extend([flag] * data[at])
            at += 1

    def coordinates(short, same):
        nonlocal at
        values, current = [], 0
        for flag in flags:
            if flag & short:
                delta = data[at]
                at += 1
                current += delta if flag & same else -delta
            elif not flag & same:
                current += struct.unpack(">h", data[at : at + 2])[0]
                at += 2
            values.append(current)
        return values

    xs = coordinates(2, 16)
    ys = coordinates(4, 32)
    contours, first = [], 0
    for last in ends:
        contours.append([(xs[i], ys[i], bool(flags[i] & 1)) for i in range(first, last + 1)])
        first = last + 1
    return contours


def quadratic_segments(contour):
    """Yield (start, control or None, end) segments, adding the implied on-curve points."""
    points = list(contour)
    if not points[0][2]:
        if points[-1][2]:
            points.insert(0, points.pop())
        else:
            a, b = points[-1], points[0]
            points.insert(0, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, True))
    expanded = []
    for index, point in enumerate(points):
        following = points[(index + 1) % len(points)]
        expanded.append(point)
        if not point[2] and not following[2]:
            expanded.append(((point[0] + following[0]) / 2, (point[1] + following[1]) / 2, True))
    start, control = expanded[0][:2], None
    for point in expanded[1:] + expanded[:1]:
        if not point[2]:
            control = point[:2]
            continue
        yield start, control, point[:2]
        start, control = point[:2], None


class Mark:
    """The letter outline, placed in a square of the given size."""

    def __init__(self, contours, size, letter_height):
        xs = [x for contour in contours for x, _, _ in contour]
        ys = [y for contour in contours for _, y, _ in contour]
        self.scale = letter_height * size / (max(ys) - min(ys))
        self.dx = size / 2 - (min(xs) + max(xs)) / 2 * self.scale
        self.dy = size / 2 + (min(ys) + max(ys)) / 2 * self.scale
        self.contours = contours

    def point(self, x, y):
        return self.dx + x * self.scale, self.dy - y * self.scale

    def svg_path(self):
        def fmt(*values):
            return " ".join(f"{value:.2f}".rstrip("0").rstrip(".") for value in values)

        parts = []
        for contour in self.contours:
            segments = list(quadratic_segments(contour))
            parts.append("M" + fmt(*self.point(*segments[0][0])))
            for _start, control, end in segments:
                if control is None:
                    parts.append("L" + fmt(*self.point(*end)))
                else:
                    parts.append("Q" + fmt(*self.point(*control), *self.point(*end)))
            parts.append("Z")
        return "".join(parts)

    def polygons(self):
        for contour in self.contours:
            polygon = []
            for start, control, end in quadratic_segments(contour):
                if control is None:
                    polygon.append(self.point(*end))
                    continue
                for step in range(1, CURVE_STEPS + 1):
                    t = step / CURVE_STEPS
                    x = (1 - t) ** 2 * start[0] + 2 * (1 - t) * t * control[0] + t**2 * end[0]
                    y = (1 - t) ** 2 * start[1] + 2 * (1 - t) * t * control[1] + t**2 * end[1]
                    polygon.append(self.point(x, y))
            yield polygon


def render(contours, size, letter_height, radius=0.0):
    """Draw the icon at SUPERSAMPLE times the size, then reduce it for smooth edges."""
    big = size * SUPERSAMPLE
    background = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(background).rounded_rectangle((0, 0, big - 1, big - 1), radius=radius * big, fill=NOIR)
    letter = Image.new("L", (big, big), 0)
    for polygon in Mark(contours, big, letter_height).polygons():
        # Even-odd fill: overlapping contours cancel out, so letters with counters stay open.
        layer = Image.new("L", (big, big), 0)
        ImageDraw.Draw(layer).polygon(polygon, fill=255)
        letter = ImageChops.difference(letter, layer)
    background.paste(Image.new("RGBA", (big, big), CREME), mask=letter)
    return background.resize((size, size), Image.Resampling.LANCZOS)


def main():
    tables = woff_tables(FONT)
    contours = glyph_contours(tables, glyph_index(tables["cmap"], ord(LETTER)))

    mark = Mark(contours, 64, 0.5)
    (OUT / "favicon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        f'<rect width="64" height="64" rx="14" fill="{NOIR}"/>'
        f'<path fill="{CREME}" d="{mark.svg_path()}"/></svg>\n'
    )

    tab = [render(contours, size, 0.56, radius=14 / 64) for size in (16, 32, 48)]
    tab[-1].save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)], append_images=tab[:-1])
    # iOS and Android draw their own rounded corners: these stay square and opaque.
    render(contours, 180, 0.46).convert("RGB").save(OUT / "apple-touch-icon.png", optimize=True)
    for size in (192, 512):
        render(contours, size, 0.46).convert("RGB").save(OUT / f"icon-{size}.png", optimize=True)
    # Maskable: the letter fits in the central circle (40 % radius) that every mask keeps.
    render(contours, 512, 0.34).convert("RGB").save(OUT / "icon-maskable-512.png", optimize=True)


if __name__ == "__main__":
    main()
