"""Real EXP digits and level badges, cut out exactly as the server cuts them, through the server's readers.

The only footage in Git: 51 small crops of digits, with no names, faces or chat. They test reading, not finding
the status bar, which needs whole frames (test_recorded_streams.py, test_live_capture_regressions.py).
"""
import json
import os
import subprocess
from pathlib import Path

from PIL import Image
import pytest

from exp_tracker.ocr.badge_digits import read_badge
from exp_tracker.ocr.exp_grammar import interpret_exp
from exp_tracker.ocr.hud_locator import level_reading
from exp_tracker.ocr.recognition import configure_tesseract

ROOT = Path(__file__).resolve().parents[1]
CROPS = ROOT / 'tests/data/digit-crops'
OCR = ROOT / 'private/rapidocr/.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
LABELS = json.loads((CROPS / 'labels.json').read_text(encoding='utf-8'))


def crop(item):
    with Image.open(CROPS / item['file']) as image:return image.convert('RGB')


@pytest.fixture(scope='module')
def reader():
    if not OCR.is_file():pytest.skip('OCR environment absent (msxp install)')
    from exp_tracker.runtime.capture import ResidentNeural, neural_line
    resident = ResidentNeural()
    def read(image, level=None):
        answer = neural_line(image, OCR, 30, level, experimental_neural_level=level is not None, resident=resident)
        return answer['text'] if level is None else answer['neural_level']
    yield read
    resident.close()


@pytest.mark.parametrize('item', [i for i in LABELS if 'percentage' in i], ids=lambda i: i['file'])
def test_real_exp_digits_are_read_correctly(reader, item):
    parsed = interpret_exp(reader(crop(item)))
    kind, strict = ('percentage', 'strict_percentage_only') if item['exp'] is None else ('full_exp', 'strict_full')
    reading = parsed[strict] or parsed[kind]['proposals'][0]['reading']
    assert float(reading['percentage']) == item['percentage']
    if item['exp'] is not None:assert int(reading['exp']) == item['exp']


@pytest.mark.parametrize('file,six', [('exp-25.png', True), ('exp-26.png', True), ('exp-27.png', True), ('exp-28.png', False)])
def test_a_blurred_6_is_told_from_an_8_by_its_pixels(file, six):
    """Both digits are asked about directly, whatever the reader makes of them today."""
    if not OCR.is_file():pytest.skip('OCR environment absent (msxp install)')
    code = ("import sys;sys.path.insert(0,'src');from PIL import Image;from exp_tracker.ocr.font_check import settle;"
            "crop=Image.open(sys.argv[1]).convert('RGB');print(settle(crop,sys.argv[2])[0],settle(crop,'1,234[4.81%]'),"
            "settle(Image.new('RGB',crop.size),sys.argv[2])[0])")
    read = next(f"[{i['percentage']:.2f}%]" for i in LABELS if i['file'] == file).replace('6', '8')
    result = subprocess.run([str(OCR), '-c', code, str(CROPS / file), read], cwd=ROOT, capture_output=True, text=True, check=True)
    settled, with_exp, black = result.stdout.split()
    assert settled == (read.replace('4.8', '4.6') if six else read) and with_exp == 'None'
    assert black in ('None', read)  # Nothing to see: never turned into a 6.


def test_a_5_read_as_8_is_skipped_not_turned_into_a_6():
    if not OCR.is_file():pytest.skip('OCR environment absent (msxp install)')
    code = ("import sys;sys.path.insert(0,'src');from PIL import Image;from exp_tracker.ocr.font_check import settle;"
            "print(settle(Image.open(sys.argv[1]).convert('RGB'),'[57.88%]'))")
    result = subprocess.run([str(OCR), '-c', code, str(CROPS / 'exp-21.png')], cwd=ROOT, capture_output=True, text=True, check=True)
    assert result.stdout.startswith('(None,')  # The crop shows [57.85%].


@pytest.mark.parametrize('file,one', [('exp-29.png', False), ('exp-30.png', False), ('exp-31.png', True)])
def test_a_bracket_read_as_1_is_told_from_a_real_1_by_its_pixels(file, one):
    if not OCR.is_file():pytest.skip('OCR environment absent (msxp install)')
    code = ("import sys;sys.path.insert(0,'src');from PIL import Image;from exp_tracker.ocr.font_check import settle_bracket as settle;"
            "crop=Image.open(sys.argv[1]).convert('RGB');black=Image.new('RGB',crop.size);tail=sys.argv[2];"
            "print(settle(crop,'1'+tail)[0],settle(crop,'[1'+tail)[0],settle(crop,'['+tail),settle(black,'1'+tail)[0],settle(black,'[1'+tail)[0])")
    tail = next(f"{i['percentage'] % 10:.2f}%]" for i in LABELS if i['file'] == file)
    result = subprocess.run([str(OCR), '-c', code, str(CROPS / file), tail], cwd=ROOT, capture_output=True, text=True, check=True)
    settled = ('[1' if one else '[') + tail
    assert result.stdout.split() == [settled, settled, 'None', 'None', '[1' + tail]  # Nothing to see: no guess.


@pytest.mark.parametrize('item', [i for i in LABELS if 'level' in i], ids=lambda i: i['file'])
def test_real_level_badges_are_read_correctly(item):
    configure_tesseract()  # Used only when the badge digit model is unsure.
    assert level_reading(crop(item))[0] == item['level']


@pytest.mark.parametrize('file,level', [('level-19.png', 93), ('level-20.png', 87)])
def test_blurry_9_and_8_badges_need_no_tesseract(file, level):
    """The digit model was unsure of both, and Tesseract then read the 93 as 33."""
    assert read_badge(crop(dict(file=file)))[0] == level


@pytest.mark.parametrize('item', [i for i in LABELS if 'level' in i], ids=lambda i: i['file'])
def test_the_second_level_reader_is_right_or_unsure(reader, item):
    """It must back the badge reader up: a level-up waits until both agree. Badges 17 and 18 read as 'S7'."""
    answer = reader(Image.new('RGB', (100, 20)), crop(item))
    assert answer['level'] in (item['level'], None) or answer['score'] < .9
    if item['file'] in ('level-17.png', 'level-18.png'):
        assert answer['level'] == 57 and answer['letters_read'] == 'S7' and answer['score'] >= .9
