"""Level crop preprocessing and whole-number parsing shared by the OCR worker and evaluator."""

import re

from PIL import Image, ImageChops, ImageOps
from .parsing import MAX_LEVEL

VARIANTS = ('rgb2', 'rgb4', 'neutral4')
# Letters a badge digit is read as. No B: a blurred 6 and an 8 both look like one.
LOOKALIKES = str.maketrans({'S': '5', 's': '5', 'O': '0', 'o': '0', 'D': '0', 'I': '1', 'l': '1', ' ': None})


def preprocess(image, variant):
    if variant not in VARIANTS:
        raise ValueError('Only the three predeclared variants are supported')
    image = image.convert('RGB')
    if variant == 'neutral4':
        red, green, blue = image.split()
        image = ImageOps.invert(ImageChops.darker(ImageChops.darker(red, green), blue)).convert('RGB')
    scale = 2 if variant == 'rgb2' else 4
    return image.resize((image.width*scale, image.height*scale), Image.Resampling.BICUBIC)


def numeric_level(text):
    """Whole ASCII numeral, no internal space joining, prefixes, S->5 or zero repair: the worker's digits_only looks again instead."""
    if not isinstance(text, str) or not re.fullmatch(r'[1-9][0-9]{0,2}', text.strip()):
        return None
    level = int(text.strip())
    return level if 1 <= level <= MAX_LEVEL else None


def same_digits(letters, digits):
    """Whether a read with letters in it ('S7') spells the level a digits-only second look found ('57')."""
    return isinstance(letters, str) and numeric_level(digits) is not None and letters != digits and letters.translate(LOOKALIKES) == digits
