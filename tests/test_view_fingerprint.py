from copy import deepcopy

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageChops

from models.data_models import Rectangle, TextRegion
from services.scan_session import ScanSession, ResumeMismatch
from services.view_fingerprint import masked_signature, media_signature, views_match
from tests.test_scan_identity_integration import desktop_modules

pytestmark = pytest.mark.unit


def scene(seed=1):
    image = Image.new('RGB', (500, 600), (30, 30, 30))
    photo = np.random.default_rng(seed).integers(30, 235, (100, 100, 3), dtype=np.uint8)
    image.paste(Image.fromarray(photo), (30, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle((29, 39, 130, 140), outline='white')
    regions = []
    for n, y in enumerate((230, 340, 450)):
        box = Rectangle(20, y, 160, 40)
        draw.rounded_rectangle((20, y, 179, y+39), radius=8, fill=(55, 55, 55))
        draw.text((30, y+10), 'text 100 ' + str(n), fill='white')
        regions.append(TextRegion('text 100 ' + str(n), Rectangle(30, y+10, 100, 20),
                                  .99, container_box=box))
    return image, regions


def view(image, signature):
    import hashlib
    return {'fingerprint': hashlib.sha256(image.tobytes()).hexdigest(),
            'title': 'synthetic chat', 'bounds': [0, 0, 500, 600], 'stable_media': signature}


def test_animated_image_can_change_while_every_other_pixel_stays_exact(tmp_path):
    first, regions = scene(1)
    second, _ = scene(2)
    signature = media_signature(first, regions)
    assert signature is not None
    expected = view(first, signature)
    observed = view(second, masked_signature(second, signature['boxes']))
    assert expected['fingerprint'] != observed['fingerprint']
    session = ScanSession.create(tmp_path, {})
    session.state['view'] = expected
    session.validate_view(observed)


def test_serialized_checkpoint_preserves_frozen_media_masks(tmp_path):
    first, regions = scene(1)
    second, _ = scene(2)
    signature = media_signature(first, regions)
    session = ScanSession.create(tmp_path, {})
    session.state['view'] = view(first, signature)
    session.save()
    loaded = ScanSession(session.path)
    assert loaded.state['view'] == session.state['view']
    loaded.validate_view(view(second, masked_signature(second, loaded.state['view']['stable_media']['boxes'])))


def test_single_pixel_text_change_outside_media_rejects_resume(tmp_path):
    first, regions = scene()
    signature = media_signature(first, regions)
    second = first.copy()
    second.putpixel((50, 462), (250, 0, 0))
    session = ScanSession.create(tmp_path, {})
    session.state['view'] = view(first, signature)
    before = session.journal.read_bytes()
    with pytest.raises(ResumeMismatch):
        session.validate_view(view(second, masked_signature(second, signature['boxes'])))
    assert session.state['status'] == 'needs_position' and session.journal.read_bytes() == before


def test_real_scroll_cannot_match_media_masked_view():
    image, regions = scene()
    signature = media_signature(image, regions)
    moved = ImageChops.offset(image, 0, 20)
    assert not views_match(view(image, signature), view(moved, masked_signature(moved, signature['boxes'])))


@pytest.mark.parametrize('field,value', [('title', 'another chat'), ('bounds', [1, 0, 500, 600])])
def test_window_context_stays_exact(field, value):
    image, regions = scene()
    expected = view(image, media_signature(image, regions))
    other = deepcopy(expected)
    other[field] = value
    assert not views_match(expected, other)


def test_insufficient_or_clustered_anchors_never_enable_masks():
    image, regions = scene()
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 440, 190, 500), fill=(30, 30, 30))
    assert media_signature(image, regions[:2]) is None
    clustered, _ = scene()
    draw = ImageDraw.Draw(clustered)
    draw.rectangle((10, 220, 190, 500), fill=(30, 30, 30))
    cluster_regions = []
    for n, y in enumerate((230, 260, 290)):
        draw.rectangle((20, y, 179, y+22), fill=(55, 55, 55))
        draw.text((30, y+4), 'cluster 100 '+str(n), fill='white')
        cluster_regions.append(TextRegion('cluster', Rectangle(30, y+4, 100, 15), .99))
    assert media_signature(clustered, cluster_regions) is None


def test_ocr_misses_do_not_hide_unread_text_from_resume_verification():
    image, regions = scene()
    signature = media_signature(image, regions[-1:])
    assert signature is not None
    changed = image.copy()
    changed.putpixel((50, 242), (250, 0, 0))
    assert masked_signature(changed, signature['boxes']) != signature
    assert media_signature(image, []) is None
    assert media_signature(image, [TextRegion('caption', Rectangle(50, 70, 30, 20), .99)]) is None


def test_three_bubble_distribution_handles_source_pixel_boundary():
    image, _ = scene()
    tall = Image.new('RGB', (500, 770), (30, 30, 30))
    tall.paste(image.crop((0, 0, 500, 160)), (0, 0))
    draw = ImageDraw.Draw(tall)
    regions = []
    for n, y in enumerate((230, 287, 344)):
        draw.rounded_rectangle((20, y, 179, y+36), radius=8, fill=(55, 55, 55))
        draw.text((30, y+8), 'boundary 100 '+str(n), fill='white')
        regions.append(TextRegion('boundary', Rectangle(30, y+8, 100, 20), .99))
    assert media_signature(tall, regions) is not None


def test_unboxed_timestamp_rows_supply_source_ink_landmarks():
    image, _ = scene()
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 220, 200, 510), fill=(30, 30, 30))
    regions = []
    for text, x, y in [('Monday 12:34', 20, 230), ('Tuesday 16:20', 220, 340),
                       ('Wednesday 08:15', 20, 450)]:
        draw.text((x, y), text, fill='white')
        left, top, right, bottom = draw.textbbox((x, y), text)
        regions.append(TextRegion(text, Rectangle(left, top, right-left, bottom-top), .99))
    assert media_signature(image, regions) is not None


@pytest.mark.parametrize('kind', ['flat_text', 'gray', 'cropped'])
def test_ambiguous_candidates_keep_exact_view(kind):
    image, regions = scene()
    draw = ImageDraw.Draw(image)
    if kind == 'flat_text':
        draw.rectangle((29, 39, 130, 140), fill=(50, 150, 70))
        draw.text((40, 70), 'text 101', fill='black')
    elif kind == 'gray':
        image.paste(image.crop((29, 39, 131, 141)).convert('L').convert('RGB'), (29, 39))
    else:
        photo = image.crop((29, 39, 131, 141))
        draw.rectangle((29, 39, 130, 140), fill=(30, 30, 30))
        image.paste(photo, (-5, 39))
    assert media_signature(image, regions) is None


@pytest.mark.parametrize('boxes', [[], [[0, 0, 500, 600]], [[-1, 20, 40, 40]],
                                 [[480, 20, 40, 40]], [[20, 20, 40, 40]] * 9])
def test_malformed_or_excessive_masks_fail_closed(boxes):
    with pytest.raises(ValueError):
        masked_signature(scene()[0], boxes)


def test_scanner_reuses_frozen_masks_without_extra_ocr(desktop_modules, tmp_path):
    from tests.test_p1_scan_boundary import scanner
    first, regions = scene(1)
    second, _ = scene(2)
    session = ScanSession.create(tmp_path, {})
    scan = scanner(desktop_modules, session, first)
    scan.set_override_chat_area(Rectangle(0, 0, 500, 600))
    session.state['view'] = scan._view_for_image(first, regions)
    assert session.state['view'].get('stable_media')
    scan.capture_current_view.return_value = second
    session.validate_view(scan._current_view())
    scan.ocr.detect_and_process_regions.assert_not_called()
