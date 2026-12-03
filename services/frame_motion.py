"""Verify vertical screenshot translation independently of OCR text and boxes."""
from statistics import median


def verified_vertical_shift(before, after, direction):
    if before is None or after is None or before.size != after.size:
        return None
    import cv2
    import numpy as np

    detector = cv2.ORB_create(nfeatures=1600, edgeThreshold=12, fastThreshold=12)
    ka, da = detector.detectAndCompute(np.asarray(before.convert('L')), None)
    kb, db = detector.detectAndCompute(np.asarray(after.convert('L')), None)
    if da is None or db is None:
        return None
    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(da, db)
    points = []
    for match in matches:
        if match.distance > 32:
            continue
        x, y = ka[match.queryIdx].pt
        nx, ny = kb[match.trainIdx].pt
        dy = ny - y
        if abs(nx - x) > 3 or abs(dy) > before.height * .85:
            continue
        if direction == 'up' and dy <= 32 or direction == 'down' and dy >= -32:
            continue
        points.append((dy, x, y))
    points.sort()
    windows = []
    for start in range(len(points)):
        end = start + 1
        while end < len(points) and points[end][0] - points[start][0] <= 4:
            end += 1
        windows.append(points[start:end])
    if not windows:
        return None
    best = max(windows, key=len)
    shift = median(p[0] for p in best)
    if len(best) < 16 or len(best) < len(points) * .65:
        return None
    # A single repeated word or small card cannot establish whole-view motion.
    if (max(p[1] for p in best) - min(p[1] for p in best) < before.width * .18
            or max(p[2] for p in best) - min(p[2] for p in best) < before.height * .18):
        return None
    return shift
