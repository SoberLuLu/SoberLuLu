#!/usr/bin/env python3
"""
IFT-X Starship Prototype Lab — Part 2.1
Live "Next Starship Launch Countdown" Auto-Updating Obsidian Stage SVG Generator.

Powered by the keyless Launch Library 2 API (The Space Devs):
  Primary:  https://ll.thespacedevs.com/2.2.0/launch/upcoming/?search=Starship&limit=5
  Fallback: https://lldev.thespacedevs.com/2.2.0/launch/upcoming/?search=Starship&limit=5

Features:
  - Cross-platform crisp vector typography via fontTools (2-decimal SVG path outlines):
      1. Windows: HarmonyOS_Sans_SC_{Bold,Medium,Regular}.ttf (exact IFT-X prototype lock)
      2. Linux / GitHub Runners: Inter / Noto Sans / Liberation Sans / DejaVu Sans / Ubuntu TTF
      3. Zero-dependency fallback: clean SVG <text> geometric sans stack if fontTools/TTF unavailable
  - Resilient Launch Library 2 client: proper User-Agent, HTTP 429 handling, dev mirror fallback,
    optional JSON cache persistence, and strict XML validation via xml.etree.ElementTree.
  - GitHub-native animated SVG (1200x220, rx=24 Obsidian Stage card) with CDATA <style>,
    live breathing telemetry beacon, subtle approach horizon sweep, and prefers-reduced-motion.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html import escape as xml_escape
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import TTFont

    HAS_FONTTOOLS = True
except ImportError:
    HAS_FONTTOOLS = False

LL2_PRIMARY_URL = "https://ll.thespacedevs.com/2.2.0/launch/upcoming/?search=Starship&limit=5"
LL2_DEV_URL = "https://lldev.thespacedevs.com/2.2.0/launch/upcoming/?search=Starship&limit=5"
USER_AGENT = "IFT-X-Starship-Telemetry/1.0 (+https://thespacedevs.com/llapi)"

_NUM_RE = re.compile(r"-?\d+\.\d+")

# Font family search candidates (ordered by visual fidelity to Obsidian Stage)
FONT_FAMILIES: List[Tuple[str, Dict[str, List[str]]]] = [
    (
        "HarmonyOS Sans SC",
        {
            "bold": [r"C:\Windows\Fonts\HarmonyOS_Sans_SC_Bold.ttf"],
            "medium": [r"C:\Windows\Fonts\HarmonyOS_Sans_SC_Medium.ttf"],
            "regular": [r"C:\Windows\Fonts\HarmonyOS_Sans_SC_Regular.ttf"],
        },
    ),
    (
        "Inter",
        {
            "bold": [
                "/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
                "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
                "/usr/share/fonts/truetype/inter/InterDisplay-Bold.ttf",
                "/usr/share/fonts/truetype/inter/InterVariable.ttf",
            ],
            "medium": [
                "/usr/share/fonts/truetype/inter/Inter-Medium.ttf",
                "/usr/share/fonts/truetype/inter/Inter-SemiBold.ttf",
                "/usr/share/fonts/opentype/inter/Inter-Medium.otf",
                "/usr/share/fonts/truetype/inter/InterVariable.ttf",
            ],
            "regular": [
                "/usr/share/fonts/truetype/inter/Inter-Regular.ttf",
                "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
                "/usr/share/fonts/truetype/inter/InterVariable.ttf",
            ],
        },
    ),
    (
        "Noto Sans",
        {
            "bold": [
                "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
                "/usr/share/fonts/noto/NotoSans-Bold.ttf",
            ],
            "medium": [
                "/usr/share/fonts/truetype/noto/NotoSans-Medium.ttf",
                "/usr/share/fonts/truetype/noto/NotoSans-SemiBold.ttf",
                "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
                "/usr/share/fonts/noto/NotoSans-Medium.ttf",
            ],
            "regular": [
                "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
                "/usr/share/fonts/noto/NotoSans-Regular.ttf",
            ],
        },
    ),
    (
        "Liberation Sans",
        {
            "bold": [
                "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
            ],
            "medium": [
                "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
            ],
            "regular": [
                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
            ],
        },
    ),
    (
        "DejaVu Sans",
        {
            "bold": ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
            "medium": ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
            "regular": ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
        },
    ),
    (
        "Segoe UI",
        {
            "bold": [r"C:\Windows\Fonts\segoeuib.ttf"],
            "medium": [r"C:\Windows\Fonts\seguisb.ttf"],
            "regular": [r"C:\Windows\Fonts\segoeui.ttf"],
        },
    ),
]


def _round_svg_path(d: str) -> str:
    """Keep 2 decimal places (0.01px precision) for razor-sharp small glyph curves."""
    return _NUM_RE.sub(lambda m: f"{float(m.group(0)):.2f}".rstrip("0").rstrip("."), d)


def _discover_fonts(font_dir: Optional[str] = None) -> Tuple[Optional[str], Optional[Dict[str, str]]]:
    """Locate a complete (bold, medium, regular) TTF/OTF font triplet across Windows/Linux."""
    if not HAS_FONTTOOLS:
        return None, None

    # 1. Explicit font_dir or env IFTX_FONT_DIR
    custom_dir = font_dir or os.environ.get("IFTX_FONT_DIR")
    if custom_dir and os.path.isdir(custom_dir):
        files = [
            os.path.join(custom_dir, f)
            for f in sorted(os.listdir(custom_dir))
            if f.lower().endswith((".ttf", ".otf"))
        ]

        def pick(keywords: Sequence[str]) -> Optional[str]:
            for kw in keywords:
                for path in files:
                    if kw in os.path.basename(path).lower():
                        return path
            return files[0] if files else None

        if files:
            b = pick(("bold", "semibold"))
            m = pick(("medium", "semibold", "regular", "bold"))
            r = pick(("regular", "book", "medium"))
            if b and m and r:
                return f"Custom ({Path(custom_dir).name})", {"bold": b, "medium": m, "regular": r}

    # 2. Known Windows / Ubuntu runner system families
    for fam_name, weights in FONT_FAMILIES:
        resolved: Dict[str, str] = {}
        for weight in ("bold", "medium", "regular"):
            for candidate in weights[weight]:
                if os.path.isfile(candidate):
                    resolved[weight] = candidate
                    break
        if len(resolved) == 3:
            return fam_name, resolved

    # 3. Dynamic recursive Linux /usr/share/fonts discovery (handles Ubuntu 22.04/24.04 path variants)
    linux_font_root = Path("/usr/share/fonts")
    if linux_font_root.is_dir():
        all_fonts = [
            str(p)
            for p in sorted(linux_font_root.rglob("*"))
            if p.is_file() and p.suffix.lower() in (".ttf", ".otf")
        ]
        for fam_label, fam_key in (("Inter", "inter"), ("Noto Sans", "notosans"), ("Liberation Sans", "liberationsans"), ("DejaVu Sans", "dejavusans")):
            matches = [
                f for f in all_fonts
                if fam_key in os.path.basename(f).lower().replace("-", "").replace("_", "").replace(" ", "")
                and "italic" not in os.path.basename(f).lower()
                and "mono" not in os.path.basename(f).lower()
                and "serif" not in os.path.basename(f).lower()
                and "display" not in os.path.basename(f).lower()
            ]
            if not matches:
                continue

            def _pick_linux(keys: Sequence[str]) -> Optional[str]:
                for kw in keys:
                    for fp in matches:
                        if kw in os.path.basename(fp).lower():
                            return fp
                return matches[0]

            b = _pick_linux(("bold", "semibold", "variable"))
            m = _pick_linux(("medium", "semibold", "regular", "variable"))
            r = _pick_linux(("regular", "variable", "medium"))
            if b and m and r:
                return fam_label, {"bold": b, "medium": m, "regular": r}

    return None, None


class TextEngine:
    """
    Hybrid text renderer:
      - Vector mode (default when fontTools + TTF found): exact glyph <path> outlines (2-decimal).
      - Fallback mode (stdlib-only): crisp <text> elements with geometric sans-serif system stack.
    """

    def __init__(self, font_dir: Optional[str] = None, force_text_fallback: bool = False):
        self.family_name: str = "System Geometric Sans (<text> fallback)"
        self.vector_mode: bool = False
        self.fonts: Dict[str, Any] = {}
        self._cmaps: Dict[str, Dict[int, str]] = {}
        self._kerns: Dict[str, Dict[Tuple[str, str], int]] = {}

        if not force_text_fallback:
            fam_name, paths = _discover_fonts(font_dir)
            if fam_name and paths:
                wght_map = {"bold": 700, "medium": 500, "regular": 400}
                try:
                    for weight, fpath in paths.items():
                        tt = TTFont(fpath)
                        if "fvar" in tt:
                            try:
                                from fontTools.varLib.instancer import instantiateVariableFont

                                axes = {a.axisTag for a in tt["fvar"].axes}
                                if "wght" in axes:
                                    tt = instantiateVariableFont(tt, {"wght": wght_map[weight]}, inplace=False)
                            except Exception:
                                pass
                        self.fonts[weight] = tt
                        self._cmaps[weight] = tt.getBestCmap() or {}
                        kt: Dict[Tuple[str, str], int] = {}
                        if "kern" in tt:
                            for st in tt["kern"].kernTables:
                                kt.update(st.kernTable)
                        self._kerns[weight] = kt
                    self.family_name = fam_name
                    self.vector_mode = True
                except Exception:
                    self.fonts.clear()
                    self.vector_mode = False

    def _sanitize_for_font(self, text: str, weight: str) -> str:
        """Replace characters missing from the loaded TTF cmap to prevent .notdef tofu glyphs."""
        if not self.vector_mode:
            return text
        cmap = self._cmaps[weight]
        replacements = {
            "\u2014": "-",  # em dash
            "\u2013": "-",  # en dash
            "\u2018": "'",
            "\u2019": "'",
            "\u201c": '"',
            "\u201d": '"',
            "\u2026": "...",
            "\u00b7": "-",
            "\u2022": "-",
            "\u00a0": " ",
        }
        out_chars: List[str] = []
        for ch in text:
            if ord(ch) in cmap:
                out_chars.append(ch)
            elif ch in replacements:
                rep = replacements[ch]
                out_chars.append(rep if all(ord(c) in cmap for c in rep) else " ")
            else:
                out_chars.append(" ")
        return "".join(out_chars)

    def measure_text(
        self,
        text: str,
        size: float,
        weight: str = "regular",
        tracking_em: float = 0.0,
    ) -> float:
        """Measure rendered pixel width accurately."""
        if not text:
            return 0.0
        if not self.vector_mode:
            # Conservative geometric sans width estimate for fallback mode
            avg_factor = 0.60 if weight == "bold" else (0.56 if weight == "medium" else 0.53)
            return len(text) * size * (avg_factor + tracking_em)

        safe = self._sanitize_for_font(text, weight)
        font = self.fonts[weight]
        upm = font["head"].unitsPerEm
        scale = size / upm
        cmap = self._cmaps[weight]
        hmtx = font["hmtx"].metrics
        kern_table = self._kerns[weight]

        glyph_names = [cmap.get(ord(ch), ".notdef") for ch in safe]
        total_w = 0.0
        for idx, gname in enumerate(glyph_names):
            adv = hmtx[gname][0] * scale
            if idx < len(glyph_names) - 1:
                adv += kern_table.get((gname, glyph_names[idx + 1]), 0) * scale + tracking_em * size
            total_w += adv
        return total_w

    def render(
        self,
        text: str,
        x: float,
        y: float,
        size: float,
        weight: str = "bold",
        tracking_em: float = 0.0,
        align: str = "left",
        fill: str = "#FAFAFA",
        extra_attrs: str = "",
    ) -> str:
        """Render text as crisp vector <path> (preferred) or clean <text> fallback."""
        if not text:
            return ""

        if not self.vector_mode:
            fw = {"bold": "700", "medium": "500", "regular": "400"}.get(weight, "500")
            anchor = {"left": "start", "center": "middle", "right": "end"}.get(align, "start")
            ls_attr = f' letter-spacing="{tracking_em:.3f}em"' if abs(tracking_em) > 1e-4 else ""
            extra = f" {extra_attrs.strip()}" if extra_attrs else ""
            return (
                f'<text x="{x:.2f}" y="{y:.2f}" fill="{fill}" font-size="{size:.2f}" '
                f'font-weight="{fw}" text-anchor="{anchor}" '
                f'font-family="\'Inter\', -apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, Helvetica, Arial, sans-serif"'
                f'{ls_attr}{extra}>{xml_escape(text)}</text>'
            )

        safe = self._sanitize_for_font(text, weight)
        font = self.fonts[weight]
        upm = font["head"].unitsPerEm
        scale = size / upm
        cmap = self._cmaps[weight]
        glyph_set = font.getGlyphSet()
        hmtx = font["hmtx"].metrics
        kern_table = self._kerns[weight]

        glyph_names = [cmap.get(ord(ch), ".notdef") for ch in safe]
        advances: List[float] = []
        total_w = 0.0
        for idx, gname in enumerate(glyph_names):
            adv = hmtx[gname][0] * scale
            if idx < len(glyph_names) - 1:
                adv += kern_table.get((gname, glyph_names[idx + 1]), 0) * scale + tracking_em * size
            advances.append(adv)
            total_w += adv

        start_x = x
        if align == "center":
            start_x = x - total_w / 2.0
        elif align == "right":
            start_x = x - total_w

        pen = SVGPathPen(glyph_set)
        cursor_x = start_x
        for idx, gname in enumerate(glyph_names):
            tpen = TransformPen(pen, (scale, 0, 0, -scale, cursor_x, y))
            glyph_set[gname].draw(tpen)
            cursor_x += advances[idx]

        d = _round_svg_path(pen.getCommands())
        attrs = f' fill="{fill}"' if fill else ""
        if extra_attrs:
            attrs += " " + extra_attrs.strip()
        return f'<path d="{d}"{attrs} />'


@dataclass
class LaunchTelemetry:
    launch_id: str
    raw_name: str
    mission_title: str
    mission_brief: str
    vehicle_badge: str
    pad_display: str
    net_dt: dt.datetime
    net_precision_abbrev: str
    window_display: str
    status_abbrev: str
    status_name: str
    orbit_display: str
    source_label: str


def _parse_iso_utc(iso_str: str) -> dt.datetime:
    """Parse ISO-8601 UTC string like '2027-01-31T00:00:00Z' into timezone-aware UTC datetime."""
    clean = iso_str.strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(clean)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _format_mission_title(raw_name: str, mission_name: str) -> str:
    """
    Format Launch Library 2 mission name into a crisp Apple/SpaceX headline.
    Example: 'Starlink Group 30-1 (Starship Flight 17)' -> 'Starship Flight 17 · Starlink Group 30-1'
    """
    base = (mission_name or raw_name or "Starship Orbital Flight").strip()
    if "|" in base:
        base = base.split("|", 1)[1].strip()

    m = re.search(r"\((Starship\s+Flight\s+\d+[^)]*)\)", base, flags=re.IGNORECASE)
    if m:
        flight_part = re.sub(r"\s+", " ", m.group(1)).strip()
        payload_part = re.sub(r"\s+", " ", (base[: m.start()] + base[m.end() :])).strip(" -·|")
        if payload_part:
            return f"{flight_part} · {payload_part}"
        return flight_part
    return base


def _format_pad_display(pad: Dict[str, Any]) -> str:
    """Format Launch Library 2 pad & location concisely without losing accuracy."""
    pad_name = (pad.get("name") or "").strip()
    loc_name = ((pad.get("location") or {}).get("name") or "").strip()

    # Crisp aerospace abbreviations for known Starship pads
    pad_clean = pad_name
    pad_clean = re.sub(r"^Launch Complex\s+", "LC-", pad_clean, flags=re.IGNORECASE)
    pad_clean = re.sub(r"^Orbital Launch Mount\s+", "OLM-", pad_clean, flags=re.IGNORECASE)
    pad_clean = re.sub(r"^Orbital Launch Pad\s+", "OLP-", pad_clean, flags=re.IGNORECASE)

    loc_short = loc_name
    if "Kennedy Space Center" in loc_name:
        loc_short = "KSC, FL"
    elif "Cape Canaveral" in loc_name:
        loc_short = "CCSFS, FL"
    elif "Starbase" in loc_name or "Boca Chica" in loc_name:
        loc_short = "Starbase, TX"
    elif loc_name.endswith(", USA"):
        loc_short = loc_name[:-5].strip()

    if pad_clean and loc_short:
        if loc_short.lower() in pad_clean.lower():
            return pad_clean
        return f"{pad_clean} · {loc_short}"
    return pad_clean or loc_short or "Starbase · OLP, TX"


def _format_window_display(
    net_dt: dt.datetime,
    window_start: Optional[dt.datetime],
    window_end: Optional[dt.datetime],
    precision_abbrev: str,
) -> str:
    """Format NET / launch window cleanly in UTC."""
    date_str = net_dt.strftime("%Y-%m-%d")
    time_str = net_dt.strftime("%H:%M")

    if precision_abbrev in ("M", "Q", "Y"):
        return f"NET {date_str} · {time_str} UTC"
    if window_start and window_end and window_end > window_start:
        if window_start.date() == window_end.date():
            return f"{date_str} · {window_start.strftime('%H:%M')}-{window_end.strftime('%H:%M')}Z"
    return f"{date_str} · {time_str} UTC"


def _select_next_starship(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Select the next upcoming Starship launch from a Launch Library 2 response."""
    results = payload.get("results") or []
    if not results:
        raise ValueError("Launch Library 2 returned 0 upcoming launches.")

    # Prefer launches explicitly matching Starship rocket configuration or launch name
    for item in results:
        name = (item.get("name") or "").lower()
        rocket_cfg = ((item.get("rocket") or {}).get("configuration") or {})
        rocket_name = (rocket_cfg.get("full_name") or rocket_cfg.get("name") or "").lower()
        if "starship" in rocket_name or "starship" in name:
            return item
    return results[0]


def fetch_ll2_launch(
    cache_path: Optional[Path] = None,
    use_cache_only: bool = False,
    timeout: int = 15,
) -> Tuple[Dict[str, Any], str]:
    """
    Fetch upcoming Starship launches from Launch Library 2 API with clean HTTP 429 & mirror fallback.
    Returns (raw_json_payload, source_label).
    """
    if use_cache_only:
        if not cache_path or not cache_path.is_file():
            raise FileNotFoundError(f"Cache file not found: {cache_path}")
        return json.loads(cache_path.read_text(encoding="utf-8")), "LL2 CACHE"

    endpoints = [
        (LL2_PRIMARY_URL, "LL2 LIVE API"),
        (LL2_DEV_URL, "LL2 DEV MIRROR"),
    ]
    errors: List[str] = []

    for url, label in endpoints:
        for attempt in range(2):
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        if cache_path:
                            cache_path.parent.mkdir(parents=True, exist_ok=True)
                            cache_path.write_text(
                                json.dumps(data, indent=2, ensure_ascii=False),
                                encoding="utf-8",
                            )
                        return data, label
            except urllib.error.HTTPError as exc:
                errors.append(f"{label} HTTP {exc.code}: {exc.reason}")
                if exc.code == 429:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    if attempt == 0 and retry_after and retry_after.isdigit() and int(retry_after) <= 10:
                        time.sleep(int(retry_after))
                        continue
                    # Immediately move to secondary mirror on 429 rather than stalling CI
                    break
                if 500 <= exc.code < 600 and attempt == 0:
                    time.sleep(2)
                    continue
                break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                errors.append(f"{label} error: {exc}")
                if attempt == 0:
                    time.sleep(1.5)
                    continue
                break

    if cache_path and cache_path.is_file():
        print(
            f"[WARN] Live LL2 API unavailable ({'; '.join(errors)}). Falling back to cache: {cache_path}",
            file=sys.stderr,
        )
        return json.loads(cache_path.read_text(encoding="utf-8")), "LL2 CACHED"

    raise RuntimeError(f"Unable to fetch Launch Library 2 data: {'; '.join(errors)}")


def parse_launch_telemetry(payload: Dict[str, Any], source_label: str) -> LaunchTelemetry:
    """Normalize raw Launch Library 2 JSON into clean telemetry fields."""
    item = _select_next_starship(payload)

    raw_name = (item.get("name") or "Starship Upcoming Flight").strip()
    mission = item.get("mission") or {}
    mission_name = (mission.get("name") or "").strip()
    mission_desc = re.sub(r"\s+", " ", (mission.get("description") or "")).strip()
    if not mission_desc:
        mission_desc = "Upcoming two-stage Starship orbital flight test mission tracked via Launch Library 2."

    rocket_cfg = (item.get("rocket") or {}).get("configuration") or {}
    vehicle_raw = (rocket_cfg.get("full_name") or rocket_cfg.get("name") or "Starship").strip()
    vehicle_badge = vehicle_raw.upper()

    net_str = item.get("net") or dt.datetime.now(dt.timezone.utc).isoformat()
    net_dt = _parse_iso_utc(net_str)
    ws_dt = _parse_iso_utc(item["window_start"]) if item.get("window_start") else None
    we_dt = _parse_iso_utc(item["window_end"]) if item.get("window_end") else None
    precision_abbrev = ((item.get("net_precision") or {}).get("abbrev") or "").upper()

    status = item.get("status") or {}
    status_abbrev = (status.get("abbrev") or "TBD").strip().upper()
    status_name = (status.get("name") or "To Be Determined").strip()

    orbit = mission.get("orbit") or {}
    orbit_abbrev = (orbit.get("abbrev") or "").strip()
    orbit_name = (orbit.get("name") or "").strip()
    mission_type = (mission.get("type") or "").strip()

    type_short = {
        "Communications": "Comms",
        "Human Exploration": "HLS",
        "Test Flight": "Test",
        "Space Station": "Station",
    }.get(mission_type, mission_type)

    if orbit_abbrev and type_short and len(f"{orbit_abbrev} · {type_short}") <= 16:
        orbit_display = f"{orbit_abbrev} · {type_short}"
    else:
        orbit_display = orbit_abbrev or orbit_name or type_short or "LEO"

    return LaunchTelemetry(
        launch_id=str(item.get("id") or ""),
        raw_name=raw_name,
        mission_title=_format_mission_title(raw_name, mission_name),
        mission_brief=mission_desc,
        vehicle_badge=vehicle_badge,
        pad_display=_format_pad_display(item.get("pad") or {}),
        net_dt=net_dt,
        net_precision_abbrev=precision_abbrev,
        window_display=_format_window_display(net_dt, ws_dt, we_dt, precision_abbrev),
        status_abbrev=status_abbrev,
        status_name=status_name,
        orbit_display=orbit_display,
        source_label=source_label,
    )


def _fit_single_line(
    te: TextEngine,
    text: str,
    max_width: float,
    max_size: float,
    min_size: float,
    weight: str,
    tracking_em: float = 0.0,
) -> Tuple[str, float]:
    """Shrink font size smoothly within [min_size, max_size] to fit max_width, truncating cleanly if still wide."""
    size = max_size
    while size >= min_size:
        if te.measure_text(text, size, weight, tracking_em) <= max_width:
            return text, size
        size = round(size - 0.5, 2)

    size = min_size
    trimmed = text
    while len(trimmed) > 8 and te.measure_text(trimmed + "…", size, weight, tracking_em) > max_width:
        trimmed = trimmed[:-1].rstrip(" ·-,")
    return trimmed + "…", size


def _wrap_brief(
    te: TextEngine,
    text: str,
    max_width: float,
    size: float,
    weight: str = "regular",
    max_lines: int = 2,
) -> List[str]:
    """
    Wrap mission brief cleanly across up to `max_lines` lines using real glyph metrics.
    Prefers ending cleanly at complete sentence boundaries when multi-sentence text overflows.
    """
    def wrap_words(s: str) -> List[str]:
        words = s.split()
        lines: List[str] = []
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip()
            if te.measure_text(cand, size, weight) <= max_width:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines

    full_lines = wrap_words(text)
    if len(full_lines) <= max_lines:
        return full_lines

    # Try keeping complete sentences that fit cleanly within max_lines (editorial cleanliness)
    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) > 1:
        kept: List[str] = []
        for sent in sentences:
            candidate = " ".join(kept + [sent])
            if len(wrap_words(candidate)) <= max_lines:
                kept.append(sent)
            else:
                break
        if kept and len(" ".join(kept)) >= 65:
            return wrap_words(" ".join(kept))

    # Fallback: clean word-boundary ellipsis on final line
    lines = full_lines[:max_lines]
    last = lines[-1]
    while len(last) > 10 and te.measure_text(last + "…", size, weight) > max_width:
        parts = last.rsplit(" ", 1)
        last = parts[0] if len(parts) > 1 else last[:-1]
    lines[-1] = last.rstrip(" ,;:-") + "…"
    return lines


def _status_theme(status_abbrev: str) -> Dict[str, str]:
    """Map Launch Library 2 status abbreviation to restrained Obsidian Stage accent tokens."""
    ab = status_abbrev.upper()
    if ab in ("GO", "IN FLIGHT", "SUCCESS"):
        return {
            "pill_text": f"STATUS · {ab}",
            "accent": "#34D399",
            "text": "#A7F3D0",
            "bg": "#34D399",
            "bg_op": "0.12",
            "stroke_op": "0.40",
        }
    if ab in ("TBC",):
        return {
            "pill_text": "STATUS · TBC",
            "accent": "#7DD3FC",
            "text": "#BAE6FD",
            "bg": "#7DD3FC",
            "bg_op": "0.12",
            "stroke_op": "0.40",
        }
    if ab in ("HOLD", "SCRUB", "FAILURE"):
        return {
            "pill_text": f"STATUS · {ab}",
            "accent": "#FBBF24",
            "text": "#FDE68A",
            "bg": "#FBBF24",
            "bg_op": "0.12",
            "stroke_op": "0.40",
        }
    # Default: TBD (Obsidian Stage signature violet)
    return {
        "pill_text": f"STATUS · {ab or 'TBD'}",
        "accent": "#C084FC",
        "text": "#E9D5FF",
        "bg": "#C084FC",
        "bg_op": "0.13",
        "stroke_op": "0.40",
    }


def _compute_countdown(now_utc: dt.datetime, net_utc: dt.datetime) -> Tuple[str, str, str, str, str, float, str]:
    """
    Compute structured countdown tokens for the aerospace hero readout:
      returns (prefix, val1, unit1, val2, unit2, progress_ratio, plain_summary)
    """
    delta_s = int((net_utc - now_utc).total_seconds())
    # Progress inside a 90-day approach horizon (clamped cleanly to [0.14, 0.96])
    horizon_s = 90 * 86400
    if delta_s <= 0:
        progress = 0.96
    else:
        progress = max(0.14, min(0.96, 1.0 - (delta_s / horizon_s)))

    if delta_s >= 86400:
        days = delta_s // 86400
        hours = (delta_s % 86400) // 3600
        v1 = f"{days:02d}"
        v2 = f"{hours:02d}"
        return ("T-", v1, "d", v2, "h", progress, f"T- {v1}d {v2}h")
    if delta_s > 0:
        hours = delta_s // 3600
        mins = (delta_s % 3600) // 60
        v1 = f"{hours:02d}"
        v2 = f"{mins:02d}"
        return ("T-", v1, "h", v2, "m", progress, f"T- {v1}h {v2}m")
    if delta_s >= -7200:
        return ("T-", "00", "h", "00", "m", 0.98, "T- 00h 00m (WINDOW)")
    # Passed NET awaiting LL2 schedule update
    elapsed_h = abs(delta_s) // 3600
    elapsed_d = elapsed_h // 24
    if elapsed_d >= 1:
        v1 = f"{elapsed_d:02d}"
        v2 = f"{elapsed_h % 24:02d}"
        return ("T+", v1, "d", v2, "h", 0.96, f"T+ {v1}d {v2}h")
    v1 = f"{elapsed_h:02d}"
    v2 = f"{(abs(delta_s) % 3600) // 60:02d}"
    return ("T+", v1, "h", v2, "m", 0.96, f"T+ {v1}h {v2}m")


def _render_composite_countdown(
    te: TextEngine,
    center_x: float,
    baseline_y: float,
    max_width: float,
    prefix: str,
    v1: str,
    u1: str,
    v2: str,
    u2: str,
) -> str:
    """
    Render monumental composite aerospace countdown: e.g.  T-  35d  15h
    Mathematically centered around center_x using actual glyph metrics.
    """
    scale = 1.0
    while scale >= 0.72:
        sz_pre = 34.0 * scale
        sz_num = 54.0 * scale
        sz_unit = 26.0 * scale
        g_pre = 12.0 * scale
        g_unit = 3.5 * scale
        g_mid = 16.0 * scale

        w_pre = te.measure_text(prefix, sz_pre, "bold", -0.02)
        w_v1 = te.measure_text(v1, sz_num, "bold", -0.02)
        w_u1 = te.measure_text(u1, sz_unit, "medium", 0.0)
        w_v2 = te.measure_text(v2, sz_num, "bold", -0.02)
        w_u2 = te.measure_text(u2, sz_unit, "medium", 0.0)

        total_w = w_pre + g_pre + w_v1 + g_unit + w_u1 + g_mid + w_v2 + g_unit + w_u2
        if total_w <= max_width:
            break
        scale = round(scale - 0.04, 2)

    cur_x = center_x - total_w / 2.0
    parts: List[str] = []

    # Prefix 'T-' optically aligned so minus bar bisects the vertical center of 54px digits
    parts.append(te.render(prefix, cur_x, baseline_y - 3.5 * scale, sz_pre, "bold", -0.02, "left", "#7DD3FC"))
    cur_x += w_pre + g_pre

    parts.append(te.render(v1, cur_x, baseline_y, sz_num, "bold", -0.02, "left", "url(#countTitanium)"))
    cur_x += w_v1 + g_unit

    parts.append(te.render(u1, cur_x, baseline_y - 1.0, sz_unit, "medium", 0.0, "left", "#9A9AA6"))
    cur_x += w_u1 + g_mid

    parts.append(te.render(v2, cur_x, baseline_y, sz_num, "bold", -0.02, "left", "url(#countTitanium)"))
    cur_x += w_v2 + g_unit

    parts.append(te.render(u2, cur_x, baseline_y - 1.0, sz_unit, "medium", 0.0, "left", "#9A9AA6"))
    return "\n        ".join(parts)


def build_next_launch_svg(
    tel: LaunchTelemetry,
    now_utc: dt.datetime,
    te: TextEngine,
    cadence_label: str = "6H",
) -> Tuple[str, str]:
    """Build the 1200x220 Obsidian Stage Next Starship Launch Live Countdown SVG."""
    prefix, v1, u1, v2, u2, progress_ratio, countdown_plain = _compute_countdown(now_utc, tel.net_dt)
    theme = _status_theme(tel.status_abbrev)

    # ---- Left Zone Typography (x = 28..746, max width = 718px) ----
    eyebrow_svg = te.render(
        "IFT-X  ·  NEXT STARSHIP LAUNCH",
        48,
        37.5,
        12.5,
        "medium",
        0.18,
        "left",
        "#B4B4BE",
    )

    # Vehicle Badge Pill (right-aligned to x = 746)
    veh_txt, veh_sz = _fit_single_line(te, tel.vehicle_badge, 150.0, 12.0, 12.0, "medium", 0.14)
    veh_w = te.measure_text(veh_txt, veh_sz, "medium", 0.14)
    veh_pill_w = round(veh_w + 26.0, 1)
    veh_pill_x = round(746.0 - veh_pill_w, 1)
    veh_svg = te.render(
        veh_txt,
        veh_pill_x + veh_pill_w / 2.0,
        37.5,
        veh_sz,
        "medium",
        0.14,
        "center",
        "#D4D4DC",
    )

    # Hero Mission Title (auto-fit between 34px and 25px)
    title_txt, title_sz = _fit_single_line(te, tel.mission_title, 718.0, 34.0, 25.0, "bold", -0.025)
    title_svg = te.render(title_txt, 28, 82, title_sz, "bold", -0.025, "left", "url(#titaniumHero)")

    # Mission Brief (up to 2 crisp lines, unified high-contrast color across wrapped lines)
    brief_lines = _wrap_brief(te, tel.mission_brief, 718.0, 13.8, "regular", max_lines=2)
    brief_svgs: List[str] = []
    if len(brief_lines) == 1:
        brief_svgs.append(te.render(brief_lines[0], 28, 117, 14.0, "regular", 0.0, "left", "#B0B0BC"))
    else:
        brief_svgs.append(te.render(brief_lines[0], 28, 109, 13.8, "regular", 0.0, "left", "#B0B0BC"))
        brief_svgs.append(te.render(brief_lines[1], 28, 130, 13.8, "regular", 0.0, "left", "#B0B0BC"))

    # Bottom Telemetry Metadata Strip (3 balanced columns, all labels >= 12px)
    lbl_pad = te.render("LAUNCH PAD", 28, 168, 12.0, "medium", 0.14, "left", "#8E8E9A")
    pad_txt, pad_sz = _fit_single_line(te, tel.pad_display, 294.0, 14.5, 12.5, "medium", 0.0)
    val_pad = te.render(pad_txt, 28, 193, pad_sz, "medium", 0.0, "left", "#FAFAFA")

    lbl_win = te.render("NET WINDOW (UTC)", 356, 168, 12.0, "medium", 0.14, "left", "#8E8E9A")
    win_txt, win_sz = _fit_single_line(te, tel.window_display, 232.0, 14.5, 12.5, "medium", 0.0)
    val_win = te.render(win_txt, 356, 193, win_sz, "medium", 0.0, "left", "#BAE6FD")

    lbl_orb = te.render("TARGET ORBIT", 624, 168, 12.0, "medium", 0.14, "left", "#8E8E9A")
    orb_txt, orb_sz = _fit_single_line(te, tel.orbit_display, 122.0, 14.5, 12.5, "medium", 0.0)
    val_orb = te.render(orb_txt, 624, 193, orb_sz, "medium", 0.0, "left", "#E4D8FF")

    # ---- Right Zone: Concentric Inset Countdown Telemetry Deck (x=768, y=12, w=420, h=196, rx=12) ----
    deck_x, deck_y, deck_w, deck_h = 768, 12, 420, 196
    inner_left, inner_right = 790, 1166
    inner_center = (inner_left + inner_right) / 2.0  # 978.0

    cd_eyebrow = te.render("T-MINUS TELEMETRY", inner_left, 46, 12.0, "medium", 0.15, "left", "#9A9AA6")

    # Dynamic Status Pill (right-aligned to inner_right = 1166)
    st_txt = theme["pill_text"]
    st_w = te.measure_text(st_txt, 12.0, "bold", 0.13)
    st_pill_w = round(st_w + 34.0, 1)  # left pad + live dot + gap + text + right pad
    st_pill_x = round(inner_right - st_pill_w, 1)
    st_dot_x = round(st_pill_x + 13.0, 1)
    st_txt_x = round(st_pill_x + 23.0, 1)
    st_svg = te.render(st_txt, st_txt_x, 46, 12.0, "bold", 0.13, "left", theme["text"])

    # Monumental Composite Countdown Readout
    countdown_svg = _render_composite_countdown(
        te=te,
        center_x=inner_center,
        baseline_y=121.0,
        max_width=364.0,
        prefix=prefix,
        v1=v1,
        u1=u1,
        v2=v2,
        u2=u2,
    )

    # Launch Approach Horizon Bar (x = 790..1166, w = 376)
    bar_x, bar_y, bar_w = inner_left, 150.0, float(inner_right - inner_left)
    fill_w = round(bar_w * progress_ratio, 1)
    tip_x = round(bar_x + fill_w, 1)

    # Subtle quarter tick marks along horizon rail
    tick_lines = []
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        tx = round(bar_x + bar_w * frac, 1)
        tick_lines.append(
            f'<line x1="{tx}" y1="{bar_y + 6:.1f}" x2="{tx}" y2="{bar_y + 10:.1f}" '
            f'stroke="#FFFFFF" stroke-opacity="0.16" stroke-width="1" />'
        )

    # Footer inside Countdown Deck (source + UTC snapshot timestamp)
    sync_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    cadence_suffix = f" · {cadence_label.strip().upper()}" if cadence_label and cadence_label.strip() else ""
    src_svg = te.render(f"{tel.source_label}{cadence_suffix}", inner_left, 187, 12.0, "medium", 0.10, "left", "#8E8E9A")
    sync_svg = te.render(sync_str, inner_right, 187, 12.0, "medium", 0.06, "right", "#9A9AA6")

    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 220" width="1200" height="220" shape-rendering="geometricPrecision" fill="none" role="img" aria-label="IFT-X Next Starship Launch Live Countdown: {xml_escape(tel.mission_title)} ({xml_escape(countdown_plain)})">
  <title>IFT-X · Next Starship Launch Live Countdown — {xml_escape(tel.mission_title)}</title>
  <desc>Auto-updated from Launch Library 2 API. Status: {xml_escape(tel.status_abbrev)}. NET: {xml_escape(tel.window_display)}. Countdown: {xml_escape(countdown_plain)}.</desc>
  <defs>
    <!-- Obsidian Stage Card & Concentric Inset Surfaces -->
    <linearGradient id="cardBg" x1="0" y1="0" x2="0" y2="220" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#0F1118" />
      <stop offset="100%" stop-color="#06070C" />
    </linearGradient>
    <linearGradient id="rimCard" x1="0" y1="0" x2="0" y2="220" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.20" />
      <stop offset="32%" stop-color="#FFFFFF" stop-opacity="0.08" />
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0.05" />
    </linearGradient>
    <linearGradient id="topSpecLine" x1="48" y1="0" x2="540" y2="0" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0" />
      <stop offset="35%" stop-color="#7DD3FC" stop-opacity="0.40" />
      <stop offset="65%" stop-color="#C084FC" stop-opacity="0.30" />
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0" />
    </linearGradient>

    <!-- Single Disciplined Ambient Light Source (Obsidian Stage Budget) -->
    <radialGradient id="deckGlow" cx="72%" cy="22%" r="68%">
      <stop offset="0%" stop-color="{theme['accent']}" stop-opacity="0.13" />
      <stop offset="52%" stop-color="#7DD3FC" stop-opacity="0.05" />
      <stop offset="100%" stop-color="#05070C" stop-opacity="0" />
    </radialGradient>

    <!-- Titanium Metallic Typography Gradients -->
    <linearGradient id="titaniumHero" x1="0" y1="54" x2="0" y2="86" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF" />
      <stop offset="60%" stop-color="#E4E4E7" />
      <stop offset="100%" stop-color="#A1A1AA" />
    </linearGradient>
    <linearGradient id="countTitanium" x1="0" y1="74" x2="0" y2="124" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF" />
      <stop offset="58%" stop-color="#E4E4E7" />
      <stop offset="100%" stop-color="#A1A1AA" />
    </linearGradient>

    <!-- Horizon Progress Rail & Telemetry Sweep -->
    <linearGradient id="progressGrad" x1="{bar_x}" y1="0" x2="{bar_x + bar_w}" y2="0" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#7DD3FC" stop-opacity="0.65" />
      <stop offset="65%" stop-color="#7DD3FC" stop-opacity="0.98" />
      <stop offset="100%" stop-color="#C084FC" stop-opacity="0.98" />
    </linearGradient>
    <linearGradient id="pulseGrad" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0" />
      <stop offset="50%" stop-color="#FFFFFF" stop-opacity="0.95" />
      <stop offset="100%" stop-color="#7DD3FC" stop-opacity="0" />
    </linearGradient>

    <pattern id="deckGrid" width="20" height="20" patternUnits="userSpaceOnUse">
      <circle cx="1" cy="1" r="0.65" fill="#FFFFFF" fill-opacity="0.08" />
    </pattern>

    <filter id="softGlow" x="-80%" y="-80%" width="260%" height="260%">
      <feGaussianBlur stdDeviation="2.4" result="b" />
      <feMerge>
        <feMergeNode in="b" />
        <feMergeNode in="SourceGraphic" />
      </feMerge>
    </filter>

    <clipPath id="cardClip"><rect x="0.5" y="0.5" width="1199" height="219" rx="24" /></clipPath>
    <clipPath id="deckClip"><rect x="{deck_x}" y="{deck_y}" width="{deck_w}" height="{deck_h}" rx="12" /></clipPath>
    <clipPath id="barClip"><rect x="{bar_x}" y="{bar_y}" width="{fill_w}" height="3" rx="1.5" /></clipPath>
  </defs>

  <style><![CDATA[
    @keyframes dotBreath {{
      0%, 100% {{ opacity: 1; }}
      50% {{ opacity: 0.34; }}
    }}
    @keyframes haloPulse {{
      0%, 100% {{ transform: scale(0.92); opacity: 0.24; }}
      50% {{ transform: scale(1.42); opacity: 0.04; }}
    }}
    @keyframes railSweep {{
      0% {{ transform: translateX(-72px); opacity: 0; }}
      14% {{ opacity: 0.92; }}
      82% {{ opacity: 0.85; }}
      100% {{ transform: translateX({fill_w + 18:.1f}px); opacity: 0; }}
    }}

    .dot-live {{ animation: dotBreath 3.0s ease-in-out infinite; }}
    .beacon-ring {{
      transform-box: fill-box;
      transform-origin: center;
      animation: haloPulse 3.0s ease-in-out infinite;
    }}
    .rail-pulse {{ animation: railSweep 4.8s cubic-bezier(0.32, 0.72, 0, 1) infinite; }}

    @media (prefers-reduced-motion: reduce) {{
      .dot-live, .beacon-ring, .rail-pulse {{
        animation: none !important;
      }}
      .dot-live {{ opacity: 1; }}
      .beacon-ring {{ opacity: 0.18; transform: scale(1); }}
      .rail-pulse {{ opacity: 0; }}
    }}
  ]]></style>

  <!-- ==================== OUTER OBSIDIAN STAGE CARD (1200 x 220, rx=24) ==================== -->
  <g clip-path="url(#cardClip)">
    <rect width="1200" height="220" fill="url(#cardBg)" />
    <!-- Top Specular Titanium Edge Shimmer -->
    <line x1="48" y1="1.1" x2="540" y2="1.1" stroke="url(#topSpecLine)" stroke-width="1.2" />

    <!-- ==================== LEFT ZONE: MISSION IDENTITY & TELEMETRY ==================== -->
    <!-- Live Breathing Telemetry Beacon -->
    <circle cx="34" cy="33" r="6.2" fill="#7DD3FC" class="beacon-ring" />
    <circle cx="34" cy="33" r="3.2" fill="#7DD3FC" class="dot-live" filter="url(#softGlow)" />
    {eyebrow_svg}

    <!-- Vehicle Configuration Pill -->
    <rect x="{veh_pill_x}" y="21" width="{veh_pill_w}" height="24" rx="12" fill="#FFFFFF" fill-opacity="0.04" stroke="#FFFFFF" stroke-opacity="0.16" stroke-width="1" />
    {veh_svg}

    <!-- Primary Mission Headline -->
    {title_svg}

    <!-- Mission Brief (1-2 crisp lines from Launch Library 2) -->
    {"".join(brief_svgs)}

    <!-- Hairline Separator -->
    <line x1="28" y1="147" x2="746" y2="147" stroke="#FFFFFF" stroke-opacity="0.08" stroke-width="1" />

    <!-- Structured Launch Telemetry Columns -->
    {lbl_pad}
    {val_pad}
    <line x1="336" y1="158" x2="336" y2="196" stroke="#FFFFFF" stroke-opacity="0.08" stroke-width="1" />
    {lbl_win}
    {val_win}
    <line x1="604" y1="158" x2="604" y2="196" stroke="#FFFFFF" stroke-opacity="0.08" stroke-width="1" />
    {lbl_orb}
    {val_orb}

    <!-- ==================== RIGHT ZONE: CONCENTRIC INSET COUNTDOWN DECK (inset=12, rx=12) ==================== -->
    <g clip-path="url(#deckClip)">
      <rect x="{deck_x}" y="{deck_y}" width="{deck_w}" height="{deck_h}" fill="#05070C" />
      <rect x="{deck_x}" y="{deck_y}" width="{deck_w}" height="{deck_h}" fill="url(#deckGrid)" />
      <rect x="{deck_x}" y="{deck_y}" width="{deck_w}" height="{deck_h}" fill="url(#deckGlow)" />

      <!-- Deck Header & Live Status Pill -->
      {cd_eyebrow}
      <rect x="{st_pill_x}" y="29" width="{st_pill_w}" height="26" rx="13" fill="{theme['bg']}" fill-opacity="{theme['bg_op']}" stroke="{theme['accent']}" stroke-opacity="{theme['stroke_op']}" stroke-width="1" />
      <circle cx="{st_dot_x}" cy="42" r="3.2" fill="{theme['accent']}" class="dot-live" filter="url(#softGlow)" />
      {st_svg}

      <!-- Monumental Live Countdown Readout -->
      <g>
        {countdown_svg}
      </g>

      <!-- Launch Proximity Horizon Track -->
      <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="3" rx="1.5" fill="#FFFFFF" fill-opacity="0.10" />
      <rect x="{bar_x}" y="{bar_y}" width="{fill_w}" height="3" rx="1.5" fill="url(#progressGrad)" />
      <g clip-path="url(#barClip)">
        <rect x="{bar_x}" y="{bar_y}" width="68" height="3" fill="url(#pulseGrad)" class="rail-pulse" />
      </g>
      <circle cx="{tip_x}" cy="{bar_y + 1.5:.1f}" r="3.6" fill="#FFFFFF" filter="url(#softGlow)" />
      {"".join(tick_lines)}

      <!-- Live Source & UTC Sync Timestamp -->
      {src_svg}
      {sync_svg}
    </g>
    <!-- Concentric Inset Deck Border (rx = 24 - 12 = 12) -->
    <rect x="{deck_x + 0.5:.1f}" y="{deck_y + 0.5:.1f}" width="{deck_w - 1}" height="{deck_h - 1}" rx="12" stroke="#FFFFFF" stroke-opacity="0.10" stroke-width="1" fill="none" />
  </g>

  <!-- Outer Obsidian Titanium Rim -->
  <rect x="0.5" y="0.5" width="1199" height="219" rx="24" stroke="url(#rimCard)" stroke-width="1.1" fill="none" />
</svg>
'''
    return svg, countdown_plain


def validate_svg_xml(svg_path: Path) -> None:
    """Strictly validate SVG XML structure via xml.etree.ElementTree.parse."""
    tree = ET.parse(str(svg_path))
    root = tree.getroot()
    if not root.tag.endswith("svg"):
        raise ValueError(f"Unexpected SVG root tag: {root.tag}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate IFT-X Next Starship Launch Live Countdown SVG from Launch Library 2 API."
    )
    parser.add_argument(
        "--output",
        "-o",
        default=str(Path(__file__).resolve().parent.parent / "06-next-launch-countdown.svg"),
        help="Output SVG file path.",
    )
    parser.add_argument(
        "--cache",
        default=None,
        help="Optional JSON cache path to store/read Launch Library 2 API responses.",
    )
    parser.add_argument(
        "--use-cache-only",
        action="store_true",
        help="Skip live HTTP fetch and render directly from --cache JSON file.",
    )
    parser.add_argument(
        "--font-dir",
        default=None,
        help="Optional directory containing Bold/Medium/Regular TTF/OTF fonts for fontTools vector paths.",
    )
    parser.add_argument(
        "--text-fallback",
        action="store_true",
        help="Force <text> system-font fallback instead of fontTools vector outlines.",
    )
    parser.add_argument(
        "--cadence",
        default="6H",
        help="Short cadence badge shown in SVG footer (e.g. '6H', '3H').",
    )
    parser.add_argument(
        "--preserve-on-error",
        action="store_true",
        help="If API fetch fails and output SVG already exists, exit 0 without overwriting it.",
    )
    args = parser.parse_args(argv)

    out_path = Path(args.output)
    cache_path = Path(args.cache) if args.cache else None

    try:
        raw_payload, source_label = fetch_ll2_launch(
            cache_path=cache_path,
            use_cache_only=args.use_cache_only,
        )
    except Exception as exc:
        if args.preserve_on_error and out_path.is_file():
            print(f"[WARN] {exc} — preserving existing SVG at {out_path}", file=sys.stderr)
            return 0
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    now_utc = dt.datetime.now(dt.timezone.utc)
    tel = parse_launch_telemetry(raw_payload, source_label)
    te = TextEngine(font_dir=args.font_dir, force_text_fallback=args.text_fallback)

    svg_content, countdown_plain = build_next_launch_svg(tel, now_utc, te, cadence_label=args.cadence)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".svg.tmp")
    tmp_path.write_text(svg_content, encoding="utf-8")
    validate_svg_xml(tmp_path)
    tmp_path.replace(out_path)

    size_bytes = out_path.stat().st_size
    print(f"OK | XML valid | {size_bytes:,} bytes | {out_path}")
    print(f"   | Source:    {tel.source_label}")
    print(f"   | Font Mode: {'Vector <path> (' + te.family_name + ')' if te.vector_mode else te.family_name}")
    print(f"   | Mission:   {tel.mission_title} ({tel.vehicle_badge})")
    print(f"   | Pad:       {tel.pad_display}")
    print(f"   | Window:    {tel.window_display} | Status: {tel.status_abbrev}")
    print(f"   | Countdown: {countdown_plain}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
