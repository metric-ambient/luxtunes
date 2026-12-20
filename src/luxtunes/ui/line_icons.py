"""The line icons of the top and bottom bars (library tabs, views, shuffle,
repeat, sleep, volume…), drawn in the theme's colors from small SVGs, so
they suit any background. A two-state icon is dim while off, and in the
accent (with a dot under it, so on/off isn't told by color alone) while on.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

STROKE = ('fill="none" stroke="{c}" stroke-width="{w}" stroke-linecap="round" '
          'stroke-linejoin="round"')

SHAPES = {
    "music": '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
    "audiobooks": '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5v14z"/>'
                  '<path d="M6.5 17A2.5 2.5 0 0 0 4 19.5 2.5 2.5 0 0 0 6.5 22H20v-5"/>',
    "list": '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    "album": '<rect x="3" y="3.5" width="7" height="7" rx="1"/>'
             '<path d="M13 4.5h8M13 9.5h8M3 14.5h18M3 19.5h18"/>',
    "grid": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/>'
            '<rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    "carousel": '<rect x="8" y="5" width="8" height="12" rx="1"/><path d="M5 7l-3 1v8l3 1M19 7l3 1v8l-3 1"/>',
    # Shuffle and repeat: the LuxTunes app's own line icons (LuxIcons.kt), drawn
    # 2 wide while off and 2.4 while on, as there.
    "shuffle": '<path d="M3 7h3.5c4 0 6 10 10 10H21M3 17h3.5c1.6 0 2.8-1.6 3.9-3.6'
               'M14 7h7M18 4l3 3-3 3M18 14l3 3-3 3"/>',
    "repeat": '<path d="M17 3l3 3-3 3M20 6H8a4 4 0 0 0-4 4v1M7 21l-3-3 3-3M4 18h12a4 4 0 0 0 4-4v-1"/>',
    "repeat_one": '<path d="M17 3l3 3-3 3M20 6H8a4 4 0 0 0-4 4v1M7 21l-3-3 3-3M4 18h12a4 4 0 0 0 4-4v-1'
                  'M11.5 10.5l1.5-1v5"/>',
    "sleep": '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
    "volume": '<path d="M11 5L6 9H2v6h4l5 4zM15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "eject": '<path d="M12 5l7 8H5z"/><path d="M5 18h14"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "folder_plus": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
                   '<path d="M12 10.5v5M9.5 13h5"/>',
    "up": '<path d="M6 15l6-6 6 6"/>',
    "new_dot": '<circle cx="12" cy="12" r="4.5"/>',
    "download_circle": '<circle cx="12" cy="12" r="9.5"/><path d="M12 7v9M8 12.5l4 4 4-4"/>',
    # Filled, as Material icons (what the LuxTunes app uses for playback).
    "skip_previous": '<path d="M6 6h2v12H6zm3.5 6l8.5 6V6z"/>',
    "skip_next": '<path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/>',
    "play": '<path d="M8 5v14l11-7z"/>',
    "fast_rewind": '<path d="M11 18V6l-8.5 6 8.5 6zm.5-6l8.5 6V6l-8.5 6z"/>',
    "fast_forward": '<path d="M4 18l8.5-6L4 6v12zm9-12v12l8.5-6L13 6z"/>',
    "volume_low": '<path d="M11 5L6 9H2v6h4l5 4z"/>',
    "ipod": '<rect x="6" y="2" width="12" height="20" rx="2.5"/><rect x="8.5" y="4.5" width="7" '
            'height="5" rx="0.5"/><circle cx="12" cy="15.5" r="3.2"/>',
    "disc": '<circle cx="12" cy="12" r="9.5"/><circle cx="12" cy="12" r="2.5"/>',
    "warning": '<path d="M12 3.5L2.5 20h19z"/><path d="M12 10v4.5M12 17.2v.3"/>',
    "pause": '<path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/>',
    "stop": '<path d="M6 6h12v12H6z"/>',
    "bedtime": '<path d="M12.34 2.02C6.59 1.82 2 6.42 2 12c0 5.52 4.48 10 10 10 3.71 0 6.93-2.02 '
               '8.66-5.02-7.51-.25-12.09-8.43-8.32-14.96z"/>',
    # The app's Material icons: tabs (Movie, Tv, Mic), playlists and Up Next
    # (QueueMusic) and smart playlists (Bolt).
    "movie": '<path d="M18 4l2 4h-3l-2-4h-2l2 4h-3l-2-4H8l2 4H7L5 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 '
             '1.1.9 2 2 2h16c1.1 0 2-.9 2-2V4h-4z"/>',
    "tv_filled": '<path d="M21 3H3c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h5v2h8v-2h5c1.1 0 1.99-.9 '
                 '1.99-2L23 5c0-1.1-.9-2-2-2zm0 14H3V5h18v12z"/>',
    "mic": '<path d="M12 14c1.66 0 2.99-1.34 2.99-3L15 5c0-1.66-1.34-3-3-3S9 3.34 9 5v6c0 1.66 '
           '1.34 3 3 3zm5.3-3c0 3-2.54 5.1-5.3 5.1S6.7 14 6.7 11H5c0 3.41 2.72 6.23 6 '
           '6.72V21h2v-3.28c3.28-.48 6-3.3 6-6.72h-1.7z"/>',
    "queue_music": '<path d="M15 6H3v2h12V6zm0 4H3v2h12v-2zM3 16h8v-2H3v2zM17 6v8.18c-.31-.11-.65'
                   '-.18-1-.18-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3V8h3V6h-5z"/>',
    "bolt": '<path d="M11 21h-1l1-7H7.5c-.58 0-.57-.32-.38-.66.19-.34.05-.08.07-.12C8.48 10.94 '
            '10.42 7.54 13 3h1l-1 7h3.5c.49 0 .56.33.47.51l-.07.15C12.96 17.55 11 21 11 21z"/>',
    # A phone in the sidebar: a modern smartphone, all screen, with the short
    # bar along its bottom edge (not a phone with keys, or a landline).
    "smartphone": '<rect x="6" y="2" width="12" height="20" rx="2.5"/><path d="M10.5 18.5h3"/>',
    # The Home Library (top left, beside Devices): a house.
    "home": '<path d="M3 11.5L12 4l9 7.5"/><path d="M5.5 9.5V20h5v-5.5h3V20h5V9.5"/>',
    "down": '<path d="M6 9l6 6 6-6"/>',
    "left": '<path d="M15 6l-6 6 6 6"/>',
    "right": '<path d="M9 6l6 6-6 6"/>',
    # The playlists column (the button that shows or hides it), Radio Mix,
    # the Equalizer, and the album art's grow and shrink arrows.
    "sidebar": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    "radio": '<circle cx="12" cy="12" r="2"/><path d="M16.2 7.8a6 6 0 0 1 0 8.4M7.8 16.2a6 6 0 0 1 0-8.4'
             'M19 5a10 10 0 0 1 0 14M5 19A10 10 0 0 1 5 5"/>',
    "equalizer": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    "grow": '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
    "shrink": '<path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7"/>',
}


FILLED = {"skip_previous", "skip_next", "play", "pause", "stop", "bedtime",
          "fast_rewind", "fast_forward",
          "movie", "tv_filled", "mic", "queue_music", "bolt", "new_dot"}
DOT_ROOM = 8                 # below a toggle's glyph: where its "on" dot goes
LABEL_ROOM = 11              # below the sleep timer's moon: the time left


def _render(name: str, color: str, size: int, dot: str | None = None,
            room: bool = False, width: float = 2, label: str = "",
            label_width: int = 0) -> QPixmap:
    """The icon at size × size (twice that, for sharp screens). room: the
    pixmap has DOT_ROOM above and below the glyph, so the glyph stays in the
    middle, in line with icons without a dot, and the dot (if any) is drawn
    below it: on and off are the same size. label: a few words under the
    glyph the same way, in label_width wide, LABEL_ROOM above and below."""
    scale = 2
    extra = LABEL_ROOM if label_width else DOT_ROOM if room else 0
    full_width = max(size, label_width)
    height = size + 2 * extra
    pixmap = QPixmap(full_width * scale, height * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    glyph = size
    style = (f'fill="{QColor(color).name()}" stroke="none"' if name in FILLED
             else STROKE.format(c=QColor(color).name(), w=width))
    try:
        from PySide6.QtSvg import QSvgRenderer
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
               + style + '>' + SHAPES[name] + '</svg>')
        QSvgRenderer(QByteArray(svg.encode())).render(
            painter, QRectF((full_width - glyph) / 2, extra, glyph, glyph))
    except ImportError:                     # no QtSvg: a plain mark rather than nothing
        painter.setPen(QColor(color))
        painter.drawText(QRectF((full_width - size) / 2, extra, size, glyph),
                         Qt.AlignmentFlag.AlignCenter, "•")
    if dot:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(dot))
        painter.drawEllipse(QRectF(full_width / 2 - 2.5, extra + size + DOT_ROOM / 2 - 1.5, 5, 5))
    if label:
        font = QFont(painter.font())
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(QRectF(0, extra + size, full_width, LABEL_ROOM),
                         Qt.AlignmentFlag.AlignCenter, label)
    painter.end()
    return pixmap


def icon(name: str, color: str, size: int = 20) -> QIcon:
    return QIcon(_render(name, color, size))


def toggle_icon(name: str, off_color: str, on_color: str, size: int = 22,
                dot_when_on: bool = True, on_width: float = 2) -> QIcon:
    """Dim while off; the on color plus a dot under it while on (a checkable
    button's state), its lines on_width wide. Both the same size: size wide,
    size + 2 × DOT_ROOM tall (the glyph in the middle) with a dot, else size tall."""
    result = QIcon()
    result.addPixmap(_render(name, off_color, size, room=dot_when_on),
                     QIcon.Mode.Normal, QIcon.State.Off)
    result.addPixmap(_render(name, on_color, size, on_color if dot_when_on else None,
                             room=dot_when_on, width=on_width), QIcon.Mode.Normal, QIcon.State.On)
    return result


def labeled_icon(name: str, off_color: str, on_color: str, size: int, label: str,
                 label_width: int) -> QIcon:
    """Like toggle_icon, with label (e.g. the time left) under the glyph in place
    of the dot: label_width wide, size + 2 × LABEL_ROOM tall, the glyph in the
    middle either way."""
    result = QIcon()
    result.addPixmap(_render(name, off_color, size, label=label, label_width=label_width),
                     QIcon.Mode.Normal, QIcon.State.Off)
    result.addPixmap(_render(name, on_color, size, label=label, label_width=label_width),
                     QIcon.Mode.Normal, QIcon.State.On)
    return result


def set_media_icons(buttons: dict, labels: dict = None, size: int = 20) -> None:
    """The Pop-Out Player's, Mini Player's and video's controls in the app's
    own line icons, in the theme's text color: buttons {QToolButton: shape},
    labels {QLabel: shape} (the small volume ends). Called again when the
    theme changes."""
    from luxtunes.ui import theme
    color = theme.current["text"]
    for button, shape in buttons.items():
        button.setIcon(icon(shape, color, size))
    for label, shape in (labels or {}).items():
        label.setPixmap(icon(shape, color, 14).pixmap(14, 14))


def tab_icon(name: str, off_color: str, on_color: str, size: int = 20) -> QIcon:
    """A tab's icon: dim while not chosen, the chosen color while it is (no dot:
    a chosen tab has its own accent bar or box)."""
    return toggle_icon(name, off_color, on_color, size, dot_when_on=False)


ICON_SIZE = QSize(20, 20)
