"""Bundled Lucide SVGs, rendered/cached on the GUI thread; filenames only."""

from functools import lru_cache
from importlib.resources import files
from pathlib import PureWindowsPath

from PySide6.QtCore import QByteArray, QRectF
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtCore import Qt
from PySide6.QtSvg import QSvgRenderer


# Fixed resource names only: never construct a resource path from a user filename.
_STYLES = {
    "file": ("file", "#84918B"),
    "image": ("image", "#7C8FAD"),
    "video": ("video", "#9284A4"),
    "pdf": ("file-type", "#AC817B"),
    "document": ("file-text", "#7B92A0"),
    "archive": ("file-archive", "#A18F72"),
    "audio": ("headphones", "#9A85A1"),
    "script": ("file-code", "#7E9893"),
    "spreadsheet": ("sheet", "#7D987F"),
    "folder": ("folder", "#4E8B75"),
    "folder-open": ("folder-open", "#4E8B75"),
    "chevron-down": ("chevron-down", "#62786C"),
    "chevron-right": ("chevron-right", "#62786C"),
}
_EXTENSIONS = {
    "image": "png jpg jpeg gif bmp webp svg ico tif tiff avif heic xcf psd kra",
    "video": "mp4 mkv mov avi webm wmv m4v mpg mpeg",
    "pdf": "pdf",
    "document": "txt md rst rtf doc docx odt pages ppt pptx odp tex",
    "archive": "zip 7z rar tar gz bz2 xz tgz zst",
    "audio": "mp3 wav flac ogg opus aac m4a wma aiff",
    "script": "py pyw js ts jsx tsx vbs ps1 bat cmd sh rb pl lua sql",
    "spreadsheet": "xls xlsx xlsm ods csv tsv numbers",
}
_CATEGORIES = {"." + ext: category for category, exts in _EXTENSIONS.items() for ext in exts.split()}


def file_icon_spec(filename):
    """Classify the last extension case-insensitively; no filesystem access."""
    category = _CATEGORIES.get(PureWindowsPath(filename).suffix.casefold(), "file")
    return category, _STYLES[category][1]


@lru_cache(maxsize=64)
def icon(category, *, muted=False, size=22):
    """Cache multi-DPI pixmaps from app resources, including transparent background."""
    asset, color = _STYLES[category]
    data = files(__package__).joinpath("assets", "lucide", asset + ".svg").read_bytes()
    data = data.replace(b"currentColor", ("#ADB6B0" if muted else color).encode("ascii"))
    renderer = QSvgRenderer(QByteArray(data))
    if not renderer.isValid():
        raise ValueError(f"Invalid bundled icon: {asset}")
    result = QIcon()
    for scale in (1, 2, 3):
        pixmap = QPixmap(size * scale, size * scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        result.addPixmap(pixmap)
    return result
