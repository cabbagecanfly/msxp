"""Landlock (Linux) for Streamlink: it can read programs, libraries and network settings, and write nothing.

Applied inside the playback process, so it also covers children forked by the preloader and needs no setpriv.
"""
import ctypes
from functools import cache
import os
from pathlib import Path
import struct
import subprocess
import sys

from .twitch_auth import without_credentials

FLAG = 'MSXP_STREAMLINK_CONFINED'
TOKEN = 'TWITCH_PLAYBACK_TOKEN'
EXECUTE, WRITE_FILE, READ_FILE, READ_DIR = 1, 2, 4, 8
# Named files, never all of /etc: /etc/msxp holds the credentials. Missing ones are skipped.
SYSTEM = ('/usr', '/lib', '/lib64', '/etc/ld.so.cache', '/etc/ssl', '/etc/pki', '/etc/crypto-policies', '/etc/ca-certificates',
          '/etc/resolv.conf', '/etc/hosts', '/etc/host.conf', '/etc/nsswitch.conf', '/etc/gai.conf', '/etc/services', '/etc/localtime',
          '/dev/urandom')


def confine():
    """Restrict the calling thread and everything it starts, for good. Raises OSError where Landlock is unavailable."""
    libc = ctypes.CDLL(None, use_errno=True)

    def call(function, *args):
        result = function(*(ctypes.c_long(a) if isinstance(a, int) else a for a in args))
        if result < 0:
            raise OSError(ctypes.get_errno(), 'Landlock: ' + os.strerror(ctypes.get_errno()))
        return result
    # landlock_create_ruleset, _add_rule and _restrict_self have these numbers on every architecture.
    abi = call(libc.syscall, 444, None, 0, 1)
    handled = (1 << (13 if abi < 2 else 14 if abi < 3 else 15 if abi < 5 else 16)) - 1  # Every file right this kernel knows.
    scoped = 3 if abi >= 6 else 0  # No signals or abstract sockets to outside processes either.
    ruleset = call(libc.syscall, 444, struct.pack('=QQQ', handled, 0, scoped), 24, 0)
    package = Path(__file__).resolve().parents[2]
    rules = {path: EXECUTE | READ_FILE | READ_DIR for path in (*SYSTEM, sys.prefix, sys.base_prefix, package)}
    rules['/dev/null'] = READ_FILE | WRITE_FILE
    for path, access in rules.items():
        try:
            target = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except OSError:
            continue
        try:
            if not os.path.isdir(path):
                access &= ~READ_DIR
            call(libc.syscall, 445, ruleset, 1, struct.pack('=Qi', access, target), 0)
        finally:
            os.close(target)
    call(libc.prctl, 38, 1, 0, 0, 0)  # PR_SET_NO_NEW_PRIVS
    call(libc.syscall, 446, ruleset, 0)
    os.close(ruleset)


@cache
def confined():
    """Whether playback processes confine themselves. Tried once, with a real Streamlink import; says so in the log."""
    reason = 'it needs Linux'
    if sys.platform == 'linux':
        try:
            result = subprocess.run([sys.executable, '-m', __name__], env=without_credentials(), stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, errors='replace', timeout=30)
            if not result.returncode:
                print('Streamlink confinement: on (Landlock).', file=sys.stderr, flush=True)
                return True
            reason = (result.stderr.strip().splitlines() or ['the test failed'])[-1]
        except (OSError, subprocess.SubprocessError) as error:
            reason = str(error)
    print(f'WARNING: Streamlink confinement is OFF: {reason}. Capture continues, but a compromised Streamlink could read this '
          "account's files and other processes (docs/vps-deployment.md#streamlink-confinement).", file=sys.stderr, flush=True)
    return False


def playback_environment():
    """For playback processes: the playback token is the only Twitch credential they need."""
    return {**without_credentials(), **{k: os.environ[k] for k in (TOKEN,) if k in os.environ}, **({FLAG: '1'} if confined() else {})}


def main():
    confine()
    import streamlink_cli.main  # noqa: F401  Proves the libraries stay readable.
    import streamlink.plugins.twitch  # noqa: F401
    if os.path.exists('/etc/resolv.conf'):
        Path('/etc/resolv.conf').read_bytes()
    try:
        Path('/etc/passwd').read_bytes()
    except PermissionError:
        return
    raise SystemExit('the kernel did not enforce it')


if __name__ == '__main__':
    main()
