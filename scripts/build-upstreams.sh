#!/bin/sh
# Build upstream RTL-SDR, TETRA decoder and Telive tools.
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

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

# Temporary testing mode: reuse the package indexes already cached on the Pi.
# Dependencies are still installed when they are missing; no system upgrade is run.
# from the package indexes already cached on this Raspberry Pi.
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  build-essential cmake git pkg-config \
  libliquid-dev librtlsdr-dev libosmocore-dev libtalloc-dev \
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

# Undo only compatibility edits made by this script, before pulling upstream.
unapply_osmo_compat_fix() {
  [ -d "$OSMO_DIR/.git" ] || return 0
  source_file="$OSMO_DIR/src/tetra_upper_mac.c"
  if git -C "$OSMO_DIR" show HEAD:src/tetra_upper_mac.c 2>/dev/null |
     grep -Fq 'sid.mle_si.bs_service_details==0) return;'; then
    sed -i 's/sid.mle_si.bs_service_details==0) return -1;/sid.mle_si.bs_service_details==0) return;/' "$source_file"
  fi
  crypto_source="$OSMO_DIR/src/crypto/tetra_crypto.c"
  if ! git -C "$OSMO_DIR" show HEAD:src/crypto/tetra_crypto.c 2>/dev/null |
     grep -Fq '#include <osmocom/core/talloc.h>'; then
    sed -i '/^#include <osmocom\/core\/talloc.h>$/d' "$crypto_source"
  fi
  makefile="$OSMO_DIR/src/Makefile"
  if ! git -C "$OSMO_DIR" show HEAD:src/Makefile 2>/dev/null |
     grep -Fq -- '-ltalloc'; then
    sed -i 's/ -ltalloc / /' "$makefile"
  fi
  if ! git -C "$OSMO_DIR" show HEAD:src/Makefile 2>/dev/null |
     grep -Fq -- '-include talloc.h'; then
    sed -i 's/ -include talloc.h//g' "$makefile"
  fi
}

 
unapply_telive_compat_fix() {
  [ -d "$TELIVE_DIR/.git" ] || return 0
  source_file="$TELIVE_DIR/telive.c"
  if ! git -C "$TELIVE_DIR" show HEAD:telive.c 2>/dev/null |
     grep -Fq 'int tune_grxml_receiver(char *url,int rxid,uint32_t freq,int force);'; then
    sed -i '/^int tune_grxml_receiver(char \*url,int rxid,uint32_t freq,int force);$/d' "$source_file"
  fi
  if ! git -C "$TELIVE_DIR" show HEAD:telive.c 2>/dev/null |
     grep -Fq 'int get_scan_range(char *list,int item);'; then
    sed -i '/^int get_scan_range(char *list,int item);$/d' "$source_file"
  fi
  if ! git -C "$TELIVE_DIR" show HEAD:telive.c 2>/dev/null |
     grep -Fq 'timeout_receivers();'; then
    sed -i 's/timeout_receivers();/timeout_receivers(grxml_url);/' "$source_file"
  fi
  header_file="$TELIVE_DIR/telive_receiver.h"
  if [ -f "$header_file" ] &&
     ! git -C "$TELIVE_DIR" show HEAD:telive_receiver.h 2>/dev/null |
       grep -Fq '#include <time.h>'; then
    sed -i '/^#include <time.h>$/d' "$header_file"
  fi
}

unapply_telive_stereo2_patch() {
  [ -f "$TELIVE_DIR/telive.c" ] || return 0
  python3 "$ROOT_DIR/scripts/patch_telive_stereo2.py" reverse "$TELIVE_DIR/telive.c"
}

unapply_telive_raw_recorder_patch() {
  [ -f "$TELIVE_DIR/telive.c" ] || return 0
  python3 "$ROOT_DIR/scripts/patch_telive_raw_recorder.py" reverse "$TELIVE_DIR/telive.c"
}

unapply_tetra_rtlsdr_waterfall_patch() {
  [ -f "$RTL_DIR/web_server.c" ] || return 0
  python3 "$ROOT_DIR/scripts/patch_tetra_rtlsdr_waterfall.py" reverse "$RTL_DIR/web_server.c"
}

unapply_osmo_tetra_timeslot_patch() {
  [ -f "$OSMO_DIR/src/tetra_upper_mac.c" ] || return 0
  python3 "$ROOT_DIR/scripts/patch_osmo_tetra_timeslot.py" reverse "$OSMO_DIR/src/tetra_upper_mac.c"
}

apply_osmo_tetra_timeslot_patch() {
  python3 "$ROOT_DIR/scripts/patch_osmo_tetra_timeslot.py" apply "$OSMO_DIR/src/tetra_upper_mac.c"
}

apply_tetra_rtlsdr_waterfall_patch() {
  python3 "$ROOT_DIR/scripts/patch_tetra_rtlsdr_waterfall.py" apply "$RTL_DIR/web_server.c"
}

apply_telive_stereo2_patch() {
  python3 "$ROOT_DIR/scripts/patch_telive_stereo2.py" apply "$TELIVE_DIR/telive.c"
}

apply_telive_raw_recorder_patch() {
  python3 "$ROOT_DIR/scripts/patch_telive_raw_recorder.py" apply "$TELIVE_DIR/telive.c"
}

apply_telive_compat_fix() {
  source_file="$TELIVE_DIR/telive.c"
  if ! grep -Fq 'int tune_grxml_receiver(char *url,int rxid,uint32_t freq,int force);' "$source_file"; then
    sed -i '/^#include "telive_receiver.h"$/a\
\
/* Forward declarations required by GCC 14 before their definitions below. */\
int tune_grxml_receiver(char *url,int rxid,uint32_t freq,int force);\
int get_scan_range(char *list,int item);' "$source_file"
  fi
  if ! grep -Fq 'int get_scan_range(char *list,int item);' "$source_file"; then
    echo "Tidak berjaya memasukkan prototype fungsi Telive dalam $source_file" >&2
    exit 1
  fi
  if grep -Fq 'timeout_receivers(grxml_url);' "$source_file"; then
    sed -i 's/timeout_receivers(grxml_url);/timeout_receivers();/' "$source_file"
  elif ! grep -Fq 'timeout_receivers();' "$source_file"; then
    echo "Tidak jumpa panggilan timeout_receivers() yang dijangka dalam $source_file" >&2
    exit 1
  fi
  header_file="$TELIVE_DIR/telive_receiver.h"
  if ! grep -Fq '#include <time.h>' "$header_file"; then
    sed -i '/^#include <stdint.h>$/a #include <time.h>' "$header_file"
  fi
}

apply_osmo_compat_fix() {
  source_file="$OSMO_DIR/src/tetra_upper_mac.c"
  if grep -Fq 'sid.mle_si.bs_service_details==0) return;' "$source_file"; then
    sed -i 's/sid.mle_si.bs_service_details==0) return;/sid.mle_si.bs_service_details==0) return -1;/' "$source_file"
  elif ! grep -Fq 'sid.mle_si.bs_service_details==0) return -1;' "$source_file"; then
    echo "Tidak jumpa baris rx_bcast() yang dijangka dalam $source_file" >&2
    exit 1
  fi
  crypto_source="$OSMO_DIR/src/crypto/tetra_crypto.c"
  if ! grep -Fq '#include <osmocom/core/talloc.h>' "$crypto_source"; then
    sed -i '/^#include <osmocom\/core\/utils.h>$/a\
#include <osmocom/core/talloc.h>' "$crypto_source"
  fi
  makefile="$OSMO_DIR/src/Makefile"
  if ! grep -Fq -- '-ltalloc' "$makefile"; then
    sed -i 's/ -lm$/ -ltalloc -lm/' "$makefile"
  fi
  # Force the real Talloc API macros in every translation unit. Without this,
  # some upstream objects emit a plain talloc_free symbol that libtalloc does
  # not export (the exported entry point is _talloc_free).
  if ! grep -Fq -- '-include talloc.h' "$makefile"; then
    sed -i 's/^CFLAGS=/CFLAGS=-include talloc.h /' "$makefile"
  fi
}
unapply_tetra_rtlsdr_waterfall_patch
unapply_osmo_tetra_timeslot_patch
unapply_osmo_compat_fix
unapply_telive_compat_fix
unapply_telive_stereo2_patch
unapply_telive_raw_recorder_patch
clone_or_update "$RTL_REPO" "$RTL_DIR"
clone_or_update "$OSMO_REPO" "$OSMO_DIR"
clone_or_update "$TELIVE_REPO" "$TELIVE_DIR"
apply_osmo_compat_fix
apply_osmo_tetra_timeslot_patch
apply_telive_compat_fix
apply_telive_stereo2_patch
apply_telive_raw_recorder_patch
apply_tetra_rtlsdr_waterfall_patch

cmake -S "$RTL_DIR" -B "$RTL_DIR/build" -DCMAKE_BUILD_TYPE=Release
cmake --build "$RTL_DIR/build" --parallel "$JOBS"
# Rebuild from clean objects so all translation units receive the forced Talloc
# header above; stale .o files can otherwise retain unresolved talloc_free calls.
make -C "$OSMO_DIR/src" clean
# Build the runtime receiver only; omit optional upstream test programs.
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
  echo "osmo-tetra timeslot metadata patch: 1"
  printf 'telive-2: '
  git -C "$TELIVE_DIR" rev-parse HEAD
  printf 'tetra-pi telive stereo2 patch: 1\n'
  printf 'tetra-pi telive raw ACELP recorder patch: 1\n'
} > "$BASE_DIR/UPSTREAM-VERSIONS.txt"

printf '\nBuild selesai. Binary dipasang:\n'
ls -lh /usr/local/bin/tetra-rtlsdr /usr/local/bin/tetra-rx "$TELIVE_DIR/telive"
printf '\nSpeech codec (cdecoder/sdecoder) dipasang secara berasingan.\n'
echo "Rujuk docs/INSTALLATION.md untuk arahan dan semakan lesen ETSI codec."
cat "$BASE_DIR/UPSTREAM-VERSIONS.txt"
