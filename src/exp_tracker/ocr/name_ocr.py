"""HUD-relative name/job crops and conservative character-name parsing."""
import math
import re
from PIL import Image, ImageChops, ImageOps
from .ocr_protocol import EXP_SIZE

def name_text(text):
    """Conservative diagnostic syntax: the game allows 4-12 characters (checked in game)."""
    text = text.strip() if isinstance(text, str) else ''
    # shortcut: Latin/digit names only; expand after labeled non-Latin footage exists.
    return text if re.fullmatch(r'[A-Za-z0-9]{4,12}', text) else None


def checked_box(box, size):
    if (len(box) != 4 or any(type(v) is not int for v in box)
            or not 0 <= box[0] < box[2] <= size[0]
            or not 0 <= box[1] < box[3] <= size[1]):
        raise ValueError('Region must be nonempty integer pixels inside the image')
    if box[2] - box[0] > EXP_SIZE[0] or box[3] - box[1] > EXP_SIZE[1]:
        raise ValueError('Name region exceeds the existing OCR crop limit')
    return list(box)


def name_region(layout, size):
    """Extract from an ALREADY located HUD; performs no localization or OCR."""
    hp, step = layout['anchors']['hp'], layout['anchor_step']
    # shortcut: name beneath job in the Classic status panel; other UI needs a manual region.
    box = [round(hp['x'] - 1.28 * step), round(hp['y'] + .10 * step),
           round(hp['x'] - .06 * step), round(hp['y'] + .265 * step)]
    # Keep at least about two thirds of the name crop; exact OCR matching still establishes identity.
    if size[1] < box[3] <= size[1] + max(2, round(.06 * step)):
        box[3] = size[1]
    return dict(box=checked_box(box, size), ownership='status_panel_candidate',
                anchors=layout['anchors'], anchor_step=step)


def job_region(layout, size):
    """The job line directly above the name; same left and right edges."""
    hp, step = layout['anchors']['hp'], layout['anchor_step']
    name = name_region(layout, size)['box']
    return checked_box([name[0], round(hp['y'] - .065 * step), name[2], round(hp['y'] + .10 * step)], size)


def second_look(crop):
    """The name crop without its right panel edge, with background margin all round.
    It reads touching glyphs ("yv" read as "w") that the plain crop misses, but it also
    misreads some names the plain crop gets right. A different spelling needs corroboration."""
    crop = crop.convert('RGB').crop((0, 0, crop.width - 3, crop.height))
    padded = Image.new('RGB', (crop.width + 12, crop.height + 12), crop.getpixel((0, 0)))
    padded.paste(crop, (6, 6))
    return padded


def untailed_y(crop, text):
    """The status font's lowercase y has a tail below the baseline; v has none. OCR reads a "v" as "y" depending
    on the crop's margins ("CharvN" as "CharyN", live 2026-12-21), so a name whose "y" has no tail is spelled with "v".
    Only native-size crops (a real tail spans 3 rows) with all three tail rows inside the crop; else None."""
    if not isinstance(text, str) or 'y' not in text or crop.height < 24:
        return None
    grey = clean_name_crop(crop, binary=True).convert('L')
    width = grey.width - 3  # The right panel edge is not text.
    ink = [sum(grey.getpixel((x, y)) > 140 for x in range(width)) for y in range(grey.height)]
    # A crop a pixel lower takes in the panel's bottom border: a lit row across the crop, never a letter.
    ink = [0 if count >= .9 * width else count for count in ink]
    if not max(ink):
        return None
    baseline = max(y for y, count in enumerate(ink) if count >= .4 * max(ink))
    if baseline + 3 >= grey.height or any(ink[baseline + 1:baseline + 4]):
        return None
    return text.replace('y', 'v')


# "xx" in the status font at 1080p: the two letters touch at the top and bottom of the middle.
TOUCHING_XX = [int(row.translate(str.maketrans('.#', '01')), 2) for row in (
    '##....####....##', '##...######...##', '..##.##..##.##..', '..##.##..##.##..', '...####..####...', '...###....###...',
    '..##.##..##.##..', '..##.##..##.##..', '.##..######..##.', '##....####....##')]
XX_MISSES = 32  # Of 160 pixels; real pairs missed 22 at most, 84 other 1080p crops 42 or more.


def part_touching_xx(crop, text):
    """(crop with a gap inside each touching "xx", how many), or None. OCR reads such a pair as ")x(" or ")o(".
    Only a read with a bracket, which no name can contain, is worth the search."""
    # shortcut: 1080p status text only; draw the pair at other sizes once a smaller HUD needs it.
    if not isinstance(text, str) or not re.search('[()]', text) or crop.height < 24:
        return None
    grey = crop.convert('L').point(lambda p: 255 if p > 125 else 0)
    rows = [int(''.join('1' if grey.getpixel((x, y)) else '0' for x in range(grey.width)), 2) for y in range(grey.height)]
    cuts = []  # (misses, middle column), one per pair
    for x in range(grey.width - 15):
        shift = grey.width - 16 - x
        misses = min(sum(((row >> shift & 0xffff) ^ drawn).bit_count() for row, drawn in zip(rows[y:], TOUCHING_XX))
                     for y in range(grey.height - len(TOUCHING_XX) + 1))
        if misses > XX_MISSES:
            continue
        if cuts and x + 8 - cuts[-1][1] < 8:
            cuts[-1] = min(cuts[-1], (misses, x + 8))
        else:
            cuts.append((misses, x + 8))
    if not cuts:
        return None
    crop = crop.convert('RGB')
    parted = Image.new('RGB', (crop.width + 2 * len(cuts), crop.height), crop.getpixel((0, min(3, crop.height - 1))))
    for i, (left, right) in enumerate(zip([0, *(x for _, x in cuts)], [*(x for _, x in cuts), crop.width])):
        parted.paste(crop.crop((left, 0, right, crop.height)), (left + 2 * i, 0))
    return parted, len(cuts)


def clean_name_crop(crop, *, binary=None):
    """Remove job remnants and separate blurred small glyphs at the original scale.
    binary=None thresholds only small crops; True or False forces the choice."""
    crop = crop.convert('RGB')
    band = max(1, round(crop.height * .08))
    crop.paste(crop.getpixel((0, min(3, crop.height - 1))), (0, 0, crop.width, band))
    # Small status text loses touching strokes to compression; larger text needs its antialiasing.
    if binary or binary is None and crop.height < 24:
        crop = crop.convert('L').point(lambda p: 255 if p > 140 else 0).convert('RGB')
    return crop
