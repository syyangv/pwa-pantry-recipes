"""Install-icon contracts for the approved pan-and-egg artwork."""

from __future__ import annotations

import json
import re
import struct
import zlib
from hashlib import sha256
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
STATIC_ROOT = REPO_ROOT / "app" / "static"
ICONS_DIR = STATIC_ROOT / "icons"
MANIFEST_PATH = STATIC_ROOT / "manifest.webmanifest"
INDEX_PATH = STATIC_ROOT / "index.html"
MASTER = REPO_ROOT / "docs/assets/logo/recipe-pan-egg/icon-1024.png"
MASTER_SHA256 = "534e064ff55ce43ece9729d8db337ad13a14eb36b8a5c448ca7e631033bbba32"
BACKGROUND = bytes((244, 244, 246, 255))
APPROVED_EXPORTS = {
    "icon-180-apple.png": "d8b2a3838172979793b93af7fa9044aa927f6a81cfa029669c04219bdb6e0d29",
    "icon-192.png": "ba7fbdc7fc9b614c4c4ab9658ad620fb83adbbaea723dc9522d3b04999b9e908",
    "icon-512.png": "19ed84c91929b2925e717e6079cad355f74f6afbfd5e8737a590ed8364ffc943",
    "icon-maskable-512.png": "f5be017c3ec1851cf512cfcc3f8abdf69bd2262a14b4f5a251240540bc9f24f8",
    "icon-monochrome-512.png": "40c02dac11c018e86db9d91b6d5e2c92f3ec20e173b4c5c45830ab05362ff3e7",
}

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_APPLE_TOUCH_ICON_RE = re.compile(r"<link[^>]*rel=\"apple-touch-icon\"[^>]*>")
_FAVICON_RE = re.compile(r'<link[^>]*rel="icon"[^>]*>')
_HREF_RE = re.compile(r"href=\"([^\"]+)\"")
_SIZES_RE = re.compile(r"sizes=\"([^\"]+)\"")


def _square(reference: str, sizes: str) -> int:
    match = re.fullmatch(r"(\d+)x(\d+)", sizes)
    assert match is not None, f"{reference} declares a non-square size: {sizes}"
    assert match.group(1) == match.group(2), f"{reference} is not square: {sizes}"
    return int(match.group(1))


def _apple_touch_icon_tag() -> str:
    shell = INDEX_PATH.read_text(encoding="utf-8")
    tag = _APPLE_TOUCH_ICON_RE.search(shell)
    assert tag is not None, "index.html declares no <link rel=\"apple-touch-icon\">"
    return tag.group(0)


def _apple_touch_icon_href() -> str:
    href = _HREF_RE.search(_apple_touch_icon_tag())
    assert href is not None, _apple_touch_icon_tag()
    return href.group(1)


def _icon_references() -> dict[str, int]:
    """Every icon URL the install path uses, mapped to its declared edge length.

    Read from the manifest and from the shell's `apple-touch-icon` link, so a
    new reference is covered without touching this file.
    """
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    references = {icon["src"]: _square(icon["src"], icon["sizes"]) for icon in manifest["icons"]}

    href = _apple_touch_icon_href()
    sizes = _SIZES_RE.search(_apple_touch_icon_tag())
    assert sizes is not None, _apple_touch_icon_tag()
    references[href] = _square(href, sizes.group(1))
    return references


def _paeth(left: int, up: int, up_left: int) -> int:
    estimate = left + up - up_left
    distances = (abs(estimate - left), abs(estimate - up), abs(estimate - up_left))
    return (left, up, up_left)[distances.index(min(distances))]


def _decode_rgba(path: Path) -> tuple[int, int, list[bytes]]:
    """Width, height, and unfiltered RGBA scanlines.

    RGBA 8-bit non-interlaced only, which is what the exports use. The alpha
    channel is load-bearing twice over — Chromium tints the monochrome icon from
    it and iOS composites against black — so an icon that drops it is wrong, not
    merely a different encoding.
    """
    data = path.read_bytes()
    assert data.startswith(PNG_SIGNATURE), f"{path.name} is not a PNG"

    chunks: list[tuple[bytes, bytes]] = []
    offset = len(PNG_SIGNATURE)
    while offset < len(data):
        (length,) = struct.unpack(">I", data[offset : offset + 4])
        tag = data[offset + 4 : offset + 8]
        chunks.append((tag, data[offset + 8 : offset + 8 + length]))
        offset += 12 + length

    header = next(payload for tag, payload in chunks if tag == b"IHDR")
    width, height, depth, color_type, _compression, _filter, interlace = struct.unpack(
        ">IIBBBBB", header
    )
    assert (depth, color_type, interlace) == (8, 6, 0), (
        f"{path.name} is not 8-bit non-interlaced RGBA: "
        f"depth={depth} color_type={color_type} interlace={interlace}"
    )

    raw = zlib.decompress(b"".join(payload for tag, payload in chunks if tag == b"IDAT"))
    stride = width * 4
    assert len(raw) == height * (stride + 1), f"{path.name} has a truncated image stream"

    rows: list[bytes] = []
    previous = bytes(stride)
    for index in range(height):
        start = index * (stride + 1)
        filter_type = raw[start]
        assert filter_type <= 4, f"{path.name} uses an unknown PNG filter {filter_type}"
        line = bytearray(raw[start + 1 : start + 1 + stride])
        for position in range(stride):
            left = line[position - 4] if position >= 4 else 0
            up = previous[position]
            up_left = previous[position - 4] if position >= 4 else 0
            predictor = (0, left, up, (left + up) // 2, _paeth(left, up, up_left))[filter_type]
            line[position] = (line[position] + predictor) & 0xFF
        rows.append(bytes(line))
        previous = bytes(line)
    return width, height, rows


def _pixel(rows: list[bytes], x: int, y: int) -> tuple[int, int, int, int]:
    offset = x * 4
    row = rows[y]
    return (row[offset], row[offset + 1], row[offset + 2], row[offset + 3])


def _path_for(reference: str) -> Path:
    return STATIC_ROOT / reference.lstrip("/")


def test_every_referenced_icon_resolves_to_a_file() -> None:
    references = _icon_references()
    missing = sorted(reference for reference in references if not _path_for(reference).is_file())
    assert not missing, f"referenced icons that do not exist under {ICONS_DIR}: {missing}"


def test_manifest_has_separate_install_icon_purposes() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    actual = [
        (icon["src"], icon.get("purpose", "any"), icon["sizes"], icon["type"])
        for icon in manifest["icons"]
    ]
    assert sorted(actual) == [
        ("/icons/icon-192.png", "any", "192x192", "image/png"),
        ("/icons/icon-512.png", "any", "512x512", "image/png"),
        ("/icons/icon-maskable-512.png", "maskable", "512x512", "image/png"),
        ("/icons/icon-monochrome-512.png", "monochrome", "512x512", "image/png"),
    ]


def test_favicon_reuses_the_192_any_icon() -> None:
    tag = _FAVICON_RE.search(INDEX_PATH.read_text(encoding="utf-8"))
    assert tag is not None, "index.html declares no favicon"
    href = _HREF_RE.search(tag.group())
    sizes = _SIZES_RE.search(tag.group())
    assert href is not None and href.group(1) == "/icons/icon-192.png"
    assert sizes is not None and _square(href.group(1), sizes.group(1)) == 192


def test_referenced_icons_are_pngs_of_their_declared_size() -> None:
    for reference, size in _icon_references().items():
        path = _path_for(reference)
        assert path.stat().st_size > 0, f"{path.name} is empty"
        width, height, _rows = _decode_rgba(path)
        assert (width, height) == (size, size), (
            f"{path.name} is {width}x{height} but the reference declares {size}x{size}"
        )


def test_referenced_icons_have_visible_content() -> None:
    for reference in _icon_references():
        path = _path_for(reference)
        width, height, rows = _decode_rgba(path)
        colors = {row[offset : offset + 4] for row in rows for offset in range(0, len(row), 4)}
        assert len(colors) > 1, f"{path.name} is a single flat color: a placeholder, not an icon"
        corner = _pixel(rows, 0, 0)
        center = _pixel(rows, width // 2, height // 2)
        assert center != corner, f"{path.name} has no mark distinguishable from its background"


def test_the_apple_touch_icon_is_opaque_and_full_bleed() -> None:
    href = _apple_touch_icon_href()
    assert _icon_references()[href] == 180
    width, height, rows = _decode_rgba(_path_for(href))
    assert (width, height) == (180, 180), f"{href} is {width}x{height}"
    # iOS composites alpha over black and applies its own corner mask, so a
    # transparent or pre-rounded file installs as a black or clipped icon.
    translucent = [
        (x, y) for y in range(height) for x in range(width) if _pixel(rows, x, y)[3] != 255
    ]
    assert not translucent, f"{href} has {len(translucent)} non-opaque pixels"
    corners = {
        _pixel(rows, x, y)
        for x, y in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1))
    }
    assert len(corners) == 1, f"{href} is pre-rounded; iOS masks the corners itself"


def test_icon_references_are_not_version_pinned() -> None:
    # docs/pwa-template.md 3b: icons and the manifest are immutable content and
    # stay unversioned. A `?v=` token here is the documented wrong move, because
    # iOS caches manifest metadata for longer than page content.
    for reference in _icon_references():
        assert "?" not in reference, f"{reference} is version-pinned"


def test_frozen_master_is_the_unserved_approved_png() -> None:
    data = MASTER.read_bytes()
    assert data.startswith(PNG_SIGNATURE)
    assert struct.unpack(">II", data[16:24]) == (1024, 1024)
    assert sha256(data).hexdigest() == MASTER_SHA256
    assert not (ICONS_DIR / MASTER.name).exists()


def test_install_icons_match_the_approved_exports() -> None:
    # The legacy jar generator must not overwrite these approved derivatives.
    assert {_path_for(url).name for url in _icon_references()} == APPROVED_EXPORTS.keys()
    for name, digest in APPROVED_EXPORTS.items():
        assert sha256((ICONS_DIR / name).read_bytes()).hexdigest() == digest, name


def test_maskable_icon_is_full_bleed_and_fits_the_safe_circle() -> None:
    width, height, rows = _decode_rgba(ICONS_DIR / "icon-maskable-512.png")
    center = (width - 1) / 2
    radius = width * 0.4
    foreground = 0
    for y in range(height):
        for x in range(width):
            offset = x * 4
            pixel = rows[y][offset : offset + 4]
            assert pixel[3] == 255, (x, y)
            if pixel != BACKGROUND:
                assert (x - center) ** 2 + (y - center) ** 2 <= radius**2, (x, y)
                foreground += 1
    assert foreground > 0


def test_monochrome_icon_has_white_rgb_and_varied_alpha_on_approved_geometry() -> None:
    _, _, mono = _decode_rgba(ICONS_DIR / "icon-monochrome-512.png")
    _, _, regular = _decode_rgba(ICONS_DIR / "icon-512.png")
    assert all(set(row[shift::4]) == {255} for row in mono for shift in range(3))
    alpha = b"".join(row[3::4] for row in mono)
    assert 0 in alpha and len(set(alpha)) >= 64, "need both clear background and tonal details"

    # Tolerate Lanczos edge pixels, but catch a shifted or substituted silhouette.
    approved = {
        y * 512 + offset // 4
        for y, row in enumerate(regular)
        for offset in range(0, len(row), 4)
        if max(abs(c - bg) for c, bg in zip(row[offset : offset + 4], BACKGROUND, strict=True)) > 12
    }
    masked = {index for index, value in enumerate(alpha) if value > 12}
    assert len(masked & approved) / len(masked | approved) >= 0.94
