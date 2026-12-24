#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
  echo "Jalankan skrip ini dengan sudo atau sebagai root." >&2
  exit 1
fi

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PYTHON=$(command -v python3 || true)
if [ -z "$PYTHON" ]; then
  echo "python3 tidak dijumpai." >&2
  exit 1
fi

if ! id tetra-pi >/dev/null 2>&1; then
  echo "Pasang Tetra-pi dahulu menggunakan sudo ./scripts/install.sh." >&2
  exit 1
fi

install -d -m 0755 /opt/tetra-pi/src
rm -rf /opt/tetra-pi/src/tetra_pi
cp -a "$ROOT_DIR/src/tetra_pi" /opt/tetra-pi/src/

if ! "$PYTHON" -m venv --help >/dev/null 2>&1; then
  echo "python3-venv belum dipasang. Pasang: sudo apt install python3-venv python3-pip" >&2
  exit 1
fi

"$PYTHON" -m venv /opt/tetra-pi/venv
/opt/tetra-pi/venv/bin/python -m pip install --upgrade pip
/opt/tetra-pi/venv/bin/python -m pip install "$ROOT_DIR[dashboard]"

install -d -o root -g tetra-pi -m 0750 /etc/tetra-pi
install -d -o tetra-pi -g tetra-pi -m 0750 /var/lib/tetra-pi
install -d -o root -g root -m 0755 /opt/tetra-pi/data/ttt
install -o root -g root -m 0644 "$ROOT_DIR/data/ttt/TETRA_mcc.txt" /opt/tetra-pi/data/ttt/TETRA_mcc.txt

if [ ! -f /etc/tetra-pi/dashboard.env ]; then
  PASSWORD=$(/opt/tetra-pi/venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(18))')
  SECRET=$(/opt/tetra-pi/venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))')
  {
    printf 'TETRA_PI_DASHBOARD_PASSWORD=%s\n' "$PASSWORD"
    printf 'TETRA_PI_DASHBOARD_SECRET=%s\n' "$SECRET"
    printf 'TETRA_PI_DASHBOARD_COOKIE_SECURE=auto\n'
    printf 'TETRA_PI_DATA_DIR=/var/lib/tetra-pi\n'
    printf 'TETRA_PI_DASHBOARD_DB=/var/lib/tetra-pi/dashboard.sqlite3\n'
    printf 'TETRA_PI_MCC_FILE=/opt/tetra-pi/data/ttt/TETRA_mcc.txt\n'
  } > /etc/tetra-pi/dashboard.env
  chmod 0640 /etc/tetra-pi/dashboard.env
  chown root:tetra-pi /etc/tetra-pi/dashboard.env
  unset PASSWORD SECRET
  echo "Dashboard env file generated: /etc/tetra-pi/dashboard.env"
  echo "Lihat kata laluan awal melalui sudo cat /etc/tetra-pi/dashboard.env."
else
  echo "Kekalkan tetapan dashboard sedia ada: /etc/tetra-pi/dashboard.env"
fi

install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi-dashboard.service" /etc/systemd/system/tetra-pi-dashboard.service
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi-log-retention.service" /etc/systemd/system/tetra-pi-log-retention.service
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi-log-retention.timer" /etc/systemd/system/tetra-pi-log-retention.timer

if command -v logrotate >/dev/null 2>&1 && [ -d /etc/logrotate.d ]; then
  install -o root -g root -m 0644 "$ROOT_DIR/config/tetra-pi.logrotate" /etc/logrotate.d/tetra-pi
else
  echo "Amaran: logrotate tidak dijumpai. Pasang 'logrotate' untuk putaran fail receiver/telive."
fi

systemctl daemon-reload
systemctl enable --now tetra-pi-log-retention.timer
systemctl enable --now tetra-pi-dashboard.service

echo "Dashboard: http://IP-RASPBERRY-PI:8766"
echo "Akses WAN belum diterbitkan. Konfigurasikan Cloudflare Tunnel dan Access secara berasingan."
