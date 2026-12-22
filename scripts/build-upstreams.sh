#!/bin/sh
# Build upstream RTL-SDR, TETRA decoder and Telive tools as separate projects.
set -eu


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

# Iterative testing mode: skip apt-get update and apt-get upgrade.
# Keep package installation so missing dependencies can still be installed
# using the package indexes already present on the Pi.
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

# Keep upstream working trees free of local edits while pulling.
unapply_osmo_compat_fix() {
  makefile="$OSMO_DIR/src/Makefile"
  if [ -d "$OSMO_DIR/.git" ] &&
     git -C "$OSMO_DIR" show HEAD:src/Makefile 2>/dev/null |
       grep -Fq 'LDLIBS=`pkg-config --libs libosmocore 2> /dev/null` -losmocore -lm'; then
    if grep -Fq "TETRA_PI_TALLOC_LINK_FIX" "$makefile"; then
      echo "Revert local explicit libtalloc link flag"
      sed -i '/TETRA_PI_TALLOC_LINK_FIX/d' "$makefile"
    fi
  fi

  source_file="$OSMO_DIR/src/tetra_upper_mac.c"
  if [ -d "$OSMO_DIR/.git" ] &&
     git -C "$OSMO_DIR" show HEAD:src/tetra_upper_mac.c 2>/dev/null |
       grep -Eq 'if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return[[:space:]]*;'; then
    if grep -Eq 'if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return[[:space:]]+-1[[:space:]]*;' "$source_file"; then
      echo "Revert local rx_bcast() compatibility edit before upstream update"
      sed -i -E 's/(if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return)[[:space:]]+-1[[:space:]]*;/\1;/' "$source_file"
    fi
  fi

  crypto_source="$OSMO_DIR/src/crypto/tetra_crypto.c"
  marker='/* Tetra-pi compatibility: declare talloc allocation macros explicitly. */'
  if [ -f "$crypto_source" ] && grep -Fqx "$marker" "$crypto_source"; then
    sed -i '\|Tetra-pi compatibility: declare talloc allocation macros explicitly|d; /^#include <osmocom/core/talloc.h>$/d' "$crypto_source"
  fi
}

apply_osmo_compat_fix() {
  source_file="$OSMO_DIR/src/tetra_upper_mac.c"
  if grep -Eq 'if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return[[:space:]]*;' "$source_file"; then
    echo "Apply rx_bcast() return-value compatibility fix"
    sed -i -E 's/(if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return)[[:space:]]*;/\1 -1;/' "$source_file"
  elif grep -Eq 'if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return[[:space:]]+-1[[:space:]]*;' "$source_file"; then
    echo "rx_bcast() return-value fix already present"
  else
    echo "Tidak jumpa baris SYSINFO yang dijangka dalam $source_file" >&2
    exit 1
  fi

  crypto_source="$OSMO_DIR/src/crypto/tetra_crypto.c"
  marker='/* Tetra-pi compatibility: declare talloc allocation macros explicitly. */'
  if grep -Fq "$marker" "$crypto_source"; then
    echo "Explicit Osmocom talloc header already present"
  elif grep -Fq '#include <osmocom/core/utils.h>' "$crypto_source"; then
    echo "Add explicit Osmocom talloc header for Debian 13 compatibility"
    sed -i '/^#include <osmocom\/core\/utils.h>$/a\
'"$marker"'\
'#include <osmocom/core/talloc.h>' "$crypto_source"
  else
    echo "Tidak jumpa include utils.h dalam $crypto_source" >&2
    exit 1
  fi

  makefile="$OSMO_DIR/src/Makefile"
  if grep -Fq "TETRA_PI_TALLOC_LINK_FIX" "$makefile"; then
    echo "Explicit libtalloc link fix already present"
  elif grep -Fq 'LDLIBS=`pkg-config --libs libosmocore 2> /dev/null` -losmocore -lm' "$makefile"; then
    echo "Add explicit -ltalloc to tetra-rx link dependencies"
    sed -i 's|-losmocore -lm$|-losmocore -ltalloc -lm # TETRA_PI_TALLOC_LINK_FIX|' "$makefile"
  else
    echo "Tidak jumpa baris LDLIBS yang dijangka dalam $makefile" >&2
    exit 1
  fi
}

unapply_osmo_compat_fix
  source_file="$OSMO_DIR/src/tetra_upper_mac.c"
  if [ -d "$OSMO_DIR/.git" ] &&
     ! git -C "$OSMO_DIR" diff --quiet -- src/tetra_upper_mac.c; then
    if grep -Eq 'if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return[[:space:]]+-1[[:space:]]*;' "$source_file"; then
      echo "Revert local rx_bcast() compatibility edit before upstream update"
      sed -i -E 's/(if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return)[[:space:]]+-1[[:space:]]*;/\1;/' "$source_file"
    fi
  fi

  crypto_source="$OSMO_DIR/src/crypto/tetra_crypto.c"
  marker='/* Tetra-pi compatibility: declare talloc allocation macros explicitly. */'
  if [ -f "$crypto_source" ] && grep -Fqx "$marker" "$crypto_source"; then
    echo "Revert local explicit talloc header include before upstream update"
    sed -i '\|Tetra-pi compatibility: declare talloc allocation macros explicitly|d; /^#include <osmocom/core/talloc.h>$/d' "$crypto_source"
  fi
}

apply_osmo_compat_fix() {
  source_file="$OSMO_DIR/src/tetra_upper_mac.c"

  # Newer GCC diagnoses this bare return as an error because rx_bcast()
  # returns int. Keep the original -1 "slot not filled" result used below.
  if grep -Eq 'if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return[[:space:]]*;' "$source_file"; then
    echo "Apply rx_bcast() return-value compatibility fix"
    sed -i -E 's/(if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return)[[:space:]]*;/\1 -1;/' "$source_file"
  elif grep -Eq 'if[[:space:]]*\(sid\.mle_si\.bs_service_details[[:space:]]*==[[:space:]]*0\)[[:space:]]*return[[:space:]]+-1[[:space:]]*;' "$source_file"; then
    echo "rx_bcast() return-value fix already present"
  else
    echo "Tidak jumpa baris SYSINFO yang dijangka dalam $source_file" >&2
    echo "Tiada perubahan dibuat; semak fungsi rx_bcast() secara manual." >&2
    exit 1
  fi

  crypto_source="$OSMO_DIR/src/crypto/tetra_crypto.c"
  marker='/* Tetra-pi compatibility: declare talloc allocation macros explicitly. */'
  if grep -Fqx '#include <osmocom/core/talloc.h>' "$crypto_source"; then
    echo "Explicit Osmocom talloc header already present"
  elif grep -Fqx '#include <osmocom/core/utils.h>' "$crypto_source"; then
    echo "Add explicit Osmocom talloc header for Debian 13 compatibility"
    sed -i "/^#include <osmocom\/core\/utils.h>$/a\
$marker\
#include <osmocom/core/talloc.h>" "$crypto_source"
  else
    echo "Tidak jumpa include utils.h dalam $crypto_source" >&2
    exit 1
  fi
}
unapply_osmo_compat_fix
clone_or_update "$RTL_REPO" "$RTL_DIR"
clone_or_update "$OSMO_REPO" "$OSMO_DIR"
clone_or_update "$TELIVE_REPO" "$TELIVE_DIR"
apply_osmo_compat_fix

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
