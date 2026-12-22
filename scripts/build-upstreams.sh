#!/bin/sh
# Build upstream RTL-SDR, TETRA decoder and Telive tools as separate projects.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
OSMO_COMPAT_PATCH="$SCRIPT_DIR/../patches/osmo-tetra-invalid-sysinfo-return.patch"

if [ "$(id -u)" -ne 0 ]; then
  echo "Jalankan skrip ini dengan sudo atau sebagai root." >&2
  exit 1
fi

BASE_DIR=${TETRA_PI_UPSTREAM_DIR:-/opt/tetra-pi/upstream}
JOBS=${BUILD_JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)}
RTL_REPO="https://github.com/alphafox02/tetra-rtlsdr.git"
OSMO_REPO="https://github.com/sq5bpf/osmo-tetra-sq5bpf-2.git"
TELIVE_REPO="https://github.com/sq5bpf/telive-2.git"

if ! command -v apt-get >/dev/null 2>&1; then
  echo "Skrip ini disediakan untuk Debian/Raspberry Pi OS berasaskan apt." >&2
  exit 1
fi

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  build-essential cmake git pkg-config \
  libliquid-dev librtlsdr-dev libosmocore-dev \
  libncurses-dev libxml2-dev libshout3 libshout-dev \
  ffmpeg alsa-utils

install -d -m 0755 "$BASE_DIR"

clone_or_update() {
  url=$1
  destination=$2
  if [ -d "$destination/.git" ]; then
    echo "Update $(basename "$destination")"
    git -C "$destination" pull --ff-only
  elif [ -e "$destination" ]; then
    echo "Path wujud tetapi bukan Git checkout: $destination" >&2
    exit 1
  else
    git clone --depth 1 "$url" "$destination"
  fi
}

RTL_DIR="$BASE_DIR/tetra-rtlsdr"
OSMO_DIR="$BASE_DIR/osmo-tetra-sq5bpf-2"
TELIVE_DIR="$BASE_DIR/telive-2"

# Remove only our compatibility patch before pulling upstream updates. This
# keeps the checkout clean and lets later runs fast-forward normally.
unapply_osmo_compat_patch() {
  if [ -d "$OSMO_DIR/.git" ] && [ -f "$OSMO_COMPAT_PATCH" ] &&
     ! git -C "$OSMO_DIR" diff --quiet -- src/tetra_upper_mac.c &&
     git -C "$OSMO_DIR" apply --reverse --check "$OSMO_COMPAT_PATCH" >/dev/null 2>&1; then
    echo "Revert temporary osmo-tetra compatibility patch before update"
    git -C "$OSMO_DIR" apply --reverse "$OSMO_COMPAT_PATCH"
  fi
}

apply_osmo_compat_patch() {
  source_file="$OSMO_DIR/src/tetra_upper_mac.c"
  if git -C "$OSMO_DIR" apply --check "$OSMO_COMPAT_PATCH" >/dev/null 2>&1; then
    echo "Apply Debian/GCC compatibility fix to rx_bcast()"
    git -C "$OSMO_DIR" apply "$OSMO_COMPAT_PATCH"
  elif grep -Fq 'if (sid.mle_si.bs_service_details==0) return -1;' "$source_file"; then
    echo "osmo-tetra already contains the rx_bcast() return-value fix"
  else
    echo "Tidak dapat menggunakan compatibility patch pada osmo-tetra." >&2
    echo "Semak perubahan upstream dalam: $source_file" >&2
    exit 1
  fi
}

unapply_osmo_compat_patch
clone_or_update "$RTL_REPO" "$RTL_DIR"
clone_or_update "$OSMO_REPO" "$OSMO_DIR"
clone_or_update "$TELIVE_REPO" "$TELIVE_DIR"
apply_osmo_compat_patch

cmake -S "$RTL_DIR" -B "$RTL_DIR/build" -DCMAKE_BUILD_TYPE=Release
cmake --build "$RTL_DIR/build" --parallel "$JOBS"
# Build the runtime receiver only. Upstream `all` also compiles optional test
# programs; conv_enc_test currently fails against Debian 13 libosmocore headers.
make -C "$OSMO_DIR/src" -j"$JOBS" tetra-rx
make -C "$TELIVE_DIR" -j"$JOBS"

if [ ! -x "$RTL_DIR/build/tetra-rtlsdr" ]; then
  echo "Build gagal: tetra-rtlsdr tidak dijumpai." >&2
  exit 1
fi
if [ ! -x "$OSMO_DIR/src/tetra-rx" ]; then
  echo "Build gagal: tetra-rx tidak dijumpai." >&2
  exit 1
fi
if [ ! -x "$TELIVE_DIR/telive" ]; then
  echo "Build gagal: Telive binary tidak dijumpai." >&2
  exit 1
fi

install -m 0755 "$RTL_DIR/build/tetra-rtlsdr" /usr/local/bin/tetra-rtlsdr
install -m 0755 "$OSMO_DIR/src/tetra-rx" /usr/local/bin/tetra-rx

{
  echo "Built at: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  printf 'tetra-rtlsdr: '
  git -C "$RTL_DIR" rev-parse HEAD
  printf 'osmo-tetra-sq5bpf-2: '
  git -C "$OSMO_DIR" rev-parse HEAD
  printf 'telive-2: '
  git -C "$TELIVE_DIR" rev-parse HEAD
} > "$BASE_DIR/UPSTREAM-VERSIONS.txt"

printf '\nBuild selesai. Binary dipasang:\n'
ls -lh /usr/local/bin/tetra-rtlsdr /usr/local/bin/tetra-rx "$TELIVE_DIR/telive"
printf '\nSpeech codec (cdecoder/sdecoder) dipasang secara berasingan.\n'
echo "Rujuk docs/INSTALLATION.md untuk arahan dan semakan lesen ETSI codec."
cat "$BASE_DIR/UPSTREAM-VERSIONS.txt"
