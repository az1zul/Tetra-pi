# Groups, penemuan GSSI dan keserasian TTT

Dokumen ini menerangkan maksud data dan tingkah laku tab **Groups** dalam
dashboard Tetra-pi. Ia juga merekodkan bahagian mana yang mempengaruhi runtime
dan bahagian mana yang hanya metadata keserasian TTT.

## Medan group

| Medan | Maksud dan kesan runtime |
|---|---|
| GSSI | ID kumpulan TETRA. Menjadi kunci utama bersama MCC dan MNC. |
| MCC / MNC | Kod rangkaian bagi GSSI tersebut. |
| Alias | Nama paparan group. Hanya alias dipaparkan; jika kosong dashboard menunjukkan `—`. Negara MCC tidak digaulkan ke nama group. |
| Priority | Metadata TTT bernilai 0–9. Disimpan dan dieksport ke TTT, tetapi **tidak digunakan oleh audio mixer**. |
| Lockout skip | Metadata TTT `True`/`False`. Disimpan dan dieksport, tetapi runtime Tetra-pi belum melaksanakan logik lockout. Dipaparkan dalam Edit sahaja. |
| Last seen | Masa terakhir `D-SETUP` bagi group itu diproses oleh event collector. |
| First seen | Masa kali pertama GSSI tidak dikenali ditemui secara automatik. Nilainya tidak ditulis semula selepas itu. |
| REC | Pilihan rakaman bagi GSSI. Nilai disimpan dalam `recording_groups` dan dipaparkan dalam Edit sahaja. |

## Priority, lockout dan pemilihan audio

Priority pada group **bukan** priority pemain audio. `MultiUsageAudio` memilih
sehingga dua usage mengikut ketibaan: usage pertama mendapat Left dan usage
kedua mendapat Right. Usage ketiga yang serentak tidak dipilih berdasarkan
priority group.

Kolum Priority pada tab Calls berasal daripada medan Telive dan bukan nilai
Priority group. Lockout skip juga tidak mengubah pemilihan usage, playback atau
REC.

Kedua-dua medan dikekalkan kerana ia sebahagian daripada format TTT. Priority
boleh diedit terus dalam jadual, manakala REC enabled dan Lockout skip tersedia
di dalam borang Edit tanpa memenuhi jadual utama.

## Last seen dan penanda NEW

Setiap `D-SETUP` yang membawa SSI group akan:

1. mencipta baris group jika GSSI/MCC/MNC belum wujud;
2. menetapkan `first_seen` dan `last_seen` untuk group baharu;
3. mengemas kini `last_seen` untuk group sedia ada;
4. membolehkan call semasa dipadankan dengan group tersebut;
5. menambah group baharu ke allowlist REC supaya call jelas terus direkodkan.

Migrasi pangkalan data mengisi `last_seen` lama daripada `MAX(calls.started_at)`
bagi pemasangan yang telah mempunyai sejarah panggilan. Group yang diimport
tetapi belum pernah didengar kekal `—`.

Lencana **NEW** dikira secara dinamik: `first_seen` mesti jatuh pada tarikh
kalendar semasa Raspberry Pi. Lencana hilang selepas tarikh bertukar tanpa perlu
membersihkan pangkalan data. Group yang diimport atau ditambah manual sebelum
ini mempunyai `first_seen = NULL`, jadi ia tidak ditanda NEW secara palsu.

## Mengapa hanya D-SETUP mencipta group

Log Telive production menunjukkan peranan berbeza:

```text
FUNC:D-CONNECT SSI:01313017 IDX:011 IDT:6 ENCR:0
FUNC:D-SETUP   SSI:00090631 IDX:011 IDT:6 ENCR:0
```

`D-SETUP` membawa GSSI group (`90631`), manakala `D-CONNECT` membawa ISSI radio
individu (`1313017`). Oleh sebab itu auto-discovery hanya menggunakan
`D-SETUP`. Memasukkan semua identiti sebagai group akan mencemarkan jadual
dengan ISSI radio.

Jika MCC/MNC belum diketahui, nilai terkini daripada `NETINFO1` digunakan. Bila
GSSI yang sama diterima semula, hanya `last_seen` dikemas kini; alias, priority
dan pilihan lockout pengguna tidak ditimpa. Group automatik yang dipadam boleh
dicipta semula jika `D-SETUP` yang sama diterima lagi.

## ISSI, GSSI dan alias global

Fail TTT TETRA_SSI.txt menggunakan enam medan:

    ISSI;GSSI;MCC;MNC;Alias;Last seen

Dalam format tersebut, GSSI ialah pemetaan kumpulan TTT bagi ISSI, bukan
identiti kedua bagi radio. Sebab itu satu ISSI boleh mempunyai beberapa baris
apabila ia dipetakan kepada beberapa GSSI. Lajur **GSSI (TTT)** dalam tab Users
memaparkan pemetaan itu supaya data kekal serasi dengan import dan export TTT.

Alias pula ialah sifat global bagi ISSI. Menyimpan alias melalui dashboard atau
mengimport TETRA_SSI.txt mengemas kini alias untuk semua baris pemetaan ISSI
yang sama. Panggilan, timeslot dan rakaman menggunakan alias tersebut
berdasarkan ISSI tanpa memerlukan GSSI, MCC atau MNC baris tersebut sepadan.
Jika fail import mengandungi beberapa alias bukan kosong untuk ISSI yang sama,
nilai bukan kosong terakhir dalam fail digunakan. Jika alias dikosongkan,
semua pemetaan bagi ISSI tersebut dikosongkan.

Semasa startup, pangkalan data lama diselaraskan tanpa menukar skema. Jika satu
ISSI mempunyai alias bercanggah, alias daripada pemetaan dengan last_seen
terbaharu dijadikan nilai global; jika tarikh sama atau tidak dapat dibaca,
baris yang terkemudian menjadi penentu. Selepas migrasi, mengedit alias pada
mana-mana baris akan mengemas kini semua pemetaan ISSI tersebut.

## REC

Kolum REC tidak dipaparkan dalam jadual utama. Nilai REC masih disimpan dalam
`recording_groups`, boleh ditukar melalui checkbox **REC enabled** semasa Edit
atau Add group, dan dieksport sebagai `TETRA_rec_gssi.txt`. Pilihan ini digunakan
untuk allowlist raw recorder. API batch `POST /api/groups/record-batch` dikekalkan
untuk keserasian, tetapi tiada lagi checkbox pukal pada paparan jadual.

Ketika GSSI yang tidak dikenali pertama kali ditemui melalui `D-SETUP`, REC
enabled diaktifkan secara automatik untuk GSSI tersebut. Pilihan REC bagi group
sedia ada tidak ditukar secara automatik. Pengguna boleh menyahaktifkan REC
melalui Edit jika rakaman group itu tidak dikehendaki.

## Alias, carian dan sorting

Lajur Alias memaparkan alias group atau `—`. Medan negara MCC tidak ditunjukkan
dalam jadual Groups.

Tajuk berikut boleh diklik untuk sorting menaik atau menurun:

- **GSSI** — perbandingan nombor, bukan string;
- **Last seen** — klik pertama memaparkan yang terbaharu dahulu;
- **Alias** — perbandingan teks tanpa mengira huruf besar/kecil.

Nilai kosong bagi Last seen dan Alias sentiasa diletakkan di bawah. Carian
menapis GSSI, alias, MCC dan MNC sebelum sorting.

## Edit inline

Klik **Edit** membuka borang terus di bawah baris yang sama. Pengguna boleh
mengubah GSSI, MCC, MNC, alias, priority, REC enabled dan lockout skip kemudian
memilih **Save changes** atau **Cancel**. Baris tidak berpindah ke panel bawah
dan kedudukan sorting semasa dikekalkan.

Jika identiti GSSI/MCC/MNC ditukar, rekod lama dipadam selepas rekod baharu
disimpan dan nilai REC akhir mengikut checkbox dalam borang. Butang **+ Add
group** menggunakan borang bawah kerana belum ada baris sedia ada untuk
dikembangkan.

## Format TETRA_GSSI.txt

Fail TTT menggunakan enam medan dipisahkan titik koma:

```text
GSSI;MCC;MNC;Alias;Priority;LockoutSkip
90611;502;321;ATC-OPS;2;True
90631;502;321;AFRS;8;False
```

Peraturan:

- GSSI, MCC dan MNC mesti digit perpuluhan;
- Priority mesti integer 0 hingga 9;
- LockoutSkip mesti `True` atau `False`;
- alias boleh kosong, maksimum 30 aksara, dan tidak boleh mengandungi `;` atau
  `|`;
- kombinasi GSSI/MCC/MNC mesti unik;
- baris kosong diabaikan dan hujung baris CRLF atau LF diterima.

Group yang ditemui secara automatik tetapi belum diberi alias dieksport dengan
alias kosong, contohnya:

```text
90699;502;321;;0;False
```

`first_seen`, `last_seen`, negara MCC dan status runtime lain tidak dimasukkan
ke `TETRA_GSSI.txt`; format kekal serasi dengan TTT. Import GSSI dan SSI menggunakan upsert; rekod sedia ada yang tiada dalam fail tidak dipadam secara pukal. Import REC GSSI menggantikan keseluruhan recording_groups allowlist, bukannya merge. Import MCC, status-code dan unknown-protocol juga menggantikan jadual rujukan masing-masing. Semua fail yang dipilih divalidasi dahulu dan import dilaksanakan dalam satu transaksi. Fail yang tidak dipilih tidak diubah. Buat export/backup REC sebelum mengimport fail REC jika pilihan rakaman sedia ada perlu dikekalkan. Export menyediakan fail
individu serta pek ZIP bagi semua fail TTT yang diurus.

## Keperluan operasi

- `tetra-pi-events.service` mesti aktif untuk penemuan dan `last_seen`.
- Penanda NEW mengikut zon waktu sistem Raspberry Pi.
- Pilihan REC akhirnya mencerminkan allowlist yang digunakan oleh raw recorder.
- Priority dan Lockout skip tidak boleh dianggap sebagai kawalan keselamatan atau
  kawalan pemilihan audio.
