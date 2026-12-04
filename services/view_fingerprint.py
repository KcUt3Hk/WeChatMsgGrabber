"""Exact viewport verification outside bounded, visually supported media."""
import hashlib


def region_pixel_fingerprints(image, messages):
    keys = []
    for message in messages:
        b = message.original_region
        if (b is None or min(b.x, b.y) < 0 or min(b.width, b.height) <= 0
                or b.x + b.width > image.width or b.y + b.height > image.height):
            keys.append(None)
            continue
        crop = image.crop((b.x, b.y, b.x + b.width, b.y + b.height)).convert('RGB')
        keys.append(hashlib.sha256(str(crop.size).encode() + crop.tobytes()).hexdigest())
    return keys


def views_match(expected, observed):
    if expected == observed:
        return True
    if not expected or not observed:
        return False
    stable = expected.get('stable_media')
    return bool(stable and stable.get('version') == 1 and stable == observed.get('stable_media')
                and {k: v for k, v in expected.items() if k != 'fingerprint'} ==
                {k: v for k, v in observed.items() if k != 'fingerprint'})


def _overlaps(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def masked_signature(image, boxes):
    """Hash every unmasked source pixel; masks must remain small and bounded."""
    from PIL import ImageDraw
    width, height = image.size
    if not boxes or len(boxes) > 8:
        raise ValueError('Invalid media viewport masks')
    total = 0
    for x, y, w, h in boxes:
        if min(w, h) <= 0 or min(x, y) < 0 or x + w > width or y + h > height:
            raise ValueError('Media mask is outside the viewport')
        total += w * h
    if total > width * height * .2:
        raise ValueError('Media masks cover too much of the viewport')
    masked = image.convert('RGB').copy()
    draw = ImageDraw.Draw(masked)
    for x, y, w, h in boxes:
        draw.rectangle((x, y, x + w - 1, y + h - 1), fill=(0, 0, 0))
    digest = hashlib.sha256(str(masked.size).encode() + masked.tobytes()).hexdigest()
    return {'version': 1, 'size': list(image.size), 'boxes': boxes, 'fingerprint': digest}


def media_signature(image, regions):
    """Require distributed flat text anchors before excluding image interiors.

    This does not classify exported messages or change OCR cache identities.
    Ambiguous, flat, gray, border-cropped, or overly large candidates stay exact.
    """
    import cv2
    import numpy as np
    rgb = np.asarray(image.convert('RGB'))
    height, width = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    edges = cv2.morphologyEx(cv2.Canny(gray, 40, 100), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if (min(w, h) < 40 or w * h > width * height * .15 or min(x, y) < 5
                or x + w + 4 >= width or y + h + 4 >= height
                or cv2.contourArea(contour) / max(1, w * h) < .8):
            continue
        patch = rgb[y:y+h, x:x+w].astype('int16')
        colorful = ((patch.max(axis=2) - patch.min(axis=2) > 24) & (patch.max(axis=2) > 60)).mean()
        quantized = (patch[:, :, 0] // 16) * 256 + (patch[:, :, 1] // 16) * 16 + patch[:, :, 2] // 16
        dominant = np.bincount(quantized.ravel(), minlength=4096).max() / (w * h)
        if colorful < .15 or dominant >= .6:
            continue
        boxes.append([int(x - 4), int(y - 4), int(w + 8), int(h + 8)])
    boxes.sort()
    if not boxes or len(boxes) > 8 or sum(b[2] * b[3] for b in boxes) > width * height * .2:
        return None
    from services.ocr_layout import text_containers
    def has_ink(box, maximum=.35):
        x, y, w, h = box
        if min(x, y) < 0 or min(w, h) <= 0 or x+w > width or y+h > height:
            return False
        patch = gray[y:y+h, x:x+w]
        ink = (np.abs(patch.astype('int16') - float(np.median(patch))) > 32).astype('uint8')
        if not .015 <= float(ink.mean()) <= maximum:
            return False
        _, _, stats, _ = cv2.connectedComponentsWithStats(ink, 8)
        return sum(int(s[cv2.CC_STAT_AREA]) >= 3 for s in stats[1:]) >= 2

    anchors = set()
    supported = False
    for b in text_containers(image):
        box = (b.x, b.y, b.width, b.height)
        if any(_overlaps(box, media) for media in boxes):
            continue
        if has_ink(box):
            anchors.add(box)
    # Bare timestamps and text rows are useful landmarks too. Do not count
    # their glyph box a second time when a containing bubble is already known.
    for region in regions:
        if region.type != 'text' or not region.text.strip():
            continue
        b = region.bounding_box
        box = (b.x, b.y, b.width, b.height)
        if any(_overlaps(box, media) for media in boxes) or not has_ink(box, .65):
            continue
        supported = True
        if not any(_overlaps(box, anchor) for anchor in anchors):
            anchors.add(box)
    if len(anchors) < 3 or not supported:
        return None
    span_x = max(b[0] + b[2] for b in anchors) - min(b[0] for b in anchors)
    span_y = max(b[1] + b[3] for b in anchors) - min(b[1] for b in anchors)
    # Keep distribution conservative without rejecting a valid three-bubble
    # layout for a few source pixels at the viewport-size threshold.
    if span_x + 4 < width * .2 or span_y + 4 < height * .2:
        return None
    return masked_signature(image, boxes)
