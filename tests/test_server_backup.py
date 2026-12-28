import json
import subprocess
import tarfile

import pytest

from exp_tracker import msxp
from exp_tracker.identity.automatic_adoption import marker, snapshot
from exp_tracker.legacy import CAPTURE_APPLICATION
from exp_tracker.storage import server_backup
from exp_tracker.storage.store import Store


def test_server_backup_launches_locally(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(msxp, 'ROOT', tmp_path)
    monkeypatch.setenv('MSXP_SERVER', 'ubuntu@example.org')
    calls = []
    monkeypatch.setattr(server_backup, 'pull', lambda folder, settings: calls.append((folder, settings['MSXP_SERVER'])) or 0)
    assert msxp.main(['server', 'backup', '--help']) == 0
    assert 'Usage: msxp server backup' in capsys.readouterr().out
    assert msxp.main(['server', 'backup']) == 0
    assert calls == [(tmp_path / 'private/backups', 'ubuntu@example.org')]


@pytest.mark.parametrize('failure', [None, 'ssh', 'marker', 'truncated'])
def test_pull_verifies_before_rotating_and_cleans_up(monkeypatch, tmp_path, failure):
    zstd = pytest.importorskip('compression.zstd', exc_type=ImportError)
    directory = tmp_path.resolve() / 'private/backups'
    directory.mkdir(parents=True)
    source = tmp_path / 'source.sqlite3'
    marker(source).write_text(json.dumps(dict(application=CAPTURE_APPLICATION)), encoding='utf-8')
    pair = tmp_path / server_backup.DATABASE
    with Store(source) as db:
        db.add_channel('streamer_a')
        snapshot(source, pair)
        db.add_channel('streamer_b')
    if failure == 'marker':
        marker(pair).write_text('{}', encoding='utf-8')
    old = [directory / f'msxp-vps-2000010{day}T000000.000000Z.tar.zst' for day in (1, 2)]
    legacy = directory / 'live-20000101.sqlite3.zst'
    for file in [*old, legacy]:
        file.write_bytes(b'existing')

    def send(command, *, stdout, check, timeout):
        assert command[:2] == [msxp.ssh_executable(), '-T'] and command[-2] == 'ubuntu@example.org'
        assert 'nice -n 19 ionice -c 3' in command[-1]
        assert check and timeout > 0
        if failure == 'ssh':
            stdout.write(b'interrupted')
            raise subprocess.CalledProcessError(1, command)
        with zstd.ZstdFile(stdout, 'wb', options={zstd.CompressionParameter.checksum_flag: 1}) as out:
            with tarfile.open(fileobj=out, mode='w|') as bundle:
                for file in (pair, marker(pair)):
                    bundle.add(file, arcname=file.name)
        if failure == 'truncated':
            stdout.truncate(stdout.tell() - 1)

    monkeypatch.setattr(server_backup.subprocess, 'run', send)
    settings = dict(MSXP_SERVER='ubuntu@example.org', MSXP_SERVER_DIR='/opt/msxp/app', MSXP_SERVER_USER='msxp')
    assert server_backup.pull(directory, settings) == int(failure is not None)
    assert not list(directory.glob('.msxp-pull-*'))
    assert legacy.read_bytes() == b'existing' and old[1].read_bytes() == b'existing'
    assert len(list(directory.glob('msxp-vps-*.tar.zst'))) == 2
    if failure:
        assert old[0].read_bytes() == b'existing'
    else:
        assert not old[0].exists()
        newest = max(directory.glob('msxp-vps-*.tar.zst'))
        restored = tmp_path / 'restored'
        restored.mkdir()
        server_backup.verify(newest, restored, zstd)
        with Store(restored / server_backup.DATABASE, read_only=True) as db:
            assert db._channel('streamer_a')['login'] == 'streamer_a'
            with pytest.raises(ValueError, match='unknown channel'):
                db._channel('streamer_b')
