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

install -d -m 0755 /opt/tetra-pi/src
rm -rf /opt/tetra-pi/src/tetra_pi
cp -a "$ROOT_DIR/src/tetra_pi" /opt/tetra-pi/src/

cat > /usr/local/bin/tetra-pi <<'SH'
#!/bin/sh
export PYTHONPATH="/opt/tetra-pi/src${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m tetra_pi "$@"
SH
chmod 0755 /usr/local/bin/tetra-pi

install -d -o root -g tetra-pi -m 0750 /etc/tetra-pi
if [ ! -f /etc/tetra-pi/config.toml ]; then
  install -o root -g tetra-pi -m 0640 "$ROOT_DIR/config/config.example.toml" /etc/tetra-pi/config.toml
else
  echo "Kekalkan konfigurasi sedia ada: /etc/tetra-pi/config.toml"
fi

install -d -o tetra-pi -g tetra-pi -m 0750 /var/lib/tetra-pi
install -o root -g root -m 0644 "$ROOT_DIR/systemd/tetra-pi.service" /etc/systemd/system/tetra-pi.service
systemctl daemon-reload

echo "Tetra-pi dipasang. Service belum di-enable atau dimulakan."
echo "1. Edit /etc/tetra-pi/config.toml"
echo "2. Semak: sudo tetra-pi validate"
echo "3. Beri akses USB/audio kepada akaun sistem tetra-pi mengikut perkakasan."
echo "4. Selepas konfigurasi sah: sudo systemctl enable --now tetra-pi.service"
