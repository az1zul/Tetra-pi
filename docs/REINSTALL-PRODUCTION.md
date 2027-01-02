# Manual pemasangan semula production Tetra-pi

Manual ini menerangkan cara memasang semula Tetra-pi pada Raspberry Pi OS yang
bersih atau Pi gantian. `git clone` hanya mendapatkan kod, skrip dan dokumentasi.
Konfigurasi sebenar, rahsia, pangkalan data, rakaman, codec ETSI dan sumber
upstream tidak disimpan dalam repository dan mesti dipulihkan secara berasingan.

> **Amaran:** Pemasangan semula boleh menghentikan receiver dan dashboard.
> Buat backup terlebih dahulu dan simpan salinan di luar kad SD. Untuk rollback
> tepat bagi mesin production, simpan juga imej kad SD atau snapshot sistem.

## Keadaan production semasa

Release **0.3.0** ialah baseline production semasa. Ia menggabungkan kod
production `azl-67` dengan patch raw ACELP recorder yang boleh dibina semula
daripada source, pembetulan pacing Icecast dan pengurusan Groups/GSSI terkini.
Gunakan `main` terkini atau tag release untuk pemasangan bersih; jangan checkout
commit lama `f69aa1d` jika ingin membina semula raw recorder kerana skrip patch
reproducible belum berada dalam commit itu.

Deployment lama mempunyai dua salinan kod: dashboard dan event collector dari
`/opt/tetra-pi-next/src`, manakala supervisor menggunakan `/opt/tetra-pi/src`.
Pemasangan bersih daripada `main` menggabungkan kedua-duanya di bawah
`/opt/tetra-pi/src`. Jangan salin pembahagian lama itu ke pemasangan baharu.

| Lokasi | Kandungan |
|---|---|
| `/opt/tetra-pi-repo` | Checkout Git untuk pemasangan semula; boleh diletakkan di lokasi lain |
| `/opt/tetra-pi/src` | Kod aplikasi yang dipasang oleh `scripts/install.sh` |
| `/opt/tetra-pi/venv` | Virtual environment untuk dashboard Uvicorn |
| `/opt/tetra-pi/upstream` | Source dan binary upstream yang dibina oleh skrip |
| `/usr/local/bin/tetra-pi` | Launcher CLI dan daemon supervisor |
| `/usr/local/bin/tplay` | Paip audio ke ALSA atau Icecast |
| `/usr/local/bin/tetra-pi-telive` | Pengurus pseudo-terminal Telive |
| `/tetra/bin/cdecoder`, `/tetra/bin/sdecoder` | Codec suara ETSI yang dipasang secara berasingan |
| `/etc/tetra-pi/config.toml` | Konfigurasi pipeline dan perkhidmatan |
| `/etc/tetra-pi/icecast.env` | Rahsia sumber Icecast, jika digunakan |
| `/etc/tetra-pi/dashboard.env` | Rahsia dan path dashboard production |
| `/var/lib/tetra-pi` | SQLite, rakaman, allowlist REC, log semasa dan arkib raw |
| `/etc/systemd/system/tetra-pi*.service` | Unit systemd |

## 1. Backup sebelum memadam sistem lama

Jalankan pada Pi yang masih berfungsi. Hentikan perkhidmatan supaya SQLite dan
rakaman disalin dalam keadaan konsisten.

```sh
sudo systemctl stop tetra-pi-dashboard.service tetra-pi-events.service tetra-pi.service
sudo apt-get update
sudo apt-get install -y rsync

sudo install -d -m 0700 /root/tetra-pi-backup/etc /root/tetra-pi-backup/var-lib
sudo cp -a /etc/tetra-pi/. /root/tetra-pi-backup/etc/
sudo rsync -a /var/lib/tetra-pi/ /root/tetra-pi-backup/var-lib/
```

Fail yang mesti ada dalam backup dashboard production:

- `/etc/tetra-pi/dashboard.env` mengandungi `TETRA_PI_DASHBOARD_PASSWORD`,
  `TETRA_PI_DASHBOARD_SECRET`, tetapan cookie, path DB dan `TETRA_PI_MCC_FILE`.
- Fail yang dirujuk oleh `TETRA_PI_MCC_FILE`, jika ia berada di luar
  `/var/lib/tetra-pi`.
- Data persendirian TTT atau GSSI/ISSI lain yang tidak dijejak oleh Git.
- `/etc/udev/rules.d/*rtl*` jika terdapat rule RTL-SDR khusus.

Salinan upstream bersebelahan adalah pilihan jika binary lama ingin disimpan:

```sh
sudo rsync -a /opt/tetra-pi/upstream/ /root/tetra-pi-backup/upstream/
```

Jangan perlakukan fail `*.raw.tmp` sebagai rakaman lengkap. Fail itu mungkin
terhenti sebelum `D-RELEASE` dan memerlukan semakan sebelum dipulihkan.

## 2. Sediakan Raspberry Pi OS

Gunakan Raspberry Pi OS atau Debian 13 64-bit dengan Python 3.11 atau lebih
baharu dan systemd. Pasang alat asas terlebih dahulu:

```sh
sudo apt-get update
sudo apt-get install -y ca-certificates curl git python3 python3-pip python3-venv rsync sqlite3
```

Pastikan RTL-SDR dikenali dan pengguna `tetra-pi` kelak mendapat akses peranti
melalui rule udev yang khusus. Jangan beri kebenaran tulis kepada semua pengguna.

## 3. Clone kod canonical

Gunakan folder source baharu supaya tiada fail deployment lama tertindih:

```sh
sudo git clone https://github.com/az1zul/Tetra-pi.git /opt/tetra-pi-repo
sudo git -C /opt/tetra-pi-repo status --short --branch
sudo git -C /opt/tetra-pi-repo log -1 --oneline
```

Branch yang dijangka ialah `main`. Folder `/opt/tetra-pi-repo` ialah checkout
source; `scripts/install.sh` akan menyalin aplikasi ke `/opt/tetra-pi/src`.

## 4. Bina upstream dan patch Tetra-pi

```sh
cd /opt/tetra-pi-repo
sudo ./scripts/build-upstreams.sh
```

Skrip ini memasang kebergantungan binaan Debian, membina `tetra-rtlsdr`,
`tetra-rx` dan Telive di bawah `/opt/tetra-pi/upstream`, kemudian memasang binary
utama ke `/usr/local/bin`. Ia juga menggunakan patch keserasian dan patch raw
ACELP recorder yang gagal secara tertutup jika source upstream berubah.

Semak hasil binaan:

```sh
cat /opt/tetra-pi/upstream/UPSTREAM-VERSIONS.txt
ls -l /opt/tetra-pi/upstream/telive-2/rxx /usr/local/bin/tetra-rx /usr/local/bin/tetra-rtlsdr
```

Jika patch tidak sepadan dengan upstream, proses binaan berhenti. Jangan paksa
meneruskan atau menjalankan Telive tanpa patch yang lengkap.

## 5. Pasang codec suara ETSI

Codec tidak diedarkan bersama Tetra-pi. Codec yang sudah berada di
`/tetra/bin/cdecoder` dan `/tetra/bin/sdecoder` boleh digunakan semula. Untuk
pemasangan bersih, ikuti installer upstream selepas menyemak kandungan dan
terma ETSI:

```sh
git clone https://github.com/sq5bpf/install-tetra-codec.git /opt/install-tetra-codec
cd /opt/install-tetra-codec
less install.sh
sudo ./install.sh
```

Pengesahan pantas:

```sh
test -x /tetra/bin/cdecoder && test -x /tetra/bin/sdecoder && echo codec-ok
```

## 6. Pasang aplikasi dan unit systemd

```sh
cd /opt/tetra-pi-repo
sudo ./scripts/install.sh
```

Installer mencipta pengguna `tetra-pi`, menyalin kod ke `/opt/tetra-pi/src`,
memasang launcher serta unit systemd, dan menyediakan konfigurasi contoh.
Installer tidak memulakan receiver, event collector atau dashboard secara
automatik.

## 7. Pulihkan konfigurasi, rahsia dan data

Selepas installer selesai, pulihkan fail production. Jika pemasangan ialah Pi
baharu, pastikan direktori sasaran sepadan dengan path dalam `dashboard.env`.

```sh
sudo install -o root -g tetra-pi -m 0640 /root/tetra-pi-backup/etc/config.toml /etc/tetra-pi/config.toml
sudo install -o root -g tetra-pi -m 0640 /root/tetra-pi-backup/etc/icecast.env /etc/tetra-pi/icecast.env
sudo install -o root -g tetra-pi -m 0640 /root/tetra-pi-backup/etc/dashboard.env /etc/tetra-pi/dashboard.env

sudo rsync -a /root/tetra-pi-backup/var-lib/ /var/lib/tetra-pi/
sudo chown -R tetra-pi:tetra-pi /var/lib/tetra-pi
sudo chmod 0750 /var/lib/tetra-pi
```

Jika `TETRA_PI_MCC_FILE` dalam backup masih menunjuk ke `/opt/tetra-pi-next`,
letakkan fail MCC pada path baharu yang kekal, contohnya
`/var/lib/tetra-pi/TETRA_mcc.txt`, kemudian kemas kini nilai tersebut dalam
`/etc/tetra-pi/dashboard.env`.

Semak konfigurasi dan kebergantungan sebelum memulakan apa-apa:

```sh
sudo tetra-pi --config /etc/tetra-pi/config.toml validate
sudo tetra-pi doctor
```

Nilai frekuensi, codec, ALSA, Icecast dan `sync_log_file` mestilah sepadan dengan
persekitaran produksi. Jangan guna placeholder `<SET_AUTHORIZED_FREQUENCY_HZ>`.

## 8. Sediakan dashboard production

`scripts/install.sh` tidak mencipta virtual environment Uvicorn atau
`dashboard.env`; kedua-duanya ialah komponen deployment production yang perlu
dipulihkan.

```sh
sudo python3 -m venv /opt/tetra-pi/venv
sudo /opt/tetra-pi/venv/bin/pip install --upgrade pip
sudo /opt/tetra-pi/venv/bin/pip install '/opt/tetra-pi-repo[dashboard]'
```

Gunakan semula `/etc/tetra-pi/dashboard.env` daripada backup. Fail itu mesti
mempunyai owner `root:tetra-pi` dan mod `0640`, dan tidak boleh di-commit ke Git.

## 9. Pulihkan perlindungan memori dashboard

Unit dashboard dalam `main` sudah mengandungi had cgroup. Pada Raspberry Pi 4,
pengawal memori kernel pula perlu diaktifkan melalui DTB. Production menggunakan
langkah ini dan ia memerlukan satu reboot.

```sh
cd /opt/tetra-pi-repo
sudo apt-get install -y device-tree-compiler
sudo bash scripts/enable-dashboard-memory-limit.sh
sudo reboot
```

Selepas reboot, semak bahawa pengawal memori aktif dan had keras 512 MB wujud:

```sh
grep -qw memory /sys/fs/cgroup/cgroup.controllers && echo memory-controller-ok
cat /sys/fs/cgroup/system.slice/tetra-pi-dashboard.service/memory.max
```

Nilai akhir mestilah `536870912`. Butiran dan rollback ada dalam
[`MEMORY-LIMITS.md`](MEMORY-LIMITS.md).

## 10. Hidupkan perkhidmatan

Dashboard hanya boleh dihidupkan selepas venv, `dashboard.env` dan data telah
dipulihkan.

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now tetra-pi-log-cleanup.timer
sudo systemctl enable --now tetra-pi-recovery.timer
sudo systemctl enable --now tetra-pi.service tetra-pi-events.service
sudo systemctl enable --now tetra-pi-dashboard.service
```

## 11. Sahkan pemasangan

```sh
systemctl is-active tetra-pi.service tetra-pi-events.service tetra-pi-dashboard.service tetra-pi-log-cleanup.timer tetra-pi-recovery.timer
curl -sS -o /dev/null -w 'dashboard-http=%{http_code}\n' http://127.0.0.1:8766/
sudo sqlite3 /var/lib/tetra-pi/dashboard.sqlite3 'PRAGMA quick_check;'
sudo tetra-pi status
sudo tetra-pi recovery-status
```

Semua unit mestilah `active`, HTTP mestilah `200` dan `quick_check` mestilah `ok`.
Endpoint API boleh memberi `401` tanpa sesi log masuk; itu normal.

Semak telemetri receiver:

```sh
sudo tail -n 5 /var/lib/tetra-pi/receiver-sync.log
sudo journalctl -u tetra-pi.service -b -n 100 --no-pager
sudo journalctl -u tetra-pi-dashboard.service -b -n 100 --no-pager
```

`receiver-sync.log` sepatutnya mengandungi timestamp dan jenis `sync` atau `lost`
sahaja. Dashboard sepatutnya memaparkan **LOCKED**, **STALE**, **NO LOCK** atau
**UNKNOWN** mengikut event terkini.

Untuk REC GSSI, pastikan allowlist dijana semula daripada pangkalan data:

```sh
sudo cat /var/lib/tetra-pi/TETRA_rec_gssi.txt
sudo find /var/lib/tetra-pi/raw-recordings -maxdepth 1 -type f -name '*.raw.ready' -printf '%f %s\n'
```

## Nota retention dan keselamatan

- Arkib `.raw.ready` dan MP3 disimpan bersama untuk proses semula, tetapi belum
  ada polisi pemadaman automatik. Pantau ruang cakera dan sediakan polisi arkib.
- Jangan hidupkan semula `receiver.log` penuh. Gunakan `sync_log_file` yang hanya
  menyimpan event sync yang telah ditapis.
- Jangan simpan `dashboard.env`, `icecast.env`, kata laluan atau data peribadi
  dalam Git.
- Hanya rakam dan edarkan panggilan jelas yang anda dibenarkan oleh undang-undang.

## Rollback

Jika pemasangan baharu gagal, pulihkan `/etc/tetra-pi` dan `/var/lib/tetra-pi`
daripada `/root/tetra-pi-backup`, kemudian pasang semula binary upstream lama
atau pulihkan imej kad SD/snapshot sistem. Untuk rollback tepat bagi production,
imej atau snapshot mesin lebih boleh dipercayai daripada checkout Git sahaja.
