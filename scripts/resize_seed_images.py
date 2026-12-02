"""把 seed-images 下的菜品图压缩到适合家庭局域网使用的尺寸。

仅维护种子图时运行，不是服务端运行依赖：
    .venv/Scripts/python.exe -m pip install pillow
    .venv/Scripts/python.exe scripts/resize_seed_images.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

SEED_DIR = Path(__file__).resolve().parent.parent / "seed-images"
MAX_SIZE = 900
QUALITY = 82


def main() -> None:
    for path in SEED_DIR.glob("*.jpg"):
        image = Image.open(path).convert("RGB")
        width, height = image.size
        scale = MAX_SIZE / max(width, height)
        if scale < 1:
            image = image.resize(
                (round(width * scale), round(height * scale)),
                Image.Resampling.LANCZOS,
            )
        image.save(path, quality=QUALITY, optimize=True)
        print(f"{path.name}: {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
