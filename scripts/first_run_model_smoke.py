"""Run the real OCRProcessor against a generated first-run sample.

Set PADDLE_PDX_CACHE_HOME and HOME to empty, disposable directories before use.
"""

import json
import logging
import os
from pathlib import Path
import sys
import time

from PIL import Image, ImageDraw, ImageFont


def main() -> int:
    root = Path("/tmp/msg-first-run-20261205")
    cache = Path(os.environ.get("PADDLE_PDX_CACHE_HOME", ""))
    home = Path(os.environ.get("HOME", ""))
    if cache not in (root / "paddlex", root / "paddlex-bos") or home != root / "home":
        print("Refusing to run without the isolated cache and HOME", file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    image = Image.new("RGB", (900, 200), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("/Library/Fonts/Alibaba-PuHuiTi-Regular.ttf", 56)
    expected = "微信测试 2026 订单 12345"
    draw.text((35, 55), expected, font=font, fill="black")
    image_path = root / "ocr_sample.png"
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
