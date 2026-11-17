"""A tiny SVG recorder that stands in for ``tkinter.Canvas``.

The interactive charts draw with the familiar ``create_line`` /
``create_rectangle`` / ``create_oval`` / ``create_polygon`` / ``create_arc`` /
``create_text`` calls.  ``SvgCanvas`` records those calls as SVG markup so the
browser can display them; no GUI toolkit or imaging library is needed.

Items tagged ``"overlay"`` (hover highlights, tooltips) are kept apart from the
rest so the browser can redraw them without resending the whole chart.
"""

from __future__ import annotations

import html
import math
import re
import unicodedata
from typing import Any, Iterable

FONT_FAMILY = (
    "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
)

# Tk font sizes are in points; SVG wants pixels (96 dpi).
PT_TO_PX = 4 / 3

# Helvetica / Arial advance widths (1/1000 em) for ASCII 32..126.
_REGULAR = (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 "
    "556 556 556 556 556 556 556 556 556 556 278 278 584 584 584 556 "
    "1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 "
    "667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 "
    "333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 "
    "556 556 333 500 278 556 500 722 500 500 500 334 260 334 584"
)
_BOLD = (
    "278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 "
    "556 556 556 556 556 556 556 556 556 556 333 333 584 584 584 611 "
    "975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778 "
    "667 778 722 667 611 722 667 944 667 667 611 333 278 333 584 556 "
    "333 556 611 556 611 556 333 611 611 278 278 556 278 889 611 611 "
    "611 611 389 556 333 611 556 778 556 556 500 389 280 389 584"
)
_WIDTHS = {
    False: [int(v) for v in _REGULAR.split()],
    True: [int(v) for v in _BOLD.split()],
}

# Ascent / descent of the line box as a fraction of the font size.
_ASCENT, _DESCENT = 0.905, 0.212

_ANCHORS = {"center", "n", "s", "e", "w", "ne", "nw", "se", "sw"}
_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def text_width(text: str, px: float, bold: bool = False) -> float:
    """Estimated width in pixels of ``text`` at ``px`` pixels (single line)."""
    table = _WIDTHS[bold]
    total = 0.0
    for char in text:
        code = ord(char)
        if 32 <= code <= 126:
            total += table[code - 32]
        elif unicodedata.combining(char):
            continue
        elif unicodedata.east_asian_width(char) in ("W", "F"):
            total += 1000
        else:
            total += 600 if bold else 556
    return total * px / 1000


def _n(value: float) -> str:
    text = f"{float(value):.2f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _attr(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _paint(value: str | None, default: str) -> str:
    if value is None:
        return default
    return "none" if value == "" else value


def _tagset(tags: Any) -> frozenset:
    if tags is None:
        return frozenset()
    if isinstance(tags, str):
        return frozenset(tags.split())
    return frozenset(tags)


def _flatten(values: Iterable[Any]) -> Iterable[float]:
    for value in values:
        if isinstance(value, (list, tuple)):
            yield from _flatten(value)
        else:
            yield float(value)


def _pairs(coords: Iterable[Any]) -> list[tuple[float, float]]:
    """Coordinates as (x, y) pairs; Tk also accepts one flat or nested list."""
    flat = list(_flatten(coords))
    if len(flat) % 2:
        raise ValueError("Coordinates must come in x, y pairs")
    return list(zip(flat[0::2], flat[1::2]))


def parse_font(font: Any) -> tuple[str, float, bool]:
    """Turn a Tk-style font tuple into ``(family, pixel size, bold)``."""
    if not font:
        return FONT_FAMILY, 10 * PT_TO_PX, False
    family = str(font[0]) if len(font) > 0 else FONT_FAMILY
    size = float(font[1]) if len(font) > 1 else 10.0
    bold = "bold" in [str(part) for part in font[2:]]
    px = abs(size) if size < 0 else size * PT_TO_PX
    return family, px, bold


class SvgCanvas:
    """Records Tk-canvas style drawing calls as SVG elements."""

    def __init__(self) -> None:
        self._items: list[tuple[frozenset, str]] = []
        self._next_id = 0

    # ----- bookkeeping ----------------------------------------------------

    def _add(self, tags: Any, markup: str) -> int:
        self._items.append((_tagset(tags), markup))
        self._next_id += 1
        return self._next_id

    def delete(self, tag: str = "all") -> None:
        if tag == "all":
            self._items = []
        else:
            self._items = [item for item in self._items if tag not in item[0]]

    def fragment(self, overlay: bool = False) -> str:
        """SVG markup for the base layer, or for the ``overlay`` layer."""
        return "".join(
            markup for tags, markup in self._items if ("overlay" in tags) == overlay
        )

    # ----- shapes ---------------------------------------------------------

    def create_line(
        self, *coords: float, fill: str | None = "black", width: float = 1,
        smooth: bool = False, dash: Iterable[float] | None = None, tags: Any = None,
    ) -> int:
        pts = _pairs(coords)
        if len(pts) < 2:
            return self._add(tags, "")
        attrs = (
            f'fill="none" stroke="{_attr(_paint(fill, "none"))}" '
            f'stroke-width="{_n(width)}" stroke-linejoin="round"'
        )
        if dash:
            attrs += f' stroke-dasharray="{" ".join(_n(d) for d in dash)}"'
        if smooth and len(pts) > 2:
            # Tk's smoothing: quadratic curves whose control points are the
            # data points and whose ends are the midpoints between them.
            mid = lambda a, b: ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            d = [f"M{_n(pts[0][0])} {_n(pts[0][1])}"]
            first = mid(pts[0], pts[1])
            d.append(f"L{_n(first[0])} {_n(first[1])}")
            for i in range(1, len(pts) - 1):
                end = mid(pts[i], pts[i + 1])
                d.append(f"Q{_n(pts[i][0])} {_n(pts[i][1])} {_n(end[0])} {_n(end[1])}")
            d.append(f"L{_n(pts[-1][0])} {_n(pts[-1][1])}")
            return self._add(tags, f'<path d="{"".join(d)}" {attrs}/>')
        if len(pts) == 2 and not dash and (pts[0][0] == pts[1][0] or pts[0][1] == pts[1][1]):
            attrs += ' shape-rendering="crispEdges"'
        points = " ".join(f"{_n(x)},{_n(y)}" for x, y in pts)
        return self._add(tags, f'<polyline points="{points}" {attrs}/>')

    def _shape_style(self, fill: str | None, outline: str | None, width: float,
                     default_fill: str = "none", default_outline: str = "black") -> str:
        stroke = _paint(outline, default_outline)
        style = f'fill="{_attr(_paint(fill, default_fill))}" stroke="{_attr(stroke)}"'
        if stroke != "none":
            style += f' stroke-width="{_n(width)}"'
        return style

    def create_rectangle(
        self, x1: float, y1: float, x2: float, y2: float, *,
        fill: str | None = "", outline: str | None = "black", width: float = 1,
        tags: Any = None,
    ) -> int:
        style = self._shape_style(fill, outline, width)
        return self._add(
            tags,
            f'<rect x="{_n(min(x1, x2))}" y="{_n(min(y1, y2))}" '
            f'width="{_n(abs(x2 - x1))}" height="{_n(abs(y2 - y1))}" {style}/>',
        )

    def create_round_rectangle(
        self, x1: float, y1: float, x2: float, y2: float, radius: float, *,
        fill: str | None = "", outline: str | None = "black", width: float = 1,
        tags: Any = None,
    ) -> int:
        style = self._shape_style(fill, outline, width)
        return self._add(
            tags,
            f'<rect x="{_n(min(x1, x2))}" y="{_n(min(y1, y2))}" '
            f'width="{_n(abs(x2 - x1))}" height="{_n(abs(y2 - y1))}" '
            f'rx="{_n(radius)}" {style}/>',
        )

    def create_oval(
        self, x1: float, y1: float, x2: float, y2: float, *,
        fill: str | None = "", outline: str | None = "black", width: float = 1,
        tags: Any = None,
    ) -> int:
        style = self._shape_style(fill, outline, width)
        return self._add(
            tags,
            f'<ellipse cx="{_n((x1 + x2) / 2)}" cy="{_n((y1 + y2) / 2)}" '
            f'rx="{_n(abs(x2 - x1) / 2)}" ry="{_n(abs(y2 - y1) / 2)}" {style}/>',
        )

    def create_polygon(
        self, *coords: float, fill: str | None = "black", outline: str | None = "",
        width: float = 1, tags: Any = None,
    ) -> int:
        pts = _pairs(coords)
        style = self._shape_style(fill, outline, width, "black", "none")
        points = " ".join(f"{_n(x)},{_n(y)}" for x, y in pts)
        return self._add(tags, f'<polygon points="{points}" {style}/>')

    def create_arc(
        self, x1: float, y1: float, x2: float, y2: float, *,
        start: float = 0, extent: float = 90, style: str = "pieslice",
        fill: str | None = "", outline: str | None = "black", width: float = 1,
        tags: Any = None,
    ) -> int:
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        rx, ry = abs(x2 - x1) / 2, abs(y2 - y1) / 2
        if extent == 0 or rx == 0 or ry == 0:
            return self._add(tags, "")
        if abs(extent) >= 359.99:
            return self.create_oval(x1, y1, x2, y2, fill=fill, outline=outline,
                                    width=width, tags=tags)
        point = lambda deg: (
            cx + rx * math.cos(math.radians(deg)),
            cy - ry * math.sin(math.radians(deg)),
        )
        sx, sy = point(start)
        ex, ey = point(start + extent)
        large = 1 if abs(extent) > 180 else 0
        sweep = 0 if extent > 0 else 1  # Tk: positive extent is counter-clockwise
        arc = f"A{_n(rx)} {_n(ry)} 0 {large} {sweep} {_n(ex)} {_n(ey)}"
        if style == "arc":
            d = f"M{_n(sx)} {_n(sy)}{arc}"
            attrs = self._shape_style("", outline or fill, width)
        elif style == "chord":
            d = f"M{_n(sx)} {_n(sy)}{arc}Z"
            attrs = self._shape_style(fill, outline, width)
        else:
            d = f"M{_n(cx)} {_n(cy)}L{_n(sx)} {_n(sy)}{arc}Z"
            attrs = self._shape_style(fill, outline, width)
        return self._add(tags, f'<path d="{d}" {attrs} stroke-linejoin="round"/>')

    def create_text(
        self, x: float, y: float, *, text: str = "", anchor: str = "center",
        fill: str | None = "black", font: Any = None, tags: Any = None,
    ) -> int:
        if anchor not in _ANCHORS:
            raise ValueError(f"Unsupported text anchor: {anchor!r}")
        family, px, bold = parse_font(font)
        lines = _XML_BAD.sub("", str(text)).split("\n")
        line_h = (_ASCENT + _DESCENT) * px
        block = line_h * len(lines)
        if anchor in ("n", "ne", "nw"):
            top = y
        elif anchor in ("s", "se", "sw"):
            top = y - block
        else:
            top = y - block / 2
        if anchor in ("w", "nw", "sw"):
            align = "start"
        elif anchor in ("e", "ne", "se"):
            align = "end"
        else:
            align = "middle"
        attrs = (
            f'fill="{_attr(_paint(fill, "black"))}" font-family="{_attr(family)}" '
            f'font-size="{_n(px)}" text-anchor="{align}" xml:space="preserve"'
        )
        if bold:
            attrs += ' font-weight="bold"'
        spans = []
        for index, line in enumerate(lines):
            baseline = top + index * line_h + _ASCENT * px
            spans.append((baseline, html.escape(line, quote=False)))
        if len(spans) == 1:
            baseline, body = spans[0]
            markup = f'<text x="{_n(x)}" y="{_n(baseline)}" {attrs}>{body}</text>'
        else:
            inner = "".join(
                f'<tspan x="{_n(x)}" y="{_n(b)}">{body}</tspan>' for b, body in spans
            )
            markup = f"<text {attrs}>{inner}</text>"
        return self._add(tags, markup)
