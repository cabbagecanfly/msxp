"""Does a frame show the Classic status bar at all? Judged by its look, before any OCR (docs/hud-spotter.md).

Matches a tiny picture of the bar's fixed parts at every plausible size. It never supplies a place, level or EXP:
"no bar" only skips a full search. The matching runs in the resident neural worker, whose environment has OpenCV.
"""
from functools import cache
import json
import math
from pathlib import Path
import struct
import time

from PIL import Image

from exp_tracker.ocr.ocr_protocol import MAX_REQUEST

PATTERN = Path(__file__).parents[1] / 'data' / 'hud-pattern.png'
MAGIC = b'LOOK'  # As a crop length this exceeds the crop limit, so it cannot start an OCR request.
HEIGHT = 393     # The smallest bars (44 px HP-to-MP step at 720p) then span the 24 px of the pattern's step.
SEEN = .7        # Checked frames: real bars scored .76 and up, frames without one .65 and down.
COVERED = .45    # HP gauge score: a webcam over it gave .45 and down, bars the search can read .38 and up (hence FAILED_*).
FAILED_SEARCHES, FAILED_SECONDS = 3, 120  # A covered bar is skipped only after full searches kept failing this long.
FULL_SEARCH_SECONDS = 600  # An ordinary full search still runs this often, in case a bar goes unrecognised.

# The bar's parts, in HP-to-MP steps from the HP label: level tile, gauges, CASH SHOP, MENU/SHORT CUT, icons.
# Their label rows are left out because banners cover them.
PARTS = ((-1.98,.04,-1.25,.27),(-.05,.07,3.12,.27),(3.25,.03,3.95,.27),(3.95,-.05,5.35,.27),(3.66,-.33,5.35,-.08))
HP = (-.05,.07,.97,.27)  # The HP gauge, without which the full search finds no bar.
LEFT, TOP = 2.2, .5  # The HP label's place in the pattern.
FINE, COARSE = 24, 8
RATIO = 1.07
STEPS = tuple(44*RATIO**i for i in range(20))  # 44..159 px at 720p.
KEEP = 8  # Coarse finds checked again at full pattern size.


@cache
def patterns(scale):
    import cv2
    image = cv2.cvtColor(cv2.imread(str(PATTERN)),cv2.COLOR_BGR2RGB)
    if scale != FINE:
        image = cv2.resize(image,None,fx=scale/FINE,fy=scale/FINE,interpolation=cv2.INTER_AREA)
    parts = []
    for a,b,c,d in (*PARTS,HP):
        x0,y0,x1,y1 = (round(v*scale) for v in (LEFT+a,TOP+b,LEFT+c,TOP+d))
        parts.append((image[y0:y1,x0:x1],x0,y0))
    return parts


def match(image, scale):
    """Per position, the mean score of the two best matching parts: overlays may cover the others."""
    import cv2
    import numpy as np
    maps = []
    for part,x,y in patterns(scale)[:-1]:
        if image.shape[0] <= part.shape[0]+y or image.shape[1] <= part.shape[1]+x:return None
        maps.append(cv2.dilate(cv2.matchTemplate(image,part,cv2.TM_CCOEFF_NORMED),np.ones((3,3),np.uint8))[y:,x:])
    height,width = (min(m.shape[i] for m in maps) for i in (0,1))
    best = second = np.full((height,width),-1,np.float32)
    for m in maps:
        m = m[:height,:width]
        second = np.maximum(second,np.minimum(best,m))
        best = np.maximum(best,m)
    return (best+second)/2


def look(image):
    """(best score, HP gauge score there), -1..1, over every place and size in an RGB array: a coarse pass, then its best
    finds in detail."""
    import cv2
    zoom = 720/image.shape[0]
    base = cv2.resize(image,None,fx=zoom*COARSE/44,fy=zoom*COARSE/44,interpolation=cv2.INTER_AREA)
    side = round(LEFT*COARSE)  # The bar may start at any edge, or lie partly beyond it.
    finds = []
    for step in STEPS:
        shrink = 44/step
        small = base if step == 44 else cv2.resize(base,None,fx=shrink,fy=shrink,interpolation=cv2.INTER_AREA)
        scores = match(cv2.copyMakeBorder(small,COARSE,COARSE,side,side,cv2.BORDER_CONSTANT),COARSE)
        if scores is not None:
            _,score,_,(x,y) = cv2.minMaxLoc(scores)
            finds.append((score,step,(x-side)*step/COARSE/zoom,(y-COARSE)*step/COARSE/zoom))
    result = hp = -1.
    for _,step,x,y in sorted(finds,reverse=True)[:KEEP]:
        for size in (step/RATIO**.5,step,step*RATIO**.5):
            unit = size/zoom  # This size's step in the image's own pixels.
            x0,y0,x1,y1 = (round(v) for v in (x-.35*unit,y-.35*unit,x+8*unit,y+1.3*unit))
            crop = image[max(0,y0):max(0,y1),max(0,x0):max(0,x1)]
            if not crop.size:continue
            crop = cv2.copyMakeBorder(crop,max(0,-y0),max(0,y1-image.shape[0]),max(0,-x0),max(0,x1-image.shape[1]),cv2.BORDER_CONSTANT)
            crop = cv2.resize(crop,None,fx=FINE/unit,fy=FINE/unit,interpolation=cv2.INTER_AREA)
            scores = match(crop,FINE)
            if scores is not None and scores.max() > result:
                _,result,_,(i,j) = cv2.minMaxLoc(scores)
                part,left,top = patterns(FINE)[-1]
                here = cv2.matchTemplate(crop,part,cv2.TM_CCOEFF_NORMED)
                hp = float(here[max(0,j+top-1):j+top+2,max(0,i+left-1):i+left+2].max())
    return result,hp


def request(image):
    """A small copy as raw pixels, or None for a shape too wide to send."""
    small = image.convert('RGB').resize((max(1,round(image.width*HEIGHT/image.height)),HEIGHT),Image.Resampling.BOX)
    payload = MAGIC+struct.pack('!HH',*small.size)+small.tobytes()
    return payload if len(payload) <= MAX_REQUEST else None


def answer(payload):
    """The worker's side of request()."""
    import cv2
    import numpy as np
    cv2.setNumThreads(1)
    width,height = struct.unpack('!HH',payload[4:8])
    if not width or height != HEIGHT or len(payload) != 8+width*height*3:raise ValueError('Invalid frame copy')
    score,hp = look(np.frombuffer(payload,np.uint8,offset=8).reshape(height,width,3))
    return dict(score=score,hp=hp)


def ask(image, resident, command, timeout):
    """(score, HP gauge score), or None when the worker cannot say; the caller then searches as usual."""
    try:
        payload = request(image)
        if not payload:return None
        reply = json.loads(resident(command,payload,timeout))
        scores = reply['score'],reply['hp']
        return scores if all(type(s) is float and math.isfinite(s) for s in scores) else None
    except (OSError,RuntimeError,ValueError,KeyError,TypeError):return None


class SpottedSearch:
    """Per channel: skip the full search of frames without the bar, or with its HP gauge covered while searches keep failing."""

    def __init__(self, *, clock=time.monotonic):
        self.clock,self.searched_at,self.trusted,self.info = clock,None,True,None
        self.failed,self.failing_since = 0,None  # Full searches in a row that found nothing though the bar was seen.

    def __call__(self, image, full, score):
        """full(image) is the ordinary search, score(image) is ask(). self.info describes this call's look."""
        now = self.clock();self.info = None
        if self.trusted:
            value,hp = score(image) or (None,None)
            self.info = dict(score=round(value,3) if value is not None else None,hp=round(hp,3) if hp is not None else None,
                             seconds=round(self.clock()-now,4),skipped=False)
            due = self.searched_at is None or now-self.searched_at >= FULL_SEARCH_SECONDS
            covered = hp is not None and hp < COVERED and self.failed >= FAILED_SEARCHES and now-self.failing_since >= FAILED_SECONDS
            if value is not None and (value < SEEN or covered) and not due:
                self.info['skipped'] = True
                return []
        self.searched_at = now
        found = full(image)
        if found or not self.info or (self.info['score'] or 0) < SEEN:self.failed = 0
        else:
            if not self.failed:self.failing_since = now
            self.failed += 1
        if found and self.info and self.info['score'] is not None and self.info['score'] < SEEN:
            self.trusted = False  # This stream's bar looks unlike the pattern: search as before until restart.
            self.info['missed'] = True
        return found
