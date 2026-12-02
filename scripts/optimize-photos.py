#!/usr/bin/env python3
"""Przygotowuje zdjęcia portfolio: zmniejsza je i kompresuje przez Pixio.

Oryginały leżą w `photos-src/<folder>/`, wynik trafia do `src/photos/<folder>/`
jako `<nazwa>-<szerokość>w.webp` (np. `cdn-start-1200w.webp`, `cdn-start-1920w.webp`).
`src/photos.ts` sam składa z nich `srcset`, więc telefon pobiera mniejszą wersję,
a podgląd na dużym ekranie większą.

Wymaga uruchomionego backendu Pixio (publiczny endpoint kompresji, bez znaku
wodnego i bez zapisu na serwerze):

    python scripts/optimize-photos.py                      # Pixio na http://127.0.0.1:8000
    python scripts/optimize-photos.py --pixio http://127.0.0.1:8765
    python scripts/optimize-photos.py --force              # przelicz wszystko od nowa

Zależności: Python 3.10+ i Pillow (`pip install pillow`).
"""
from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = ROOT / "photos-src"
OUTPUT_DIR = ROOT / "src" / "photos"

# Dłuższy bok każdej wersji. 1200 px wystarcza na kartę na telefonie (ekran ~390 px × DPR 3),
# 1920 px na kartę na ekranie retina i na pełnoekranowy podgląd.
VARIANTS = (1200, 1920)
RASTER = {".png", ".jpg", ".jpeg", ".webp"}
PASSTHROUGH = {".gif", ".svg", ".avif"}
EXTENSIONS = {"webp": "webp", "jpg": "jpg", "jpeg": "jpg", "png": "png"}


def variant_sizes(width: int, height: int) -> list[tuple[int, int]]:
    sizes: dict[int, tuple[int, int]] = {}
    for box in VARIANTS:
        scale = min(1.0, box / max(width, height))
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        sizes[size[0]] = size
    return sorted(sizes.values())


def outputs_for(relative: Path) -> list[Path]:
    """Pliki w src/photos należące do danego oryginału (wszystkie wersje i ewentualna kopia)."""
    folder = OUTPUT_DIR / relative.parent
    if not folder.exists():
        return []
    pattern = re.compile(rf"^{re.escape(relative.stem)}(-\d+w)?\.[a-z0-9]+$", re.IGNORECASE)
    return [path for path in folder.iterdir() if path.is_file() and pattern.match(path.name)]


def encode_png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return buffer.getvalue()


def compress(pixio: str, data: bytes, filename: str) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = b"".join(
        [
            f"--{boundary}\r\n".encode(),
            b'Content-Disposition: form-data; name="format"\r\n\r\nwebp\r\n',
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
            b"Content-Type: image/png\r\n\r\n",
            data,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
    )
    request = urllib.request.Request(
        f"{pixio.rstrip('/')}/api/panel/compress/",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )

    for _ in range(20):
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                target = response.headers.get("X-Pixio-Format", "webp").lower()
                return response.read(), EXTENSIONS.get(target, target)
        except urllib.error.HTTPError as error:
            if error.code in (429, 503):
                wait = int(error.headers.get("Retry-After") or 5)
                print(f"    Pixio prosi o chwilę przerwy ({wait} s)…", flush=True)
                time.sleep(wait + 1)
                continue
            detail = error.read().decode("utf-8", "replace")
            try:
                detail = json.dumps(json.loads(detail), ensure_ascii=False)
            except ValueError:
                pass
            raise RuntimeError(f"Pixio zwróciło {error.code}: {detail}") from None
    raise RuntimeError("Pixio wciąż odrzuca żądania (limit) — spróbuj ponownie później.")


def is_fresh(source: Path, existing: list[Path], expected: set[str]) -> bool:
    names = {path.name for path in existing}
    if names != expected:
        return False
    return all(path.stat().st_mtime >= source.stat().st_mtime for path in existing)


def main() -> None:
    parser = argparse.ArgumentParser(description="Zmniejsza zdjęcia portfolio i kompresuje je przez Pixio.")
    parser.add_argument("--pixio", default="http://127.0.0.1:8000", help="adres backendu Pixio")
    parser.add_argument("--force", action="store_true", help="przelicz także aktualne pliki")
    args = parser.parse_args()

    if not SOURCE_DIR.exists():
        sys.exit(f"Brak katalogu z oryginałami: {SOURCE_DIR}")

    sources = sorted(path for path in SOURCE_DIR.rglob("*") if path.is_file())
    total_before = total_after = 0

    for source in sources:
        relative = source.relative_to(SOURCE_DIR)
        extension = source.suffix.lower()
        existing = outputs_for(relative)
        target_dir = OUTPUT_DIR / relative.parent

        if extension in PASSTHROUGH:
            target = target_dir / relative.name
            if args.force or not target.exists() or target.stat().st_mtime < source.stat().st_mtime:
                target_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                print(f"• {relative.as_posix()} (skopiowano bez zmian)")
            continue

        if extension not in RASTER:
            continue

        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened)
            image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")

        sizes = variant_sizes(*image.size)
        if not args.force and is_fresh(source, existing, {f"{source.stem}-{w}w.webp" for w, _ in sizes}):
            continue

        print(f"• {relative.as_posix()}  {image.width}×{image.height}", flush=True)
        results: list[tuple[Path, bytes]] = []
        for width, height in sizes:
            resized = image if (width, height) == image.size else image.resize((width, height), Image.Resampling.LANCZOS)
            data, ext = compress(args.pixio, encode_png(resized), f"{source.stem}-{width}w.png")
            results.append((target_dir / f"{source.stem}-{width}w.{ext}", data))
            print(f"    {width}×{height} → {len(data) / 1024:.0f} KB", flush=True)

        for path in existing:
            path.unlink()
        target_dir.mkdir(parents=True, exist_ok=True)
        for path, data in results:
            path.write_bytes(data)

        total_before += source.stat().st_size
        total_after += sum(len(data) for _, data in results)

    if total_before:
        print(f"\nOryginały: {total_before / 1e6:.1f} MB → wszystkie wersje po Pixio: {total_after / 1e6:.1f} MB")
    else:
        print("Wszystkie zdjęcia są aktualne.")


if __name__ == "__main__":
    main()
