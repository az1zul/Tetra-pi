#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
  echo "Jalankan installer ini dengan sudo atau sebagai root." >&2
  exit 1
fi

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PYTHON=$(command -v python3 || true)
if [ -z "$PYTHON" ]; then
  echo "python3 tidak dijumpai. Pasang Python 3.11 atau lebih baharu." >&2
  exit 1
fi

"$PYTHON" - <<'PY'
import sys
if sys.version_info < (3, 11):
    raise SystemExit("Tetra-pi memerlukan Python 3.11 atau lebih baharu.")
PY

if ! getent group tetra-pi >/dev/null 2>&1; then
  groupadd --system tetra-pi
fi
if ! id tetra-pi >/dev/null 2>&1; then
  useradd --system --gid tetra-pi --home-dir /var/lib/tetra-pi \
    --create-home --shell /usr/sbin/nologin tetra-pi
fi
if ! getent group audio >/dev/null 2>&1; then
  groupadd --system audio
fi
usermod -a -G audio tetra-pi

install -d -m 0755 /opt/tetra-pi/src
rm -rf /opt/tetra-pi/src/tetra_pi
cp -a "$ROOT_DIR/src/tetra_pi" /opt/tetra-pi/src/

cat > /usr/local/bin/tetra-pi <<'SH'
#!/bin/sh
export PYTHONPATH="/opt/tetra-pi/src${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m tetra_pi "$@"
SH
cat > /usr/local/bin/tplay <<'SH'
#!/bin/sh
export PYTHONPATH="/opt/tetra-pi/src${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m tetra_pi.audio_bridge "$@"
SH
cat > /usr/local/bin/tetra-pi-telive <<'SH'
#!/bin/sh
export PYTHONPATH="/opt/tetra-pi/src${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m tetra_pi.telive_pty "$@"
SH
chmod 0755 /usr/local/bin/tetra-pi /usr/local/bin/tplay /usr/local/bin/tetra-pi-telive
install -d -o root -g root -m 0755 /usr/local/libexec
install -o root -g root -m 0755 "$ROOT_DIR/scripts/tetra-pi-recover-receiver.sh" /usr/local/libexec/tetra-pi-recover-receiver

install -d -o root -g tetra-pi -m 0750 /etc/tetra-pi
if [ ! -f /etc/tetra-pi/config.toml ]; then
  install -o root -g tetra-pi -m 0640 "$ROOT_DIR/config/config.example.toml" /etc/tetra-pi/config.toml
else
  echo "Kekalkan konfigurasi sedia ada: /etc/tetra-pi/config.toml"
fi
install -o root -g tetra-pi -m 0640 "$ROOT_DIR/config/config.example.toml" /etc/tetra-pi/config.toml.example
if [ ! -f /etc/tetra-pi/icecast.env ]; then
  install -o root -g tetra-pi -m 0640 "$ROOT_DIR/config/icecast.env.example" /etc/tetra-pi/icecast.env
else
  echo "Kekalkan fail rahsia sedia ada: /etc/tetra-pi/icecast.env"
fi

install -d -o tetra-pi -g tetra-pi -m 0750 /var/lib/tetra-pi
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi.service" /etc/systemd/system/tetra-pi.service
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi-events.service" /etc/systemd/system/tetra-pi-events.service
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi-dashboard.service" /etc/systemd/system/tetra-pi-dashboard.service
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi-log-cleanup.service" /etc/systemd/system/tetra-pi-log-cleanup.service
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi-log-cleanup.timer" /etc/systemd/system/tetra-pi-log-cleanup.timer
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi-recovery.service" /etc/systemd/system/tetra-pi-recovery.service
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi-recovery.timer" /etc/systemd/system/tetra-pi-recovery.timer
install -o root -g root -m 0644 "$ROOT_DIR/config/logrotate.tetra-pi" /etc/logrotate.d/tetra-pi
if command -v visudo >/dev/null 2>&1; then
  visudo -cf "$ROOT_DIR/config/tetra-pi-recovery.sudoers" >/dev/null
fi
install -d -o root -g root -m 0755 /etc/sudoers.d
install -o root -g root -m 0440 "$ROOT_DIR/config/tetra-pi-recovery.sudoers" /etc/sudoers.d/tetra-pi-recovery
systemctl daemon-reload
systemctl enable --now tetra-pi-log-cleanup.timer
systemctl enable --now tetra-pi-recovery.timer

echo "Tetra-pi dipasang. Dashboard kekal dinyahaktifkan."
echo "1. Edit /etc/tetra-pi/config.toml"
echo "2. Semak: sudo tetra-pi validate dan sudo tetra-pi doctor"
echo "3. Untuk Icecast, edit /etc/tetra-pi/icecast.env dan config.toml."
echo "4. Beri akses USB RTL-SDR kepada tetra-pi melalui udev rule khusus peranti."
echo "5. Selepas konfigurasi sah: sudo systemctl enable --now tetra-pi.service tetra-pi-events.service"
echo "6. Dashboard pilihan: sudo systemctl enable --now tetra-pi-dashboard.service"
echo "7. Semak pemulihan STALE: sudo tetra-pi recovery-status"
echo "8. Reset lockout pemulihan: sudo tetra-pi recovery-reset"
