"""Empaqueta la aplicación como un único .exe con PyInstaller.

Uso:  python build_exe.py
Resultado:  dist/DNS Benchmark.exe

El icono se genera a partir del que dibuja la aplicación (theme.make_app_icon), así no hace
falta guardar ficheros de imagen en el repositorio.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import PyInstaller.__main__
from PySide6.QtCore import QBuffer, QIODevice, QSize
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
NAME = "DNS Benchmark"


def write_icon(path: Path) -> None:
    """Escribe un .ico con varios tamaños (cada uno como PNG, válido desde Windows Vista)."""
    from dnsbench.theme import make_app_icon

    app = QApplication.instance() or QApplication(sys.argv)
    icon = make_app_icon()
    images = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        icon.pixmap(QSize(size, size)).save(buffer, "PNG")
        images.append((size, bytes(buffer.data())))
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, data = b"", b""
    for size, png in images:
        dim = 0 if size >= 256 else size  # 0 significa 256 en el formato ICO
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    path.write_bytes(header + entries + data)
    del app


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    icon = BUILD / "icon.ico"
    write_icon(icon)
    PyInstaller.__main__.run([
        str(ROOT / "main.py"),
        "--name", NAME,
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--icon", str(icon),
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(BUILD / "pyinstaller"),
        "--specpath", str(BUILD),
    ])


if __name__ == "__main__":
    main()
