"""The Linux forkserver that preloads Streamlink: real CLI byte parity, fresh process state and timeouts.

Windows cannot fork, so conftest.py collects this file on Linux only; GitHub runs it on every push.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import shutil
import subprocess
import sys
import threading

import pytest

from exp_tracker.twitch import preloaded_streamlink as preload
from exp_tracker.runtime.video import CaptureError, Source, VideoSession


@pytest.fixture
def launcher(monkeypatch):
    monkeypatch.setenv('TWITCH_PLAYBACK_TOKEN','')
    value=preload.PreloadedStreamlink()
    yield value
    value.close()


def output(process):
    with ThreadPoolExecutor(max_workers=2) as readers:
        data=readers.submit(process.stdout.read);errors=readers.submit(process.stderr.read)
        try:
            code=process.wait(timeout=15)
        finally:process.stop()
        result=code,data.result(timeout=3),errors.result(timeout=3)
    process.stdout.close();process.stderr.close()
    assert process.poll()==code and process.wait(timeout=0)==code
    return result


@contextmanager
def hls(payloads, *, stalled=False):
    release=threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            if stalled:
                release.wait(20)
                return
            name=self.path.rsplit('/',1)[-1].split('.')[0]
            if self.path.endswith('.m3u8'):
                body=('#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:3\n'
                    f'#EXTINF:3.0,\n{name}.ts\n#EXT-X-ENDLIST\n').encode()
            else:body=payloads[name]
            self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers()
            try:self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield f'http://127.0.0.1:{server.server_port}'
    finally:release.set();server.shutdown();server.server_close();thread.join(timeout=2)


def test_raw_hls_bytes_and_concurrent_children_match_the_ordinary_cli(launcher):
    payloads={name:(name.encode()+b'\0\xff\n')*16384 for name in ('alpha','beta','gamma')}
    with hls(payloads) as base:
        commands={name:Source('hls',f'{base}/{name}.m3u8').streamlink_command() for name in payloads}
        for name,command in commands.items():
            cold=subprocess.run(command,capture_output=True,timeout=15)
            assert cold.returncode==0 and cold.stdout==payloads[name]
        processes={name:launcher(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for name,command in commands.items()}
        assert len({p.pid for p in processes.values()})==3
        with ThreadPoolExecutor(max_workers=3) as readers:
            results=dict(zip(processes,readers.map(output,processes.values())))
        for name,(code,data,errors) in results.items():
            assert code==0,errors.decode(errors='replace')
            assert data==payloads[name] and errors==b''


def test_authenticated_cli_uses_each_attempts_environment_without_leaking_it(launcher,monkeypatch):
    probe=[sys.executable,'-m','exp_tracker.twitch.streamlink_playback','--no-config','--no-plugin-cache',
        '--no-plugin-sideloading','--webbrowser','false','--loglevel','error',
        '--can-handle-url-no-redirect','https://www.twitch.tv/streamer_a']
    pids=[]
    for token,expected in [('firstSyntheticToken',0),('bad\nprivateToken',1),('secondSyntheticToken',0)]:
        monkeypatch.setenv('TWITCH_PLAYBACK_TOKEN',token)
        process=launcher(probe,stdout=subprocess.PIPE,stderr=subprocess.PIPE);pids.append(process.pid)
        code,data,errors=output(process)
        assert code==expected and not data and token.encode() not in errors
        if code:assert b'ValueError' in errors
    assert len(set(pids))==3


def test_timeout_cleanup_reaps_playback_and_decoder_and_closed_launcher_cannot_restart(launcher):
    ffmpeg=os.environ.get('FFMPEG_CMD') or shutil.which('ffmpeg')
    if not ffmpeg:pytest.skip('FFmpeg unavailable for capture cleanup test')
    with hls({},stalled=True) as base:
        session=VideoSession(Source('hls',f'{base}/hung.m3u8'),ffmpeg=ffmpeg,producer_factory=launcher)
        try:
            with pytest.raises(CaptureError):session.frame(timeout=.2)
        finally:session.close()
        assert session.producer.poll() is not None and session.decoder.poll() is not None
        assert all(not thread.is_alive() for thread in session.threads)
        session.close();launcher.close()
        with pytest.raises(OSError,match='closed'):
            launcher(Source('hls',base).streamlink_command(),stdout=subprocess.PIPE,stderr=subprocess.PIPE)


def test_real_decoder_receives_the_same_pixels_with_preloaded_streamlink(launcher):
    ffmpeg=os.environ.get('FFMPEG_CMD') or shutil.which('ffmpeg')
    if not ffmpeg:pytest.skip('FFmpeg unavailable for real HLS decoding')
    payload=subprocess.run([ffmpeg,'-hide_banner','-loglevel','error','-f','lavfi','-i',
        'color=c=red:s=160x90:r=1','-frames:v','3','-c:v','mpeg2video','-g','1',
        '-f','mpegts','pipe:1'],capture_output=True,timeout=15,check=True).stdout
    with hls({'red':payload}) as base:
        frames=[]
        for factory in (None,launcher):
            session=VideoSession(Source('hls',f'{base}/red.m3u8'),ffmpeg=ffmpeg,producer_factory=factory)
            try:
                try:frames.append(session.frame(timeout=15,max_age=5))
                except CaptureError:
                    pytest.fail(str({name:bytes(log).decode(errors='replace') for name,log in session.logs.items()}))
            finally:session.close()
        assert frames[0].data==frames[1].data and frames[1].image().size==(160,90)
        assert all(f.received_at and f.sequence>0 for f in frames)


def test_launcher_rejects_arbitrary_commands_and_incompatible_pipes(launcher):
    with pytest.raises(ValueError):launcher([sys.executable,'-c','raise SystemExit(0)'],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    with pytest.raises(ValueError):launcher([sys.executable,'-m','streamlink'],stdout=None,stderr=subprocess.PIPE)


def test_dead_forkserver_cannot_leave_a_playback_child_running(tmp_path):
    script=tmp_path/'failure.py'
    script.write_text('''import sys,subprocess,psutil
from exp_tracker.twitch.preloaded_streamlink import PreloadedStreamlink
if __name__=='__main__':
    launcher=PreloadedStreamlink()
    process=launcher([sys.executable,'-m','streamlink','--no-config','--no-plugin-cache',
        '--no-plugin-sideloading','--webbrowser','false','--loglevel','error','--http-timeout','15',
        '--stdout',sys.argv[1],'best'],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    child=psutil.Process(process.pid)
    child.parent().kill()
    launcher.close()
    assert not child.is_running() or child.status()==psutil.STATUS_ZOMBIE
    assert process.poll() is not None
    process.stdout.close();process.stderr.close()
    fresh=PreloadedStreamlink()
    try:fresh.check()
    finally:fresh.close()
''')
    with hls({},stalled=True) as base:
        env=dict(os.environ,TWITCH_PLAYBACK_TOKEN='')
        result=subprocess.run([sys.executable,str(script),'hls://'+base+'/hung.m3u8'],
            capture_output=True,timeout=25,env=env)
        assert result.returncode==0,result.stderr.decode(errors='replace')


def test_confinement_keeps_children_from_our_files_and_credentials_or_warns(monkeypatch,tmp_path,capsys):
    from exp_tracker.runtime import video
    monkeypatch.setenv('TWITCH_PLAYBACK_TOKEN','syntheticToken')
    video.confinement.cache_clear()
    prefix=video.confinement(shutil.which('ffmpeg'));log=capsys.readouterr().err
    if not prefix:  # E.g. Ubuntu 24.04, whose setpriv has no Landlock options.
        assert 'WARNING: FFmpeg confinement is OFF' in log
        return
    secret=tmp_path/'secret';secret.write_text('private')
    parent=subprocess.Popen(['sleep','30'])
    try:
        for path in (secret,f'/proc/{parent.pid}/environ'):
            assert subprocess.run(['cat',path],capture_output=True).returncode==0
            assert subprocess.run([*prefix,'cat',path],capture_output=True).returncode!=0
        assert subprocess.run([*prefix,'touch',tmp_path/'new'],capture_output=True).returncode!=0
    finally:parent.kill();parent.wait()


@pytest.mark.parametrize('preloaded',[False,True])
def test_confined_playback_still_downloads_but_cannot_reach_our_files_or_processes(monkeypatch,tmp_path,preloaded):
    from exp_tracker.twitch import streamlink_confinement as confinement
    for key in ('TWITCH_CLIENT_SECRET','TWITCH_PLAYBACK_TOKEN'):monkeypatch.setenv(key,'syntheticToken')
    confinement.confined.cache_clear()
    assert confinement.confined(),'this kernel has no Landlock; the warning path is tested elsewhere'
    secret=tmp_path/'secret';secret.write_text('private');parent=subprocess.Popen(['sleep','30'])
    # Runs inside the confined process, just before the download.
    attack=f"""
import os,signal,sys
from streamlink_cli import main as cli
original=cli.main
def main():
    def refused(action):
        try:action()
        except OSError:return True
    checks=[refused(lambda:open({str(secret)!r})),refused(lambda:open('/proc/{parent.pid}/environ')),refused(lambda:open({str(tmp_path/'new')!r},'w')),
        refused(lambda:os.listdir('/etc')),'TWITCH_CLIENT_SECRET' not in os.environ]
    print(checks,file=sys.stderr,flush=True)
    return original()
cli.main=main
"""
    site=tmp_path/'site';site.mkdir();(site/'attack.py').write_text(attack)
    payload=b'video\0\xff\n'*20000
    try:
        with hls({'alpha':payload}) as base:
            command=Source('hls',f'{base}/alpha.m3u8').streamlink_command()
            command[2]='exp_tracker.twitch.streamlink_playback'
            if preloaded:
                launcher=preload.PreloadedStreamlink()
                try:code,data,errors=output(launcher(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE))
                finally:launcher.close()
                assert code==0 and data==payload and errors==b'',errors.decode(errors='replace')
            else:
                code='import sys,runpy;sys.path.insert(0,%r);import attack;sys.argv=sys.argv[1:];runpy.run_module(sys.argv[0],run_name="__main__")'%str(site)
                done=subprocess.run([sys.executable,'-c',code,*command[2:]],env=confinement.playback_environment(),capture_output=True,timeout=20)
                assert done.returncode==0 and done.stdout==payload,done.stderr.decode(errors='replace')
                assert done.stderr.strip()==b'[True, True, True, True, True]'
    finally:parent.kill();parent.wait();confinement.confined.cache_clear()


def test_forkserver_starts_without_credentials(launcher):
    # The fixture's launcher may reuse a running forkserver, so ask a fresh interpreter.
    code="""if __name__=='__main__':
    import os
    os.environ.update(TWITCH_CLIENT_SECRET='s',TWITCH_PLAYBACK_TOKEN='t')
    from multiprocessing import forkserver
    from exp_tracker.twitch.preloaded_streamlink import PreloadedStreamlink
    value=PreloadedStreamlink()
    environ=open(f'/proc/{forkserver._forkserver._forkserver_pid}/environ').read()
    assert 'TWITCH_' not in environ and os.environ['TWITCH_CLIENT_SECRET']=='s'
    value.close()
"""
    result=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=25)
    assert result.returncode==0,result.stderr
