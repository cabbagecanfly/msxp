"""The look-based status bar check; its reference picture holds only the bar's own shapes, no names or chat."""
from io import BytesIO
from types import SimpleNamespace

from PIL import Image
import pytest

from exp_tracker.msxp import OCR
from exp_tracker.ocr import hud_spotter
from exp_tracker.ocr.hud_locator import CachedLocator
from exp_tracker.runtime import capture
from exp_tracker.runtime.capture_schedule import update_hud_backoff
from exp_tracker.runtime.video import CaptureError, Frame, Source


def search(scores, found, times, hps=None):
    """Runs one SpottedSearch over successive frames; returns it, its answers and how many full searches ran."""
    clock=iter(times);calls=[]
    spotted=hud_spotter.SpottedSearch(clock=lambda:now[0]);now=[0];out=[]
    for score,bar,hp in zip(scores,found,hps or [.9]*len(scores)):
        now[0]=next(clock)
        out.append(spotted(None,lambda image:calls.append(now[0]) or (['bar'] if bar else []),lambda image:score if score is None else (score,hp)))
    return spotted,out,calls


def test_a_frame_without_the_bar_skips_the_full_search_until_one_is_due():
    spotted,out,calls=search([.3]*5,[False]*5,[0,60,599,600,660])
    assert calls==[0,600] and out==[[]]*5 and spotted.trusted
    assert spotted.info['skipped'] and spotted.info['score']==.3


def test_a_seen_bar_or_no_answer_searches_as_before():
    _,out,calls=search([.3,.7,None],[False,True,True],[0,20,40])
    assert calls==[0,20,40] and out==[[],['bar'],['bar']]


def test_a_missed_bar_ends_the_skipping_for_that_stream():
    spotted,out,calls=search([.3,.3,.3,.3],[False,True,True,True],[0,20,600,620])
    assert out==[[],[],['bar'],['bar']] and calls==[0,600,620] and not spotted.trusted


def test_a_covered_bar_is_skipped_only_after_searches_kept_failing():
    # HP covered throughout: three searches over 2 minutes fail first, then only the 10-minute one runs.
    spotted,out,calls=search([.95]*8,[False]*8,[0,20,40,60,120,180,240,720],[.1]*8)
    assert calls==[0,20,40,60,720] and spotted.info['skipped'] is False and spotted.trusted


def test_an_uncovered_bar_is_read_at_once_and_a_readable_one_never_skipped():
    _,out,calls=search([.95]*6,[False]*5+[True],[0,60,120,180,240,300],[.1]*5+[.9])
    assert calls==[0,60,120,300] and out[-1]==['bar']
    _,_,calls=search([.95]*6,[False]*6,[0,60,120,180,240,300],[.9]*6)  # HP in plain view: failures alone never skip.
    assert len(calls)==6
    _,_,calls=search([.95]*7,[False,False,True,False,False,False,False],[0,60,120,180,240,260,280],[.1]*7)
    assert calls==[0,60,120,180,240,260,280]  # A found bar starts the count again.
    _,_,calls=search([.3]*3+[.95],[False]*4,[0,600,1200,1260],[.1]*4)
    assert calls==[0,600,1200,1260]  # Frames without a bar do not count towards it.


def test_worker_trouble_means_no_answer():
    image=Image.new('RGB',(1920,1080))
    def broken(*args):raise CaptureError('neural_timeout')
    for resident in (broken,lambda *a:b'{"text":null}\n',lambda *a:b'{"score":NaN,"hp":0.1}\n',lambda *a:b'{"score":0.5}\n',lambda *a:b'junk\n'):
        assert hud_spotter.ask(image,resident,['worker'],1) is None
    assert hud_spotter.ask(image,lambda *a:b'{"score":0.5,"hp":0.25}\n',['worker'],1)==(.5,.25)
    assert hud_spotter.request(Image.new('RGB',(4000,300))) is None


def test_capture_records_the_look_and_reads_the_bar_as_soon_as_it_shows(monkeypatch,tmp_path):
    from exp_tracker.ocr import hud_layout
    searches=[];scores=iter([(.3,.1),(.3,.1),(.9,.9)])
    def full(self,image):searches.append(1);self.info=dict(path='full',reason='page_fallback',pages=[]);return []
    monkeypatch.setattr(hud_layout.LayoutLocator,'__call__',full)
    monkeypatch.setattr(hud_spotter,'ask',lambda *a:next(scores))
    buffer=BytesIO();Image.new('RGB',(1280,720)).save(buffer,'PNG')
    class Session:
        source_bytes=0
        def __init__(self,*args,**kwargs):pass
        def frame(self,**kwargs):
            import time
            return Frame(buffer.getvalue(),1,time.monotonic(),'2026-10-25T00:00:00+00:00')
        def close(self):pass
    args=SimpleNamespace(timeout=2,max_age=600,ocr_timeout=10,ocr_python='python',save_crops=False,
        output=tmp_path/'capture.jsonl',layout_first_hud=True)
    cache=CachedLocator(300)
    records=[capture.capture_attempt(args,Source('file','unused'),{42:200000},n,session_factory=Session,
        tesseract=lambda *a,**kw:'',resident=lambda *a,**kw:b'',hud_cache=cache) for n in (1,2,3)]
    assert len(searches)==2 and all(r['reasons']==['missing_hud'] and r['localization']['count']==0 for r in records)
    assert [r['hud_layout']['path'] for r in records]==['full','look','full']
    assert [r['hud_layout']['look']['skipped'] for r in records]==[False,True,False]


def test_a_look_is_not_a_full_check_so_a_returning_bar_gets_one_at_once():
    lane=dict(channel='alpha',args=SimpleNamespace(interval=20),options={},hud_missing_since=0,hud_missing_count=9,
              effective_interval=60,full_check_at=0)
    record=lambda path:dict(status='unavailable',reasons=['missing_hud'],localization=dict(count=0),received_at='now',
                            hud_layout=dict(path=path,pages=[]))
    update_hud_backoff(lane,record('look'),300)
    assert lane['full_check_at']==0 and lane['options']['selective_only'] is False and lane['effective_interval']==60
    update_hud_backoff(lane,record('full'),360)
    assert lane['full_check_at']==360 and lane['options']['selective_only'] is True


@pytest.fixture(scope='module')
def worker():
    if not OCR.is_file():pytest.skip('OCR environment not installed (msxp install)')
    resident=capture.ResidentNeural()
    yield lambda image:hud_spotter.ask(image,resident,capture.neural_command(OCR,True),60)
    resident.close()


def frame(step, at, cover=(), stretch=1, size=(1280,720)):
    """A busy generated scene with the reference bar enlarged to this HP-to-MP step."""
    image=Image.effect_noise((40,24),90).resize(size,Image.Resampling.BICUBIC).convert('RGB')
    if step:
        bar=Image.open(hud_spotter.PATTERN).convert('RGB')
        bar=bar.resize((round(bar.width*step*stretch/24),round(bar.height*step/24)),Image.Resampling.BICUBIC)
        for box in cover:bar.paste((120,20,60),tuple(round(v*s) for v,s in zip(box,(*bar.size,*bar.size))))
        image.paste(bar,at)
    return image


def test_the_worker_finds_the_bar_at_any_size_place_and_stretch(worker):
    for step,at in ((60,(300,600)),(102,(0,620)),(102,(400,0)),(150,(60,500))):
        assert worker(frame(step,at))[0]>=hud_spotter.SEEN,(step,at)
    assert worker(frame(76,(200,600),stretch=1/1.4))[0]>=hud_spotter.SEEN  # Drawn thinner: a vertically stretched stream.
    assert worker(frame(102,(100,600),size=(1920,1080)))[0]>=hud_spotter.SEEN


def test_the_worker_finds_a_partly_covered_bar(worker):
    assert worker(frame(102,(200,600),cover=[(0,0,.7,1)]))[0]>=hud_spotter.SEEN  # Only the buttons at the right show.
    assert worker(frame(102,(200,600),cover=[(.7,0,1,1)]))[0]>=hud_spotter.SEEN  # Only the level and gauges show.


def test_the_worker_tells_a_covered_hp_gauge_from_a_visible_one(worker):
    # The level, name and HP behind a webcam, with MP, EXP and the buttons in view.
    score,hp=worker(frame(150,(20,560),cover=[(0,0,.4,1)]))
    assert score>=hud_spotter.SEEN and hp<hud_spotter.COVERED
    assert worker(frame(150,(20,560)))[1]>=hud_spotter.COVERED


def test_the_worker_sees_no_bar_in_other_pictures(worker):
    for image in (frame(0,None),Image.new('RGB',(1280,720)),Image.new('RGB',(1280,720),'white')):
        assert worker(image)[0]<hud_spotter.SEEN
