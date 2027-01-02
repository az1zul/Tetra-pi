#!/bin/sh
# Reset a wedged RTL-SDR device and restore tetra-pi.service atomically.
set -eu

SERVICE="tetra-pi.service"
RTL_TEST="/usr/local/bin/rtl_test"
DEVICE="0"
SAMPLE_RATE="2048000"
RESET_SECONDS="5"

restore_service() {
  /usr/bin/systemctl start "$SERVICE" >/dev/null 2>&1 || true
}

trap restore_service EXIT HUP INT TERM
/usr/bin/systemctl stop "$SERVICE"
sleep 1

rtl_output=$(/usr/bin/timeout --signal=TERM --kill-after=2 "$RESET_SECONDS" \
  "$RTL_TEST" -d "$DEVICE" -s "$SAMPLE_RATE" 2>&1 || true)
case "$rtl_output" in
  *"Using device $DEVICE"*)
    ;;
  *)
    echo "RTL-SDR device $DEVICE tidak dapat dibuka untuk reset." >&2
    exit 1
    ;;
esac

sleep 1
/usr/bin/systemctl start "$SERVICE"
trap - EXIT HUP INT TERM

