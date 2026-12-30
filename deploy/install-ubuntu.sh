#!/bin/sh
# Prepare an Ubuntu 24.04 VPS for the EXP tracker backend. Installs and validates only:
# it enables and starts nothing, creates no database and never contacts Twitch.
# Usage (root, from a checkout at /opt/msxp/app): sh deploy/install-ubuntu.sh api.example.org
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
umask 022

APP=/opt/msxp/app
HOST=${1:-}
[ "$(id -u)" = 0 ] || { echo 'Run as root.' >&2; exit 1; }
[ -n "$HOST" ] || { echo 'Usage: install-ubuntu.sh API_HOSTNAME' >&2; exit 1; }
echo "$HOST" | grep -Eq '^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$' || { echo 'API_HOSTNAME must be a DNS name.' >&2; exit 1; }
[ "$(cd "$(dirname "$0")/.." && pwd)" = "$APP" ] || { echo "The checkout must be at $APP (units use that path)." >&2; exit 1; }
cd "$APP"

# Never adopt a writable checkout or virtualenv and then execute it as root.
OCR_INSTALL="$APP/deploy/install-ocr-ubuntu.sh"
unsafe=$(find /opt /opt/msxp "$APP" "$APP/deploy" "$OCR_INSTALL" -maxdepth 0 \
    \( -type l -o ! -uid 0 -o -perm /002 -o \( -perm /020 ! -gid 0 \) \) -print -quit)
[ -z "$unsafe" ] && [ -f "$OCR_INSTALL" ] || { echo 'Install from a trusted root-owned checkout.' >&2; exit 1; }
[ ! -L private ] || { echo 'The private directory must not be a symlink.' >&2; exit 1; }

apt-get update
apt-get install -y python3 python3-venv tesseract-ocr ffmpeg sqlite3 caddy
id msxp >/dev/null 2>&1 || useradd --system --home-dir /opt/msxp --shell /usr/sbin/nologin msxp
for path in /opt /opt/msxp "$APP" "$APP/deploy" "$OCR_INSTALL"; do
    if runuser -u msxp -- test -w "$path"; then
        echo "The service account can write an installer path: $path" >&2
        exit 1
    fi
done
sh "$OCR_INSTALL" --check-checkout
# The checkout stays root-owned. Let msxp manage files below its private directory.
install -d -o msxp -g msxp -m 0750 "$APP/private"
runuser -u msxp -- mkdir -p private/vps private/backups
runuser -u msxp -- sh -c 'test -e private/vps/config.json || install -m 0640 deploy/config.example.json private/vps/config.json'

[ -e .venv ] || /usr/bin/python3 -I -m venv .venv
.venv/bin/python -I -m pip install --upgrade pip
.venv/bin/python -I -m pip install --constraint deploy/constraints.txt -e '.[capture,dev]'

sh "$OCR_INSTALL"

install -d -o root -g msxp -m 0750 /etc/msxp
[ -e /etc/msxp/msxp.env ] || install -o root -g msxp -m 0640 deploy/msxp.env.example /etc/msxp/msxp.env
[ -e /etc/msxp.conf ] || install -o root -g root -m 0644 deploy/msxp.conf.example /etc/msxp.conf

install -m 0644 deploy/msxp-tracker.service deploy/msxp-backup.service deploy/msxp-backup.timer /etc/systemd/system/
[ -e /etc/caddy/Caddyfile.dist ] || cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.dist
sed "s/API_HOSTNAME/$HOST/" deploy/Caddyfile > /etc/caddy/Caddyfile
caddy validate --adapter caddyfile --config /etc/caddy/Caddyfile
systemctl daemon-reload

echo 'Installed. Nothing was enabled or started. Continue with docs/vps-deployment.md:'
echo '  1. offline validation   2. edit /etc/msxp/msxp.env and private/vps/config.json'
echo '  3. database migration    4. enable msxp-tracker and restart caddy (leave msxp-backup.timer disabled)'
