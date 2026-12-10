# Pantry Recipes install icons

The approved pan-and-egg artwork lives in
[`docs/assets/logo/recipe-pan-egg/`](../../../docs/assets/logo/recipe-pan-egg/).
`icon-1024.png` is the current master; `icon-1024-v1.png` preserves the original
approved composition byte for byte. Neither master is served by the app. The
legacy pantry-jar generator does not produce these icons.

**Background: light blue `#D6E9F8`** (was `#F4F4F6`, the app surface grey). The
art is a flat-background raster, so the colour is changed by re-keying the master
and re-deriving every export, never by hand-editing a PNG:

```sh
# Pillow + numpy in a throwaway venv; they are not project dependencies.
python scripts/rebuild_install_icons.py --background '#D6E9F8'
```

The script is deterministic and a re-run with the same colour is a no-op. It
leaves `icon-monochrome-512.png` alone, since that file has no background. The
manifest's `background_color` (the launch splash) must equal the icon
background; `test_icons.py` fails if they drift. `theme_color` and the
`theme-color` meta stay `#f4f4f6` because they tint the browser chrome above the
page and must match `--bg`, not the icon.

| File | Size | Use |
|---|---|---|
| `icon-192.png` | 192×192 | Manifest `any` and HTML favicon |
| `icon-512.png` | 512×512 | Manifest `any` |
| `icon-maskable-512.png` | 512×512 | Manifest `maskable` |
| `icon-monochrome-512.png` | 512×512 | Manifest `monochrome` |
| `icon-180-apple.png` | 180×180 | HTML Apple touch icon |

## Composition and exports

- **Regular:** Center the visible subject on an opaque, exact `#D6E9F8`
  square. Its longest side should occupy about **78%** of the canvas, in
  line with Deals and Obsidian Daily. Keep the artwork's aspect ratio; the
  pan and egg are about **1.29:1**. The v0.7.13 Lanczos reframe measures
  **799×619** in the 1024 master and **400×309** in the 512 export (v1 was
  **318×247** at 512). Derive all three regular sizes from the master.
- **Maskable:** Keep the separate full-bleed composition smaller. Every
  non-background pixel must be inside the platform's safe circle (radius
  40% of the canvas). The current art reaches only about 181.35 px from
  center, leaving over 23 px of margin at 512.
- **Monochrome:** Use the regular 512 geometry with white RGB and transparent
  background. Preserve the approved tonal detail in alpha rather than
  thresholding to a solid silhouette.
- **Apple:** Keep the background opaque and full bleed; iOS rounds the corners.

Measure the regular subject without counting the faint resampling fringe:

```sh
magick app/static/icons/icon-512.png -fuzz 8% -trim -format '%wx%h %O\n' info:
```

`tests/scaffold/test_icons.py` checks dimensions, approved hashes, composition,
and install references. The shell and manifest substitute `CACHE_VERSION` into
their versioned URLs. Bump it with any icon change. On iOS, remove and re-add the
Home Screen app to fetch the new icon.
