Attempting to perform the InitializeDefaultDrives operation on the 'FileSystem' provider failed.
#!/usr/bin/env bash
set -euo pipefail

if (( EUID != 0 )); then
    echo "Run this script with sudo." >&2
    exit 1
fi

model="$(tr -d '\0' </proc/device-tree/model 2>/dev/null || true)"
if [[ "$model" != *"Raspberry Pi 4"* ]]; then
    echo "This script currently supports Raspberry Pi 4 only; detected: ${model:-unknown}." >&2
    exit 1
fi

boot_dir=/boot/firmware
base_dtb="$boot_dir/bcm2711-rpi-4-b.dtb"
custom_name=tetra-pi-rpi4-memcg.dtb
custom_dtb="$boot_dir/$custom_name"
config="$boot_dir/config.txt"
backup="$boot_dir/config.txt.bak.tetra-pi-memcg"

for tool in fdtget fdtput systemctl; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Missing $tool. Install device-tree-compiler, then rerun." >&2
        exit 1
    fi
done

if [[ ! -r "$base_dtb" || ! -w "$boot_dir" || ! -r "$config" ]]; then
    echo "Expected Pi boot files under $boot_dir." >&2
    exit 1
fi

existing_tree="$(grep -E '^[[:space:]]*device_tree=' "$config" || true)"
if [[ -n "$existing_tree" && ! "$existing_tree" =~ ^[[:space:]]*device_tree=tetra-pi-rpi4-memcg\.dtb[[:space:]]*$ ]]; then
    echo "config.txt already selects a different device_tree; review it before continuing:" >&2
    echo "$existing_tree" >&2
    exit 1
fi

bootargs="$(fdtget -t s "$base_dtb" /chosen bootargs)"
read -r -a args <<<"$bootargs"
filtered=()
for arg in "${args[@]}"; do
    if [[ "$arg" != "cgroup_disable=memory" ]]; then
        filtered+=("$arg")
    fi
done
clean_bootargs="${filtered[*]}"

tmp_dtb="$(mktemp "$boot_dir/.tetra-pi-rpi4-memcg.XXXXXX")"
trap 'rm -f -- "$tmp_dtb"' EXIT
cp -- "$base_dtb" "$tmp_dtb"
fdtput -t s "$tmp_dtb" /chosen bootargs "$clean_bootargs"
verified="$(fdtget -t s "$tmp_dtb" /chosen bootargs)"
if [[ "$verified" == *"cgroup_disable=memory"* ]]; then
    echo "Failed to remove cgroup_disable=memory from the generated DTB." >&2
    exit 1
fi
chmod 0644 "$tmp_dtb"
mv -f -- "$tmp_dtb" "$custom_dtb"
trap - EXIT

if [[ ! -e "$backup" ]]; then
    cp -p -- "$config" "$backup"
fi
if [[ -z "$existing_tree" ]]; then
    printf '\n[all]\ndevice_tree=%s\n' "$custom_name" >>"$config"
fi

dropin_dir=/etc/systemd/system/tetra-pi-dashboard.service.d
install -d -m 0755 "$dropin_dir"
cat >"$dropin_dir/20-memory-limits.conf" <<'EOF'
[Service]
MemoryAccounting=yes
MemoryHigh=256M
MemoryMax=512M
MemorySwapMax=128M
LimitAS=1G
OOMPolicy=stop
OOMScoreAdjust=500
TasksMax=64
EOF

systemctl daemon-reload
echo "Installed $custom_dtb and dashboard memory limits."
echo "The base DTB was left unchanged; config backup: $backup"
echo "Reboot is required before the kernel memory controller becomes available."

