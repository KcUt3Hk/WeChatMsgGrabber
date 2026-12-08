"""Run the real OCRProcessor against a generated first-run sample.

Set PADDLE_PDX_CACHE_HOME and HOME to isolated directories under --root before use.
"""

import argparse
import json
import logging
import os
from pathlib import Path
import sys
import time

DEFAULT_ROOT = "/tmp/msg-first-run"
CJK_FONTS = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/Library/Fonts/Alibaba-PuHuiTi-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)


def find_font(explicit: str | None) -> Path | None:
    candidates = (explicit,) if explicit else (os.environ.get("MSG_FIRST_RUN_FONT"), *CJK_FONTS)
    for candidate in candidates:
        if candidate and Path(candidate).expanduser().is_file():
            return Path(candidate).expanduser()
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=os.environ.get("MSG_FIRST_RUN_ROOT", DEFAULT_ROOT),
                        help="isolated test root (default: MSG_FIRST_RUN_ROOT or /tmp/msg-first-run)")
    parser.add_argument("--font", help="CJK font file (default: MSG_FIRST_RUN_FONT or a known system CJK font)")
    args = parser.parse_args()

    root = Path(args.root).expanduser().resolve()
    cache_value = os.environ.get("PADDLE_PDX_CACHE_HOME")
    home_value = os.environ.get("HOME")
    cache = Path(cache_value).expanduser().resolve() if cache_value else None
    home = Path(home_value).expanduser().resolve() if home_value else None
    if cache not in (root / "paddlex", root / "paddlex-bos") or home != root / "home":
        print(f"Refusing to run: PADDLE_PDX_CACHE_HOME must be {root / 'paddlex'} "
              f"or {root / 'paddlex-bos'}, and HOME must be {root / 'home'}.", file=sys.stderr)
        return 2

    font_path = find_font(args.font)
    if font_path is None:
        print("No CJK font found; use --font /path/to/CJK-font.ttf "
              "or set MSG_FIRST_RUN_FONT.", file=sys.stderr)
        return 3

    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype(str(font_path), 56)
    except OSError as exc:
        print(f"Cannot load CJK font {font_path}: {exc}; use --font to specify a valid font.",
              file=sys.stderr)
        return 3

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    image = Image.new("RGB", (900, 200), "white")
    draw = ImageDraw.Draw(image)
    expected = "微信测试 2026 订单 12345"
    draw.text((35, 55), expected, font=font, fill="black")
    image_path = root / "ocr_sample.png"
    root.mkdir(parents=True, exist_ok=True)
    image.save(image_path)

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from services.ocr_processor import OCRProcessor

    processor = OCRProcessor()
    assert processor.config.enable_paddlex_offline is False
    start = time.monotonic()
    print(json.dumps({"event": "start", "source": os.environ.get("PADDLE_PDX_MODEL_SOURCE", "huggingface"), "cache": str(cache), "home": str(home), "image": str(image_path), "expected": expected}, ensure_ascii=False), flush=True)
    try:
        initialized = processor.initialize_engine()
        init_seconds = time.monotonic() - start
        print(json.dumps({"event": "initialized", "ok": initialized, "seconds": round(init_seconds, 3), "kwargs": getattr(processor, "engine_init_kwargs", None)}, ensure_ascii=False), flush=True)
        if not initialized:
            return 3
        result = processor.process_image(image, preprocess=False)
        print(json.dumps({"event": "ocr", "text": result.text, "confidence": result.confidence, "seconds_total": round(time.monotonic() - start, 3)}, ensure_ascii=False), flush=True)
        return 0 if "12345" in result.text and "微信" in result.text else 4
    finally:
        processor.cleanup()


if __name__ == "__main__":
    sys.exit(main())
