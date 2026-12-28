"""Synthetic credentials only; Streamlink checks here never open a stream."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from exp_tracker.twitch import streamlink_playback as playback, twitch_auth
from exp_tracker.runtime.video import Source


REAL_CHECK = playback.check_first_playable
REAL_PREFER = playback.prefer_original


@pytest.fixture(autouse=True)
def private_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(twitch_auth, 'DEFAULT_ENV_FILE', tmp_path / '.env')
    monkeypatch.delenv('TWITCH_PLAYBACK_TOKEN', raising=False)
    monkeypatch.setattr(playback, 'check_first_playable', lambda: None)  # It changes Streamlink for the whole process.
    monkeypatch.setattr(playback, 'prefer_original', lambda: None)


def test_dotenv_token_and_environment_precedence(monkeypatch):
    twitch_auth.DEFAULT_ENV_FILE.write_text('TWITCH_CLIENT_SECRET="unrelated bad value"\nTWITCH_PLAYBACK_TOKEN=fileToken123\n')
    assert playback.playback_token() == 'fileToken123'
    assert Source('twitch', 'example').streamlink_command()[2] == 'exp_tracker.twitch.streamlink_playback'
    assert 'TWITCH_PLAYBACK_TOKEN' not in os.environ
    monkeypatch.setenv('TWITCH_PLAYBACK_TOKEN', 'environmentToken456')
    assert playback.playback_token() == 'environmentToken456'
    monkeypatch.setenv('TWITCH_PLAYBACK_TOKEN', '')
    twitch_auth.DEFAULT_ENV_FILE.write_bytes(b'\xff')
    assert playback.playback_token() == ''
    assert Source('twitch', 'example').streamlink_command()[2] == 'exp_tracker.twitch.streamlink_playback'


@pytest.mark.parametrize('token', ['OAuth secret123', 'secret\nheader', 'abc=def', 'a'*4097])
def test_invalid_token_fails_before_capture_without_exposing_it(token, monkeypatch):
    monkeypatch.setenv('TWITCH_PLAYBACK_TOKEN', token)
    with pytest.raises(ValueError) as error:
        Source('twitch', 'example').streamlink_command()
    assert token not in str(error.value)
    assert Source('hls', 'https://example.test/live').streamlink_command()[2] == 'streamlink'


@pytest.mark.parametrize('exit_error', [False, True])
def test_token_reaches_streamlink_only_inside_the_process(monkeypatch, exit_error):
    cli = pytest.importorskip('streamlink_cli.main')
    monkeypatch.setenv('TWITCH_PLAYBACK_TOKEN', 'syntheticToken123')
    original = ['streamlink', '--no-config', '--loglevel', 'error']
    monkeypatch.setattr(sys, 'argv', original)
    seen = []
    def run():
        seen.append(sys.argv)
        if exit_error:raise SystemExit(7)
        return 0
    monkeypatch.setattr(cli, 'main', run)
    if exit_error:
        with pytest.raises(SystemExit, match='7'):playback.main()
    else:
        assert playback.main() == 0
    assert seen == [['streamlink', '--twitch-api-header=Authorization=OAuth syntheticToken123', '--no-config', '--loglevel', 'error']]
    assert sys.argv is original and 'syntheticToken123' not in ' '.join(original)


def test_real_streamlink_accepts_authenticated_command_offline(monkeypatch):
    pytest.importorskip('streamlink_cli.main')
    monkeypatch.setenv('TWITCH_PLAYBACK_TOKEN', 'syntheticToken123')
    command = Source('twitch', 'example').streamlink_command()
    assert 'syntheticToken123' not in ' '.join(command)
    assert '--no-config' in command and '--no-plugin-cache' in command and '--no-plugin-sideloading' in command
    result = subprocess.run([*command[:-2], '--can-handle-url-no-redirect', command[-2]],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert 'syntheticToken123' not in result.stdout + result.stderr


def test_anonymous_launcher_adds_no_header(monkeypatch):
    cli = pytest.importorskip('streamlink_cli.main')
    monkeypatch.setenv('TWITCH_PLAYBACK_TOKEN', '')
    monkeypatch.setattr(cli, 'main', lambda: 1 if 'twitch-api-header' in ' '.join(sys.argv) else 0)
    called = []
    monkeypatch.setattr(playback, 'check_first_playable', lambda: called.append(1))
    monkeypatch.setattr(playback, 'prefer_original', lambda: called.append(2))
    assert playback.main() == 0 and called == [1, 2]


@pytest.mark.parametrize('broken,names,asked', [
    ((), ['9000k', '4000k', '800k'], ['1080p60']),
    (('1080p60',), ['4000k', '800k'], ['1080p60', '720p60']),
    (('1080p60', '720p60', '360p30'), [], ['1080p60', '720p60', '360p30'])])  # Offline: every quality is still asked.
def test_only_the_first_playable_quality_is_asked_for(monkeypatch, broken, names, asked):
    twitch = pytest.importorskip('streamlink.plugins.twitch')
    from requests import Response
    from streamlink import Streamlink
    qualities = [('1080p60', 9000), ('720p60', 4000), ('360p30', 800)]
    master = '#EXTM3U\n' + ''.join(f'#EXT-X-MEDIA:TYPE=VIDEO,GROUP-ID="{n}",NAME="{n}",AUTOSELECT=YES,DEFAULT=YES\n'
        f'#EXT-X-STREAM-INF:BANDWIDTH={rate}000,VIDEO="{n}"\nhttps://example.test/{n}\n' for n, rate in qualities)
    media = '#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:1\n#EXTINF:2.0,\nhttps://example.test/1.ts\n'
    requested = []
    def reply(url, text):
        response = Response();response.url, response._content, response._content_consumed, response.status_code = url, text.encode(), True, 200
        response.encoding = 'utf-8'
        return response
    def fetch(session, url, **kwargs):
        name = url.rsplit('/', 1)[1]
        if name == 'master':return reply(url, master)
        requested.append(name)
        if name in broken:raise OSError('404')
        return reply(url, media)
    monkeypatch.setattr(twitch.TwitchHLSStream, '_fetch_playlist', staticmethod(fetch))
    from streamlink.stream.hls import HLSStream
    monkeypatch.setattr(HLSStream, '_check_streams', HLSStream.__dict__['_check_streams'])  # Restored after the test.
    REAL_CHECK()
    streams = twitch.TwitchHLSStream.parse_variant_playlist(Streamlink(), 'https://example.test/master', check_streams=True)
    assert list(streams) == names and requested == asked


@pytest.mark.parametrize('best,others', [
    ('720p', ['720p30', '480p30', '160p30', 'audio_only']), ('736p', ['720p30', '480p30']), ('480p', ['480p30', '360p30']),
    ('1080p', ['720p30', '480p30']), ('1080p60', ['720p60', '480p30']), ('936p60', ['720p60']), ('1440p60', ['1080p60', '1080p'])])
def test_best_is_the_streamers_original_not_twitchs_copy(monkeypatch, best, others):
    pytest.importorskip('streamlink')
    from streamlink import Streamlink
    from streamlink.plugin.plugin import Plugin
    from streamlink.stream.hls import HLSStream
    monkeypatch.setattr(Plugin, 'stream_weight', Plugin.__dict__['stream_weight'])  # Restored after the test.
    REAL_PREFER()
    class Example(Plugin):
        def _get_streams(self):return {name: HLSStream(self.session, name) for name in [*others, best]}
    streams = Example(Streamlink(), 'https://example.test').streams()
    assert streams['best'] is streams[best] and set(streams) == {*others, best, 'best', 'worst'}


def test_playback_processes_get_only_the_playback_token(monkeypatch):
    from exp_tracker.twitch import streamlink_confinement as confinement
    for key in ('TWITCH_CLIENT_ID', 'TWITCH_CLIENT_SECRET', 'TWITCH_PLAYBACK_TOKEN'):monkeypatch.setenv(key, 'x' + key)
    for on in (False, True):
        monkeypatch.setattr(confinement, 'confined', lambda: on)
        env = confinement.playback_environment()
        assert [k for k in env if k.startswith('TWITCH_')] == ['TWITCH_PLAYBACK_TOKEN']
        assert (confinement.FLAG in env) is on


def test_confinement_that_cannot_work_is_logged_once(monkeypatch, capsys):
    from exp_tracker.twitch import streamlink_confinement as confinement
    monkeypatch.setattr(confinement.sys, 'platform', 'linux')
    monkeypatch.setattr(confinement.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 1, '', 'OSError: Landlock: not supported\n'))
    confinement.confined.cache_clear()
    try:
        assert not confinement.confined() and not confinement.confined()
        log = capsys.readouterr().err
        assert log.count('WARNING: Streamlink confinement is OFF: OSError: Landlock: not supported.') == 1
    finally:confinement.confined.cache_clear()
