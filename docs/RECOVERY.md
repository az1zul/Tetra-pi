# Pemulihan automatik apabila receiver STALE

Tetra-pi menggunakan watchdog berasingan untuk memulihkan receiver yang
tersekat tanpa menyebabkan gelung restart.

## Prinsip

- **STALE** sahaja yang boleh mencetuskan restart.
- **NO LOCK** tidak mencetuskan restart kerana ia biasanya menunjukkan isyarat
  RF, antenna atau frekuensi tiada pembawa.
- **UNKNOWN** tidak mencetuskan restart kerana belum ada bukti sync yang cukup.
- Status servis systemd `active` bukan bukti receiver masih LOCKED.
- Dashboard tidak mempunyai kebenaran untuk restart servis.

Watchdog membaca status yang sama seperti dashboard melalui
`get_receiver_sync_status()` dan fail `receiver-sync.log`. Tiada pengiraan lock
kedua yang berasingan.

## Polisi lalai

Nilai berada dalam bahagian `[recovery]` pada `config/config.example.toml`:

| Tetapan | Lalai | Maksud |
|---|---:|---|
| `enabled` | `false` jika bahagian tiada | Mengaktifkan watchdog. Config contoh menetapkan `true`. |
| `stale_after_seconds` | 300 | STALE mesti berterusan selama 5 minit sebelum restart. |
| `startup_grace_seconds` | 120 | Tempoh bertenang selepas restart sebelum STALE dikira semula. |
| `stable_reset_seconds` | 90 | LOCKED mesti stabil selama ini untuk membuka semula pemulihan. |
| `cooldown_seconds` | 600 | Cooldown selepas cubaan pertama. |
| `cooldown_max_seconds` | 2400 | Had cooldown selepas ia berganda. |
| `max_attempts` | 3 | Had cubaan dalam tetingkap. |
| `attempt_window_seconds` | 3600 | Tetingkap satu jam untuk kiraan cubaan. |
| `sync_log_file` | `/var/lib/tetra-pi/receiver-sync.log` | Sumber status sync. |
| `state_file` | `/var/lib/tetra-pi/recovery-state.json` | State circuit breaker yang kekal. |

Cooldown berganda selepas setiap cubaan: 10 minit, 20 minit, kemudian 40
minit, dihadkan oleh `cooldown_max_seconds`. Selepas cubaan ketiga, watchdog
masuk **LOCKOUT** dan berhenti mencuba.

LOCKOUT dibuka hanya apabila:

1. receiver kekal **LOCKED** selama `stable_reset_seconds`; atau
2. operator menjalankan `sudo tetra-pi recovery-reset`.

Watchdog tidak menetapkan semula cubaan hanya kerana `tetra-pi.service`
berjaya di-restart.

## Aliran state

1. Watchdog berjalan setiap 30 saat.
2. STALE yang singkat atau terputus oleh LOCKED/NO LOCK akan mengosongkan
   `stale_since`.
3. Selepas STALE berterusan 5 minit, cubaan pertama direkodkan sebelum
   `systemctl restart tetra-pi.service` dijalankan.
4. Selepas restart, watchdog mengabaikan STALE sehingga tempoh grace tamat.
   Ia juga tidak menggunakan timestamp sync lama daripada sebelum restart
   sebagai bukti baru.
5. Jika masih STALE, watchdog menunggu cooldown dan mengumpul 5 minit STALE
   berterusan yang baharu sebelum cubaan seterusnya.
6. Selepas tiga cubaan, state menjadi LOCKOUT.
7. LOCKED stabil atau reset manual membuka semula kitaran.

Kegagalan perintah restart tetap dikira sebagai cubaan. Ini mengelakkan watchdog
mencuba berulang kali apabila konfigurasi systemd atau sudo rosak. Fail state
yang rosak juga gagal secara tertutup dengan LOCKOUT sehingga dipulihkan.

## Systemd dan kebenaran

Installer memasang:

- `tetra-pi-recovery.service` — satu semakan oneshot sebagai pengguna
  `tetra-pi`;
- `tetra-pi-recovery.timer` — mencetuskan semakan setiap 30 saat;
- `/etc/sudoers.d/tetra-pi-recovery` — hanya membenarkan pengguna
  `tetra-pi` menjalankan:

```text
/usr/bin/systemctl restart tetra-pi.service
```

Watchdog tidak diberi akses root umum dan tidak boleh me-restart servis lain.
Unit watchdog tidak menggunakan `NoNewPrivileges` atau `RestrictSUIDSGID`
kerana ia memerlukan peraturan sudo yang sempit tersebut.

## Arahan operator

Semak keadaan pemulihan:

```sh
sudo tetra-pi recovery-status
```

Output JSON menunjukkan mod seperti `LOCKED`, `STALE_MONITORING`,
`COOLDOWN`, `LOCKOUT`, `NO_LOCK` atau `DISABLED`, bilangan cubaan dalam
tetingkap, baki saat sehingga restart boleh berlaku dan state penuh.

Reset LOCKOUT atau kiraan cubaan secara manual:

```sh
sudo tetra-pi recovery-reset
```

Selepas reset, STALE masih perlu berterusan selama 5 minit yang baharu sebelum
restart seterusnya.

Lihat log tindakan watchdog:

```sh
sudo journalctl -u tetra-pi-recovery.service -n 100 --no-pager
systemctl list-timers tetra-pi-recovery.timer --no-pager
```

## Had pengesahan

Ujian unit mengesahkan state machine, persistence, cooldown, lockout,
`NO LOCK`, `UNKNOWN`, kegagalan restart dan state rosak. Pengesahan pada
Raspberry Pi diperlukan untuk mengesahkan peraturan sudo, unit systemd dan
keberkesanan restart terhadap kegagalan RTL-SDR atau decoder sebenar.

