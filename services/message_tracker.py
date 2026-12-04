"""Conservative identity matching for overlapping, top-to-bottom chat frames."""
from copy import deepcopy
from dataclasses import replace
from math import isfinite
import unicodedata
from statistics import median
from uuid import uuid4

from models.data_models import Message


class FrameMessageTracker:
    # Logical screenshot pixels. Bounds cover measured OCR jitter without allowing
    # arbitrary bubble resizing; motion consensus uses centres to absorb height jitter.
    MOTION_SPREAD = 32

    def __init__(self, direction="up", conversation_id=None):
        if direction not in {"up", "down"}:
            raise ValueError("direction must be up or down")
        self.direction = direction
        # An unknown chat is deliberately scoped to one scan, not to an output folder.
        self.conversation_id = conversation_id or f"scan:{uuid4()}"
        self.previous = []
        self.fingerprint = None
        self.frame_size = None
        self.pending = []
        self._motion_shift = None
        self.pixel_shift = None
        self.previous_region_fingerprints = []

    def _stationary_overlap(self, old, messages, region_fingerprints):
        """Reuse only unique same-position, same-source-pixel observations."""
        pairs = []
        for i, a in enumerate(old):
            key = (self.previous_region_fingerprints[i]
                   if i < len(self.previous_region_fingerprints) else None)
            if not isinstance(key, str) or not a.original_region:
                continue
            for j, b in enumerate(messages):
                if (key == region_fingerprints[j] and a.original_region == b.original_region
                        and self._signature(a)[:2] == self._signature(b)[:2] and self._compatible(a, b)):
                    pairs.append((i, j))
        return {j: old[i] for i, j in pairs
                if sum(oi == i for oi, _ in pairs) == 1
                and sum(nj == j for _, nj in pairs) == 1
                and all((i - oi) * (j - nj) > 0 for oi, nj in pairs if (oi, nj) != (i, j))}

    @staticmethod
    def _signature(m):
        kind = m.message_type.value
        # Media paths can be rewritten by the image saver between observations.
        content = m.raw_ocr_text if kind in {"image", "sticker"} else m.content
        return (m.sender, kind, ''.join(unicodedata.normalize('NFKC', content).split()))

    @staticmethod
    def _displacement(old, new):
        a, b = old.original_region, new.original_region
        if not a or not b or min(a.width, a.height, b.width, b.height) <= 0:
            return None
        overlap = min(a.x + a.width, b.x + b.width) - max(a.x, b.x)
        if (abs(a.x - b.x) > 32 or overlap < min(a.width, b.width) * .5
                or abs(a.width - b.width) > max(8, min(24, max(a.width, b.width) * .4))
                or abs(a.height - b.height) > max(8, min(16, max(a.height, b.height) * .3))):
            return None
        return (b.y + b.height / 2) - (a.y + a.height / 2)

    @staticmethod
    def _pixel_displacement(old, new, shift):
        """Pixel registration can validate boxes whose OCR grouping changed size."""
        a, b = old.original_region, new.original_region
        if not a or not b or min(a.width, a.height, b.width, b.height) <= 0:
            return None
        overlap = min(a.x + a.width, b.x + b.width) - max(a.x, b.x)
        delta = (b.y + b.height / 2) - (a.y + a.height / 2)
        if (abs(a.x - b.x) > 32 or overlap < min(a.width, b.width) * .5
                or max(a.width, b.width) > 2 * min(a.width, b.width)
                or max(a.height, b.height) > 2 * min(a.height, b.height)
                or abs(delta - shift) > 48):
            return None
        return delta

    @staticmethod
    def _one_edit(a, b):
        """A long OCR near-match may support motion, but never inherits identity."""
        if min(len(a), len(b)) < 10 or abs(len(a) - len(b)) > 1:
            return False
        if len(a) == len(b):
            return sum(x != y for x, y in zip(a, b)) == 1
        if len(a) > len(b):
            a, b = b, a
        i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), len(a))
        return a[i:] == b[i + 1:]

    def _extend_clipped(self, old, messages, anchors, frame_size):
        matched = {j: old[i] for _, i, j, exact in anchors if exact}
        exact_signatures = {self._signature(old[i]) for _, i, _, exact in anchors if exact}
        if len(exact_signatures) < 2 or not self.frame_size or not frame_size or self.frame_size != frame_size:
            return matched
        shift = median(p[0] for p in anchors)
        height = frame_size[1]
        used_old = {p[1] for p in anchors}
        used_new = {p[2] for p in anchors}
        additions = []
        for i, a in enumerate(old):
            if i in used_old or not a.original_region or len(self._signature(a)[2]) < 10:
                continue
            for j, b in enumerate(messages):
                if (j in used_new or not b.original_region or self._signature(a) != self._signature(b)
                        or not self._compatible(a, b)):
                    continue
                ra, rb = a.original_region, b.original_region
                if min(ra.width, ra.height, rb.width, rb.height) <= 0:
                    continue
                overlap = min(ra.x + ra.width, rb.x + rb.width) - max(ra.x, rb.x)
                if abs(ra.x - rb.x) > 32 or overlap < min(ra.width, rb.width) * .8:
                    continue
                top_agrees = abs(rb.y - ra.y - shift) <= self.MOTION_SPREAD
                bottom_agrees = abs(rb.y + rb.height - ra.y - ra.height - shift) <= self.MOTION_SPREAD
                clipped_top = min(ra.y, rb.y) <= 8
                clipped_bottom = max(ra.y + ra.height, rb.y + rb.height) >= height - 8
                if not (clipped_top and bottom_agrees or clipped_bottom and top_agrees):
                    continue
                if all((i - oi) * (j - nj) > 0 for _, oi, nj, _ in anchors):
                    additions.append((i, j))
        # Never resolve competing partial boxes by choosing a best-looking one.
        for i, j in additions:
            if (sum(oi == i for oi, _ in additions) == 1
                    and sum(nj == j for _, nj in additions) == 1
                    and all((i - oi) * (j - nj) > 0 for oi, nj in additions if (oi, nj) != (i, j))):
                matched[j] = old[i]
        return matched

    def _moving_overlap(self, old, messages, frame_size, pixel_shift):
        self._motion_shift = pixel_shift
        pairs = []
        old_signatures = [self._signature(m) for m in old]
        new_signatures = [self._signature(m) for m in messages]
        for i, a in enumerate(old):
            for j, b in enumerate(messages):
                sa, sb = old_signatures[i], new_signatures[j]
                if not sa[2] or sa[:2] != sb[:2] or not self._compatible(a, b):
                    continue
                exact = sa == sb
                if not exact and not (sa[1] == 'text' and self._one_edit(sa[2], sb[2])):
                    continue
                shift = (self._pixel_displacement(a, b, pixel_shift) if pixel_shift is not None
                         else self._displacement(a, b))
                if shift is None or (self.direction == 'up' and shift <= self.MOTION_SPREAD
                                     or self.direction == 'down' and shift >= -self.MOTION_SPREAD):
                    continue
                pairs.append((shift, i, j, exact))

        # Enumerate every maximal displacement window, rather than choosing the
        # largest match. Repeating A/B patterns can explain several scroll offsets.
        pairs.sort()
        windows = []
        for start in range(len(pairs)):
            end = start + 1
            while end < len(pairs) and pairs[end][0] - pairs[start][0] <= self.MOTION_SPREAD:
                end += 1
            if windows and end == windows[-1][1]:
                continue  # A subset of the preceding window supplies no new evidence.
            windows.append((start, end))
        if pixel_shift is not None:
            windows = [(0, len(pairs))]
        candidates = []
        for start, end in windows:
            anchors = sorted(pairs[start:end], key=lambda p: (p[1], p[2]))
            if (len({p[1] for p in anchors}) != len(anchors)
                    or len({p[2] for p in anchors}) != len(anchors)
                    or [p[2] for p in anchors] != sorted(p[2] for p in anchors)):
                continue  # No unambiguous, one-to-one, order-preserving alignment.
            if (not any(p[3] for p in anchors)
                    or pixel_shift is None and (len({old_signatures[p[1]] for p in anchors}) < 2
                                               or len({new_signatures[p[2]] for p in anchors}) < 2)):
                continue
            # Missing/changed OCR nodes may interrupt the overlap. Only exact
            # normalized signatures reuse identities; near-matches remain fresh.
            candidates.append(anchors)
        if len(candidates) != 1:
            return {}
        anchors = candidates[0]
        if pixel_shift is None and len({old_signatures[i] for _, i, _, exact in anchors if exact}) >= 2:
            self._motion_shift = median(p[0] for p in anchors if p[3])
        return self._extend_clipped(old, messages, anchors, frame_size)

    def _recover_pending(self, old, messages, matched, frame_size):
        """Bridge at most two missed observations, using independently verified motion."""
        if self._motion_shift is None or not frame_size or self.frame_size != frame_size:
            self.pending = []
            return
        linked = {m.dedup_id for m in matched.values()}
        pool = [(m, misses + 1) for m, misses in self.pending]
        pool += [(m, 1) for m in old if m.dedup_id not in linked]
        projected = {}
        for m, misses in pool:
            r = m.original_region
            if misses > 3 or not r or not self._signature(m)[2] or m.dedup_id in linked:
                continue
            p = deepcopy(m)
            p.original_region = replace(r, y=r.y + self._motion_shift)
            if p.original_region.y > frame_size[1] or p.original_region.y + r.height < 0:
                continue
            projected[m.dedup_id] = (p, misses)
        pairs = []
        for identity, (p, _) in projected.items():
            for j, m in enumerate(messages):
                if j in matched or self._signature(p) != self._signature(m) or not self._compatible(p, m):
                    continue
                delta = (self._pixel_displacement(p, m, 0) if self.pixel_shift is not None
                         else self._displacement(p, m))
                if delta is not None and abs(delta) <= (48 if self.pixel_shift is not None else self.MOTION_SPREAD):
                    pairs.append((identity, j))
        for identity, j in pairs:
            if sum(i == identity for i, _ in pairs) == sum(n == j for _, n in pairs) == 1:
                matched[j] = projected[identity][0]
        linked.update(m.dedup_id for m in matched.values())
        self.pending = [(p, misses) for identity, (p, misses) in projected.items()
                        if identity not in linked and misses <= 2][-64:]

    def assign(self, messages: list[Message], frame_fingerprint=None, *, frame_size=None,
               pixel_shift=None, stationary=False, region_fingerprints=None) -> list[Message]:
        """Assign identities to all observations and return only new messages.

        Moving overlap needs distinct ordered anchors, or independent pixel motion.
        Moving OCR near-matches support motion but cannot reuse an ID. A
        validated stationary view additionally requires exact regional pixels.
        Without pixel evidence, single-anchor and repeated-only observations stay
        separate. Ambiguous mappings always remain separate.
        """
        frame_size = tuple(frame_size) if frame_size else None
        if pixel_shift is not None and (not isfinite(pixel_shift) or not frame_size
                or frame_size != self.frame_size or abs(pixel_shift) > frame_size[1] * .85
                or self.direction == 'up' and pixel_shift <= self.MOTION_SPREAD
                or self.direction == 'down' and pixel_shift >= -self.MOTION_SPREAD):
            pixel_shift = None
        self.pixel_shift = pixel_shift
        region_fingerprints = (list(region_fingerprints) if region_fingerprints is not None
                               and len(region_fingerprints) == len(messages) else [None] * len(messages))
        old = self.previous
        matched = {}
        same_frame = (frame_fingerprint is not None and frame_fingerprint == self.fingerprint
                      and len(old) == len(messages)
                      and [self._signature(m) for m in old]
                      == [self._signature(m) for m in messages]
                      and all(self._compatible(a, b) for a, b in zip(old, messages)))
        if same_frame:
            matched = dict(enumerate(old))
        elif (stationary or frame_fingerprint is not None and frame_fingerprint == self.fingerprint
              ) and frame_size is not None and frame_size == self.frame_size:
            # The caller's stationary proof is valid only before any scroll
            # following a successfully verified checkpoint restoration.
            matched = self._stationary_overlap(old, messages, region_fingerprints)
        else:
            matched = self._moving_overlap(old, messages, frame_size, pixel_shift)
            self._recover_pending(old, messages, matched, frame_size)
        fresh = []
        for i, m in enumerate(messages):
            m.conversation_id = self.conversation_id
            m.dedup_id = matched[i].dedup_id if i in matched else (m.dedup_id or str(uuid4()))
            if i in matched and m.message_time is None and matched[i].message_time is not None:
                for key in ('message_time', 'display_time', 'time_precision'):
                    setattr(m, key, getattr(matched[i], key))
                m.time_source, m.time_inferred = 'overlap_context', True
            if i not in matched:
                fresh.append(m)
        anchor = None
        for m in messages:
            if m.message_type.value == 'system':
                anchor = m if m.message_time is not None else None
            elif m.message_time is not None:
                anchor = m
            elif anchor is not None:
                m.message_time, m.display_time = anchor.message_time, anchor.display_time
                m.time_source, m.time_precision, m.time_inferred = 'context', 'minute_boundary', True
        # Snapshot before image writers or time filling can mutate caller objects.
        self.previous = deepcopy(messages)
        self.fingerprint = frame_fingerprint
        self.frame_size = frame_size
        self.previous_region_fingerprints = region_fingerprints
        return fresh

    @staticmethod
    def _compatible(a, b):
        return a.message_time is None or b.message_time is None or a.message_time == b.message_time

    def snapshot(self):
        from services.message_codec import message_record
        return {'direction': self.direction, 'conversation_id': self.conversation_id,
                'fingerprint': self.fingerprint, 'frame_size': self.frame_size, 'pixel_shift': self.pixel_shift,
                'previous_region_fingerprints': list(self.previous_region_fingerprints),
                'pending': [{'message': message_record(m, internal=True), 'misses': misses}
                            for m, misses in self.pending],
                'previous': [message_record(m, internal=True) for m in self.previous]}

    @classmethod
    def restore(cls, data):
        from services.message_codec import message_from_record
        tracker = cls(data['direction'], data['conversation_id'])
        tracker.fingerprint = data['fingerprint']
        tracker.frame_size = tuple(data['frame_size']) if data.get('frame_size') else None
        tracker.pending = [(message_from_record(p['message']), p['misses']) for p in data.get('pending', [])]
        tracker.previous = [message_from_record(r) for r in data['previous']]
        tracker.previous_region_fingerprints = list(data.get('previous_region_fingerprints', []))
        return tracker
