"""Settle a 6 the neural reader took for an 8, or a [ it took for a 1, by drawing both in the game's own font over the crop.

Compression can close the gap in a small 6, and from 1,000,000 EXP the game hides the number that would expose it.
Runs in the OCR environment (numpy); docs/720p-hud-label-recovery.md has the measurements.
"""
import re

import numpy as np

# The HUD's EXP font in game pixels, as in web/local/glyphs.js; every digit is 6 wide with its gap, '.' 4 and '%' 7.
FONT = {'0': '01110/10001/10001/10001/10001/10001/01110', '1': '00100/01100/00100/00100/00100/00100/00100',
        '2': '01110/10001/00001/00010/00100/01000/11111', '3': '01110/10001/00001/00110/00001/10001/01110',
        '4': '00010/00110/01010/10010/11111/00010/00010', '5': '11111/10000/10000/01110/00001/10001/01110',
        '6': '01110/10001/10000/11110/10001/10001/01110', '7': '11111/00001/00001/00001/00010/00100/00100',
        '8': '01110/10001/10001/01110/10001/10001/01110', '9': '01110/10001/10001/01111/00001/10001/01110',
        '.': '000/000/000/000/000/000/010', '%': '0100001/1010010/0100100/0001000/0010010/0100101/1000010'}
FONT = {c: np.array([[*map(int, row + '0')] for row in rows.split('/')], float) for c, rows in FONT.items()}
BRACKET = np.array([[.7 * int(c) for c in row] for row in ('1100', '1000', '1000', '1000', '1000', '1000', '1100')])  # Green, so darker.
MIN_FIT = .6  # Below this neither drawing explains the crop: broken video or a covered number.
UNSURE = .008  # On 19 streams every real 8 scored -.016 or lower, and all but one of 346 real 6s .0085 or higher.

UNSURE_BRACKET = .2  # Real [5.02%] scored about .45 and real [1D.DD%] -.4 or lower; only broken frames came between.


def kernel(pixels, cells, start, scale, blur):
    """How much of each font cell lands on each crop pixel."""
    at = (np.arange(pixels) + .5 - start) / scale
    return np.diff(np.tanh(.85 * (np.arange(cells + 1) - at[:, None]) / blur), axis=1) / 2


def window(size, start, length):
    return slice(max(0, int(start - 1)), min(size, int(start + length + 1)))


def locate(gray, drawn, scale, first=5):
    """The drawing's best place, to half a font pixel. The number starts 5 to 13 font pixels into the crop, its bracket 4 sooner."""
    height, width = gray.shape
    best = -1, 0, 0
    rows = [(y, window(height, y, 7 * scale), kernel(height, 7, y, scale, .5)) for y in np.arange(1, height - 7 * scale + .5, scale / 2)]
    for x in np.arange(first * scale, min((first + 8) * scale, width - drawn.shape[1] * scale) + .01, scale / 2):
        columns = window(width, x, drawn.shape[1] * scale)
        line = drawn @ kernel(width, drawn.shape[1], x, scale, .5)[columns].T
        for y, band, weights in rows:
            a, b = weights[band] @ line, gray[band, columns]
            a, b = a - a.mean(), b - b.mean()
            best = max(best, ((a * b).sum() / ((a * a).sum() * (b * b).sum() + 1e-9) ** .5, x, y))
    return best[1:]


def fit(gray, drawn, scale, x, y):
    """R squared of the crop explained by the drawing, its halo and a vertical shade."""
    height, width = gray.shape
    band, columns = window(height, y, 7 * scale), window(width, x, drawn.shape[1] * scale)
    pixels = gray[band, columns]
    sharp, soft = (kernel(height, 7, y, scale, blur)[band] @ drawn @ kernel(width, drawn.shape[1], x, scale, blur)[columns].T
                   for blur in (.42, 1.1))
    shade = np.repeat(np.arange(pixels.shape[0], dtype=float), pixels.shape[1])
    basis = np.stack([sharp.ravel(), soft.ravel(), np.ones(pixels.size), shade], 1)
    values = pixels.ravel()
    left = values - basis @ np.linalg.solve(basis.T @ basis + 1e-6 * np.eye(4), basis.T @ values)
    return 1 - left @ left / (((values - values.mean()) ** 2).sum() + 1e-9)


def draw(text):
    return np.hstack([FONT[c] for c in text])


def best_fit(gray, drawn, scale, x, y):
    return max(fit(gray, drawn, scale, x + a * scale, y + b * scale) for a in (-.25, 0, .25) for b in (-.25, 0, .25))


def prepare(crop):
    """(gray pixels, size of a font pixel), or None on a tiny HUD, which has its own checks (bar_checked, checked_tiny_reading)."""
    scale = (crop.width - 4.5) / 94.4  # The crop is .86 HP-to-MP steps wide plus its margins; a step is 109.7 font pixels.
    return None if crop.width < 82 or crop.height < 7 * scale + 2 else (np.asarray(crop.convert('L'), float), scale)


def settle_bracket(crop, text):
    """(text, receipt) for '15.02%1', which can be [5.02%] with its bracket read as a 1 or [15.02%] without it, else None.

    The text comes back as '[5.02%1' or '[15.02%1' by the better drawing. When neither clearly wins it is None, or
    unchanged if its bracket was read too ('[15.02%]' can also be [5.02%], rarely).
    """
    match = re.fullmatch(r'\[?1([0-9]\.[0-9]{2}%)([\])1Il|]?)', text or '')
    ready = prepare(crop) if match else None
    if not ready:
        return None
    (gray, scale), scores = ready, []
    for number in (match[1], '1' + match[1]):
        drawn = np.hstack([BRACKET, draw(number)])
        scores.append(best_fit(gray, drawn, scale, *locate(gray, drawn, scale, first=1)))
    margin = scores[0] - scores[1]
    clear = max(scores) >= MIN_FIT and abs(margin) >= UNSURE_BRACKET
    settled = ('[' if margin > 0 else '[1') + match[1] + match[2] if clear else text if text[0] == '[' else None
    return settled, dict(original=text, margin=round(float(margin), 4), fit=round(float(max(scores)), 3))


def settle(crop, text):
    """(text, receipt) for a percentage without an EXP number that shows an 8, else None.

    The text comes back with a 6 where the drawn 6 clearly fits better, unchanged where the 8 does, and None when
    neither clearly wins on a readable crop, or a 5 beats both.
    """
    match = re.fullmatch(r'([\[(1])([0-9]{1,2}\.[0-9]{2}%)([\])1Il|]?)', text or '')
    if not match or '8' not in match[2]:
        return None
    ready = prepare(crop)
    if not ready:
        return None
    (gray, scale), number, digits = ready, match[2], []
    x, y = locate(gray, draw(number), scale)
    for i in [i for i, c in enumerate(number) if c == '8']:
        best = {digit: best_fit(gray, draw(number[:i] + digit + number[i + 1:]), scale, x, y) for digit in '568'}
        margin, quality = best['6'] - best['8'], max(best.values())
        digits.append(dict(index=i, margin=round(float(margin), 4), fit=round(float(quality), 3)))
        if quality < MIN_FIT:
            continue
        if abs(margin) < UNSURE or best['5'] == quality:  # A 5 looks more like a 6 than an 8.
            return None, dict(original=text, digits=digits)
        if margin > 0:
            number = number[:i] + '6' + number[i + 1:]
    return match[1] + number + match[3], dict(original=text, digits=digits)
