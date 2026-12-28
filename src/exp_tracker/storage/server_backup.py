"""Pull a verified database and ownership marker over the existing server SSH connection."""

from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import time

from ..legacy import OWNERSHIP_SUFFIX
from .writer_lock import writer_lease

DATABASE = 'tracker.sqlite3'
MARKER = DATABASE + OWNERSHIP_SUFFIX
ARCHIVE = re.compile(r'msxp-vps-[0-9]{8}T[0-9]{6}\.[0-9]{6}Z\.tar\.zst')

# Use the deployed snapshot helper over SSH so pulling a backup needs no server code rollout.
REMOTE = """
from compression import zstd
import os
from pathlib import Path
import resource
import shutil
import signal
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, 'src')
from exp_tracker.identity.automatic_adoption import marker, snapshot
from exp_tracker.msxp import read_env

def stop(signum, frame):
    raise SystemExit('Backup interrupted')

for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, stop)

database = next((value for name in ('split', 'roster')
                 if (value := read_env(Path('/etc/msxp') / (name + '.env')).get('MSXP_DATABASE'))), None)
if not database:
    raise SystemExit('No MSXP_DATABASE in the VPS split or roster settings')
source = Path(database).resolve(strict=True)
directory = Path('private/backups')
if shutil.disk_usage(directory).free < source.stat().st_size + 128 * 1024**2:
    raise SystemExit('Insufficient disk space for the VPS snapshot and working headroom')
os.umask(0o077)
with tempfile.TemporaryDirectory(prefix='.msxp-pull-', dir=directory) as temporary:
    output = Path(temporary) / 'tracker.sqlite3'
    started, cpu = time.monotonic(), time.process_time()
    snapshot(source, output)
    print(f'VPS snapshot and checks: {time.monotonic()-started:.2f}s wall, '
          f'{time.process_time()-cpu:.2f}s CPU, {output.stat().st_size} bytes', file=sys.stderr, flush=True)
    started, cpu = time.monotonic(), time.process_time()
    options = {zstd.CompressionParameter.compression_level: 1,
               zstd.CompressionParameter.nb_workers: 0, zstd.CompressionParameter.checksum_flag: 1}
    with zstd.ZstdFile(sys.stdout.buffer, 'wb', options=options) as compressed:
        with tarfile.open(fileobj=compressed, mode='w|') as archive:
            archive.add(output, arcname=output.name)
            owner = marker(output)
            archive.add(owner, arcname=owner.name)
    sys.stdout.buffer.flush()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(f'VPS compression and stream: {time.monotonic()-started:.2f}s wall, '
          f'{time.process_time()-cpu:.2f}s CPU, {peak:.1f} MiB peak RSS for the full remote job',
          file=sys.stderr, flush=True)
"""


def ssh_command(settings):
    from ..msxp import ssh_executable

    remote = shlex.join(['sudo', '-n', '-u', settings['MSXP_SERVER_USER'], '--',
                         'nice', '-n', '19', 'ionice', '-c', '3',
                         'timeout', '15m', '.venv/bin/python', '-B', '-c', REMOTE])
    return [ssh_executable(), '-T', '-o', 'StrictHostKeyChecking=yes', '-o', 'Compression=no',
            '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3', '--',
            settings['MSXP_SERVER'], f"cd {shlex.quote(settings['MSXP_SERVER_DIR'])} && {remote}"]


def verify(archive, directory, zstd):
    from ..identity.automatic_adoption import ownership
    from .schema import VERSION

    found = set()
    with zstd.open(archive, 'rb') as compressed:
        with tarfile.open(fileobj=compressed, mode='r|') as bundle:
            for member in bundle:
                limit = 4096 if member.name == MARKER else shutil.disk_usage(directory).free
                if (member.name not in (DATABASE, MARKER) or member.name in found
                        or not member.isfile() or not 0 < member.size <= limit):
                    raise ValueError('Unexpected archive member or insufficient space to verify it')
                with bundle.extractfile(member) as data, (directory / member.name).open('xb') as output:
                    shutil.copyfileobj(data, output, length=1024**2)
                found.add(member.name)
        # The tar reader can stop before the end-of-record zeros and the Zstandard checksum.
        padding = compressed.read(tarfile.RECORDSIZE + 1)
        if len(padding) > tarfile.RECORDSIZE or any(padding) or found != {DATABASE, MARKER}:
            raise ValueError('Incomplete database archive or unexpected trailing data')
    database = directory / DATABASE
    ownership(database)
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        if (db.execute('PRAGMA user_version').fetchone()[0] not in (10, VERSION)
                or db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]
                or db.execute('PRAGMA foreign_key_check').fetchone()):
            raise ValueError('Database schema or integrity verification failed')


def pull(directory, settings):
    try:
        from compression import zstd
    except ImportError:
        print('Backup requires the Zstandard module included with Python 3.14 or newer.')
        return 1
    try:
        if directory.resolve() != directory:
            raise ValueError('Backup directory must be inside this checkout without links')
        directory.mkdir(parents=True, exist_ok=True)
        lease = directory / '.msxp-vps-backup.lock'
        lease.touch(exist_ok=True)
        with writer_lease(lease, message='Another VPS backup is already running on this computer'):
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
            saved = directory / f'msxp-vps-{stamp}.tar.zst'
            with tempfile.TemporaryDirectory(prefix='.msxp-pull-', dir=directory) as temporary:
                part = Path(temporary) / 'download.tar.zst'
                started = time.monotonic()
                print('Taking a low-priority VPS snapshot and downloading the archive…', flush=True)
                with part.open('xb') as output:
                    subprocess.run(ssh_command(settings), stdout=output, check=True, timeout=16*60)
                    os.fsync(output.fileno())
                print(f'Downloaded {part.stat().st_size} bytes in {time.monotonic()-started:.2f}s.')
                started = time.monotonic()
                verify(part, part.parent, zstd)
                # Windows rename refuses an existing destination. POSIX rename replaces it.
                if os.name == 'nt':
                    part.rename(saved)
                else:
                    os.link(part, saved)
            print(f'Verified in {time.monotonic()-started:.2f}s: {saved}')
            managed = sorted(p for p in directory.iterdir()
                             if ARCHIVE.fullmatch(p.name) and p.is_file() and not p.is_symlink())
            for obsolete in managed[:-2]:
                obsolete.unlink()
                print(f'Removed older managed backup: {obsolete.name}')
        return 0
    except subprocess.CalledProcessError as error:
        print(f'Backup failed: SSH or VPS backup exited with status {error.returncode}.')
    except subprocess.TimeoutExpired:
        print('Backup timed out.')
    except (OSError, ValueError, EOFError, sqlite3.Error, tarfile.TarError, zstd.ZstdError) as error:
        print(f'Backup failed: {error}')
    return 1
