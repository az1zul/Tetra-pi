# Dashboard memory limits on Raspberry Pi 4

## Why this is needed

The Pi's base device tree included `cgroup_disable=memory` in `/chosen/bootargs`. Removing that parameter from `/boot/firmware/cmdline.txt` alone does not remove it from the kernel's effective command line. With the memory controller disabled, systemd can display `MemoryMax` settings without the kernel enforcing them.

The oversized receiver.log read was a historical dashboard failure mode. The current dashboard source no longer exposes that full receiver-log endpoint. Current receiver lock status reads the filtered receiver-sync.log through a bounded tail reader (64 KiB per log file), rather than loading the complete decoder log. Keep bounded reads if adding future log endpoints.

## Limits

Only `tetra-pi-dashboard.service` receives these limits. The version-controlled systemd/tetra-pi-dashboard.service declares the same values directly; the helper script also writes a matching systemd drop-in for existing installations.

- `MemoryHigh=256M`: reclaim/throttle the dashboard above 256 MB.
- `MemoryMax=512M`: hard cgroup memory ceiling.
- `MemorySwapMax=128M`: limits dashboard swap use.
- `LimitAS=1G`: process address-space fallback and protection against oversized allocations.
- `OOMPolicy=stop` and `Restart=on-failure`: stop the dashboard unit after an OOM event and let systemd restart it.
- `OOMScoreAdjust=500`: prefer the dashboard as an OOM victim before core receiver services.
- `TasksMax=64`: bounds processes and threads in the dashboard unit.

Enabling the kernel memory controller makes accounting available system-wide, but it does not impose limits on other units. The configured memory ceilings apply only to the dashboard.

## Install or refresh the protection

Run from a checkout of this repository on the Pi 4:

```sh
sudo apt install device-tree-compiler
sudo bash scripts/enable-dashboard-memory-limit.sh
sudo reboot
```

The script reads the current Pi 4 base DTB, removes only the exact `cgroup_disable=memory` boot argument, writes `tetra-pi-rpi4-memcg.dtb`, selects it in `/boot/firmware/config.txt`, and writes the systemd drop-in. It leaves the vendor base DTB unchanged and keeps one config backup at `/boot/firmware/config.txt.bak.tetra-pi-memcg`.

The reboot temporarily interrupts all applications and services. They should start again according to their systemd enablement. The script does not reboot automatically.

## Verify after reboot

```sh
grep -o 'cgroup_disable=memory' /proc/cmdline || true
grep -qw memory /sys/fs/cgroup/cgroup.controllers
cat /sys/fs/cgroup/system.slice/tetra-pi-dashboard.service/memory.high
cat /sys/fs/cgroup/system.slice/tetra-pi-dashboard.service/memory.max
cat /sys/fs/cgroup/system.slice/tetra-pi-dashboard.service/memory.swap.max
systemctl is-active tetra-pi.service tetra-pi-events.service tetra-pi-dashboard.service
```

Expected results: no `cgroup_disable=memory` output, `memory` is present in the controller list, and the three numeric limits are `268435456`, `536870912`, and `134217728` bytes. `systemctl show tetra-pi-dashboard.service -p MemoryHigh -p MemoryMax -p MemorySwapMax -p LimitAS -p OOMPolicy -p OOMScoreAdjust -p TasksMax` shows the full unit settings.

## Rollback

Remove device_tree=tetra-pi-rpi4-memcg.dtb from /boot/firmware/config.txt, remove /etc/systemd/system/tetra-pi-dashboard.service.d/20-memory-limits.conf, run sudo systemctl daemon-reload, then reboot. The untouched vendor DTB will be selected again. The config backup can also be restored if no later boot configuration changes need to be kept. Note that the current repository systemd unit also carries the same limits directly; removing only the drop-in will not remove unit-level settings.

After a Raspberry Pi firmware or kernel package update, rerun the script to rebuild the custom DTB from the updated vendor DTB before rebooting.

