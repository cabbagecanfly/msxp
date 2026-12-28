#!/bin/sh
# Provision just the isolated Ubuntu OCR worker. The capture unit can stay running.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
umask 022
[ "$(id -u)" = 0 ] || { echo 'Run as root.' >&2; exit 1; }

# A trusted system interpreter verifies paths before any virtualenv interpreter runs.
exec /usr/bin/python3 -I -B - "$@" <<'PY'
import argparse
import errno
import importlib.metadata
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
import sys

CHECKOUT = Path('/opt/msxp/app')
OCR_ROOT = Path('/opt/msxp/ocr')
PACKAGES = {'rapidocr': '3.10.0', 'onnxruntime': '1.31.0', 'psutil': '7.2.2', 'pillow': '13.0.0'}
SYSTEM_PYTHON = Path(sys.executable).resolve(strict=True)


def has_acl(path, kind):
    try:
        return bool(os.getxattr(path, f'system.posix_acl_{kind}', follow_symlinks=False))
    except OSError as error:
        if error.errno not in (errno.ENODATA, errno.ENOTSUP):
            raise
        return False


def require_owned(path, *, root_group=False):
    info = path.lstat()
    writable = info.st_mode & 0o022
    trusted_group = root_group and writable == 0o020 and info.st_gid == 0 and not has_acl(path, 'access')
    if info.st_uid != 0 or (not stat.S_ISLNK(info.st_mode) and writable and not trusted_group):
        raise ValueError(f'Expected a root-controlled path: {path}')
    return info.st_mode


def require_directory(path, *, root_group=False):
    for directory in (*reversed(path.parents), path):
        if not stat.S_ISDIR(require_owned(directory, root_group=root_group)):
            raise ValueError(f'Expected a real directory: {directory}')


def require_tree(root, *, root_group=False):
    require_directory(root, root_group=root_group)
    for directory, folders, files in os.walk(root):
        directory = Path(directory)
        for name in (*folders, *files):
            path = directory / name
            if stat.S_ISLNK(require_owned(path, root_group=root_group)):
                target = path.resolve(strict=True)
                if target == SYSTEM_PYTHON:
                    require_directory(target.parent)
                    require_owned(target)
                elif not target.is_relative_to(root):
                    raise ValueError(f'Symlink escapes the trusted install tree: {path}')


def versions_match(environment):
    site = environment / f'lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages'
    installed = {item.metadata['Name'].lower(): item.version
                 for item in importlib.metadata.distributions(path=[str(site)])}
    return all(installed.get(name) == version for name, version in PACKAGES.items())


def main():
    parser = argparse.ArgumentParser(description='Provision the protected MSXP OCR environment')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check-checkout', action='store_true', help='verify paths used by the full root installer')
    mode.add_argument('--constraints', type=Path, help='root-owned version constraints for an existing deployment')
    args = parser.parse_args()
    if args.check_checkout:
        account = pwd.getpwnam('msxp')
        if account.pw_uid == 0 or 0 in os.getgrouplist(account.pw_name, account.pw_gid):
            raise ValueError('The msxp service account must not have root user or group access')
        for name in ('src', 'deploy'):
            require_tree(CHECKOUT / name, root_group=True)
        for name in ('pyproject.toml', 'setup.py', 'setup.cfg'):
            path = CHECKOUT / name
            if name == 'pyproject.toml' or path.exists() or path.is_symlink():
                if not stat.S_ISREG(require_owned(path, root_group=True)):
                    raise ValueError(f'Expected a real packaging file: {path}')
        environment = CHECKOUT / '.venv'
        if environment.exists() or environment.is_symlink():
            require_tree(environment, root_group=True)
        return

    path = (args.constraints or CHECKOUT / 'deploy/constraints.txt').absolute()
    require_directory(path.parent, root_group=True)
    if not stat.S_ISREG(require_owned(path, root_group=True)):
        raise ValueError('Expected a real root-owned constraints file')

    require_directory(OCR_ROOT.parent)
    OCR_ROOT.mkdir(mode=0o755, exist_ok=True)
    require_directory(OCR_ROOT)
    if has_acl(OCR_ROOT, 'default'):
        raise ValueError(f'Inherited ACLs are not permitted for the protected OCR directory: {OCR_ROOT}')
    environment = OCR_ROOT / '.venv'
    current = environment.exists() or environment.is_symlink()
    if current:
        require_tree(environment)
        if versions_match(environment):
            print(f'Protected OCR environment already installed: {environment}')
            return

    # Build beside the current environment: capture keeps using that one until the switch below.
    live, environment, previous = environment, OCR_ROOT / '.venv.new', OCR_ROOT / '.venv.previous'
    if current and (previous.exists() or previous.is_symlink()):
        raise ValueError(f'Remove or rename the older rollback copy first: {previous}')
    environment.mkdir(mode=0o755)
    try:
        subprocess.run([sys.executable, '-I', '-m', 'venv', str(environment)], check=True, cwd='/')
        python = str(environment / 'bin/python')
        subprocess.run([python, '-I', '-m', 'pip', '--isolated', 'install', '--only-binary=:all:',
                        '--index-url', 'https://pypi.org/simple', '--constraint', str(path),
                        *(f'{name}=={version}' for name, version in PACKAGES.items())], check=True, cwd='/')
        require_tree(environment)
        if not versions_match(environment):
            raise ValueError(f'Protected OCR environment does not match the pinned packages: {environment}')
        subprocess.run([python, '-I', '-m', 'pip', '--isolated', 'check'], check=True, cwd='/')
    except Exception:
        shutil.rmtree(environment)
        raise
    if current:
        live.rename(previous)
    environment.rename(live)
    print(f'Installed protected OCR environment: {live}')
    if current:
        print(f'Restart msxp-tracker to use it. The old one is kept for rollback: {previous}')


try:
    main()
except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
    sys.exit(f'OCR setup stopped: {error}')
PY
