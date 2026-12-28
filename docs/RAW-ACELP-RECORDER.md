# Rakaman raw ACELP mengikut GSSI

## Aliran kerja

1. Dashboard menyimpan pilihan REC dalam jadual SQLite `recording_groups`.
2. `RawRecordingService` membaca pilihan tersebut dan menulis allowlist atomik ke
   `/var/lib/tetra-pi/TETRA_rec_gssi.txt`.
3. Telive memuat semula allowlist secara berkala. Ia hanya menulis TRA 1380-byte
   kepada fail raw apabila usage mempunyai GSSI daripada D-SETUP, status
   encryption diketahui secara eksplisit sebagai `ENCR:0`, dan GSSI berada
   dalam allowlist.
4. Fail sementara ditutup apabila menerima D-RELEASE, apabila call ID/GSSI
   bertukar, apabila GSSI dikeluarkan daripada REC, atau selepas 180 saat tanpa
   TRA. Fail lengkap menggunakan akhiran `.raw.ready`.
5. Worker menggunakan `cdecoder`, `sdecoder` dan `ffmpeg` untuk menghasilkan
   MP3, kemudian mendaftarkan fail dalam jadual `recordings`. Fail raw
   disimpan bersama MP3 untuk proses semula.

## Prinsip keselamatan dan integriti

- Rakaman gagal secara tertutup: ENCR yang tiada/tidak diketahui atau bukan sifar
  tidak dirakam. `DECR` tidak digunakan untuk menentukan sama ada panggilan clear.
- Patch menangkap kedua-dua nama legacy (`DSETUPDEC`/`DCONNECTDEC`) dan nama
  yang benar-benar dihantar Telive (`D-SETUP`/`D-CONNECT`). `D-RELEASE` biasanya
  membawa `IDX:000` (`usage=0`), jadi slot aktif juga ditutup mengikut SSI.
- D-CONNECT tidak menggantikan GSSI yang dikenal pasti melalui D-SETUP.
- Worker tidak menyentuh playback Telive, `ps_record`, `ps_mute` atau
  `matchidx()`.
- Fail yang belum lengkap kekal sebagai `.tmp` dan tidak diproses.
- Tiada panggilan dibuat kepada fungsi timeout Telive yang mengubah keadaan
  playback/signalling.

## Keperluan runtime

- Dashboard SQLite mesti sudah mempunyai schema Tetra-pi.
- Direktori data mesti boleh ditulis oleh pengguna service `tetra-pi`.
- Codec `/tetra/bin/cdecoder`, `/tetra/bin/sdecoder` dan `ffmpeg` diperlukan.
- Worker berjalan bersama proses Telive yang diuruskan oleh `telive_pty`.

## Nota pengesahan

Ujian automatik meliputi penyegerakan allowlist dan idempotence/reverse skrip
patch. Pengesahan akhir rakaman sebenar masih memerlukan trafik clear yang
dikenal pasti, semakan fail raw, kejayaan decoder dan playback MP3 pada Pi.

## Build compatibility

The raw recorder patch is compiled in CI against the pinned Telive upstream commit
`c372b6c85f1b68a25ce746d0dde615756c108ee4`. The upstream build script applies the
patch only when its expected source anchors are present; if upstream changes those
anchors, the build stops rather than silently producing a partially patched binary.
When updating the Telive upstream revision, update the pinned CI source and verify
the patch against it before deploying to the Raspberry Pi.
## Penyimpanan dan pemulihan

Fail raw lengkap disimpan bersama MP3 untuk membolehkan pengekodan semula. Pada masa ini
worker tidak mempunyai polisi auto-retention bagi fail raw atau MP3; saiz storan akan
bertambah selagi rakaman diteruskan. Pantau ruang cakera dan tetapkan polisi arkib/pemadaman
sebelum penggunaan tanpa pengawasan. Jangan padam fail raw sebelum MP3 disahkan jika sumber
asal masih diperlukan untuk proses semula. Fail akhiran `.raw.tmp` menandakan rakaman yang
belum dimuktamadkan; jangan tukar kepada `.raw.ready` secara manual tanpa mengesahkan
integriti kandungannya.
