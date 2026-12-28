# Gatherly Backend

Backend **Gatherly** adalah REST API untuk aplikasi manajemen kegiatan internal Divisi IT, PT Kurasi Media Nusantara. Backend melayani seluruh alur kerja dari pengajuan ide kegiatan sampai evaluasi di Monthly Meeting, dan dipakai oleh frontend Vue di folder `../frontend`.

- Framework: **FastAPI** (Python)
- Database: **MySQL 8** via **SQLAlchemy 2** + **PyMySQL**
- Autentikasi: **JWT** (HS256, Bearer token) + hash password **bcrypt**
- Validasi: **Pydantic v2**
- Dokumentasi interaktif: **Swagger UI** di `/docs`

Base URL semua endpoint: `http://127.0.0.1:8000/api/v1`

## Struktur folder

```
backend/
  app/
    main.py       # Aplikasi FastAPI, CORS, /docs, /api/health, daftar tag Swagger
    db.py         # Koneksi MySQL dari .env, SessionLocal, get_db()
    models.py     # 12 tabel SQLAlchemy (roles, users, events, ...)
    schemas.py    # Validasi input Pydantic
    security.py   # bcrypt, JWT, current_user, require_pm, require_admin
    routes.py     # Semua endpoint /api/v1 beserta aturan bisnisnya
  .env            # Kredensial DB dan JWT (tidak di-commit)
  .env.example    # Contoh isi .env
  requirements.txt
  pytest.ini
```

## Cara menjalankan

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env       # lalu isi DATABASE_URL dan JWT_SECRET
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Isi `.env`:

```env
DATABASE_URL=mysql+pymysql://USER:PASSWORD@HOST:PORT/NAMA_DATABASE?charset=utf8mb4
JWT_SECRET=ganti-dengan-rahasia-panjang-acak
JWT_EXPIRE_HOURS=12
CORS_ORIGINS=http://localhost:5173
```

- Jika URL dari provider berbentuk `mysql://...`, `app/db.py` otomatis mengubahnya menjadi `mysql+pymysql://...`.
- Database harus sudah berisi tabel Gatherly (lihat bagian Database di bawah). Backend tidak membuat tabel otomatis.
- Buka `http://127.0.0.1:8000/docs` untuk Swagger UI, atau `/api/openapi.json` untuk spesifikasi OpenAPI.
- Frontend Vite mem-proxy `/api` ke `http://127.0.0.1:8000`, jadi dari browser cukup akses `http://127.0.0.1:5173`.

## Peran pengguna

Ada 4 peran di tabel `roles`:

| Peran | Kode di API | Kewenangan utama |
| --- | --- | --- |
| Employee | `Employee` | Mengajukan proposal, mengikuti voting PIC, melihat kegiatan, melaporkan ketidakhadiran, melihat kehadiran sendiri |
| PIC | `PIC` | Semua kewenangan Employee, ditambah menyusun rencana, mengumumkan kegiatan, mengelola kehadiran, membuat laporan dan evaluasi untuk kegiatan yang dipimpinnya |
| Product Manager | `Product Manager` | Meninjau proposal dan rencana, membuka/menutup pemilihan PIC dan menetapkan PIC, melihat semua kegiatan, kehadiran, laporan, dan evaluasi |
| Administrator | `Administrator` | Mengelola pengguna dan peran. Tidak membuat proposal, tidak memutuskan persetujuan, tidak mengelola kehadiran/laporan |

Semua pengguna aktif (termasuk Product Manager dan Administrator) otomatis menjadi panitia dan dianggap hadir saat proposal disetujui.

## Autentikasi

1. `POST /auth/login` dengan `{ "email": "...", "password": "..." }` (email tidak peka huruf besar/kecil).
2. Respons berisi `token` JWT dan objek `pengguna` (`id`, `nama`, `email`, `subteam`, `peran`, `inisial`, `aktif`, `terakhir_masuk`).
3. Kirim token di header: `Authorization: Bearer <token>`.
4. Token berlaku `JWT_EXPIRE_HOURS` jam (default 12). Jika tidak valid/kedaluwarsa atau akun dinonaktifkan, API membalas `401`.
5. Akun nonaktif tidak bisa login (`403`).

Di Swagger UI, klik tombol **Authorize** lalu tempel token untuk mencoba endpoint yang butuh login.

## Alur bisnis lengkap

Alur utama Gatherly:

```
Employee             Product Manager          PIC / Panitia
   |                        |                        |
   |-- ajukan proposal ---->|                        |
   |                        |-- setujui?             |
   |                        |   ya -> semua aktif jadi panitia
   |                        |-- buka pemilihan PIC ->|
   |<- voting / sukarela ---|                        |
   |                        |-- tetapkan PIC ------->|
   |                        |                        |-- susun rencana --> PM tinjau
   |                        |<-- rencana revisi/Setuju
   |                        |                        |-- umumkan manual (Telegram)
   |                        |                        |-- panitia lapor ketidakhadiran
   |                        |                        |-- finalisasi rekap kehadiran
   |                        |                        |-- isi laporan & evaluasi
   |                        |<-- laporan Final (kegiatan SELESAI)
```

Penjelasan tiap tahap:

### Tahap 1: Proposal kegiatan (Employee / PIC)

- `POST /events` membuat proposal baru berstatus `Draft`, tahap `PROPOSAL`. Administrator tidak boleh membuat proposal (`403`).
- Field: `judul` (min 3 karakter), `deskripsi` (min 10 karakter), `estimasi_tanggal`, `anggaran`, `lokasi`.
- Proposals hanya terlihat oleh pengaju dan Product Manager (`GET /events?scope=proposal`).
- Pengaju dapat mengubah proposal saat status `Draft` atau `Perlu Revisi` (`PATCH /events/{id}`), menghapus saat `Draft` (`DELETE /events/{id}`), lalu mengajukan (`POST /events/{id}/submit`).
- Submit mengubah status menjadi `Menunggu Persetujuan` dan membuat baris di tabel `approvals` tahap `PROPOSAL`.
- Jika ditolak, status `Ditolak`. Jika diminta revisi, status `Perlu Revisi` dan pengaju bisa memperbaiki lalu submit ulang (membuat pengajuan persetujuan baru).
- Hanya Product Manager yang dapat memutuskan (`POST /approvals/{id}/decision`). Catatan wajib diisi untuk `TOLAK` dan `REVISI`.

### Tahap 2: Persetujuan proposal dan pembentukan panitia

Saat Product Manager memilih `SETUJUI` pada approval tahap `PROPOSAL`:

- Status kegiatan menjadi `Disetujui`.
- Tahap kegiatan berpindah dari `PROPOSAL` ke `PEMILIHAN_PIC`.
- Semua pengguna aktif otomatis dimasukkan ke tabel `event_committees` sebagai panitia.
- Kegiatan mulai terlihat di `GET /events?scope=kegiatan` untuk semua pengguna yang login.

### Tahap 3: Pemilihan PIC

Hanya Product Manager yang dapat membuka sesi, menutup sesi, dan menetapkan PIC.

- `POST /events/{id}/pic-selection` membuka sesi dengan `metode`:
  - `VOTING`: semua anggota aktif boleh memilih satu kandidat. Jika `batas_waktu` kosong, otomatis 3 hari dari sekarang.
  - `SUKARELA`: anggota mendaftarkan diri sendiri sebagai kandidat, lalu Product Manager menutup sesi dengan memilih kandidat.
  - `PENUNJUKAN_LANGSUNG`: tanpa pendaftaran kandidat; Product Manager langsung menetapkan PIC lewat `POST /events/{id}/pic-selection/appoint` dengan `{ "user_id": ... }`.
- Hanya boleh ada satu sesi terbuka per kegiatan. Sesi `PENUNJUKAN_LANGSUNG` tidak bisa ditutup lewat endpoint `close`; gunakan `appoint`.
- Kandidat:
  - `POST /events/{id}/pic-selection/candidates` dengan `{ "user_id"?: ..., "pernyataan"?: ... }`.
  - Untuk `VOTING` dan `SUKARELA`, non-PM hanya bisa mendaftarkan dirinya sendiri (`sumber` = `SUKARELA`); PM boleh mengusulkan siapa pun (`sumber` = `DIUSULKAN`).
- Voting:
  - `POST /events/{id}/pic-selection/candidates/{candidate_id}/vote` menyimpan atau mengganti suara (satu suara per anggota per sesi, boleh diubah selama sesi terbuka dan belum lewat batas waktu).
  - `DELETE /events/{id}/pic-selection/vote` menghapus suara sendiri.
  - Jumlah suara hanya terlihat oleh Product Manager, atau setelah sesi `SELESAI`.
- Penutupan sesi:
  - `POST /events/{id}/pic-selection/close` dengan `{ "candidate_id"?: ... }`.
  - Jika `candidate_id` diisi, kandidat itu yang ditetapkan. Jika tidak: satu-satunya kandidat otomatis menang; pada `VOTING` pemenang adalah suara terbanyak, dan jika seri harus memilih `candidate_id` secara eksplisit.
- Setelah PIC ditetapkan: `events.pic_user_id` terisi, tahap kegiatan menjadi `RENCANA`, sesi menjadi `SELESAI`.

### Tahap 4: Rencana kegiatan (PIC)

- Hanya PIC kegiatan yang boleh membuat, mengubah, dan mengajukan rencana (`ensure_pic`).
- Rencana disimpan berversi di `event_plans` (`version` naik setiap rencana baru).
- `POST /events/{id}/plans` membuat rencana `Draft` (hanya boleh jika tidak ada rencana berstatus `Draft`, `Menunggu Persetujuan`, atau `Disetujui`).
- `PATCH /events/{id}/plans/{plan_id}` hanya untuk rencana `Draft`.
- Validasi: `selesai` harus setelah `mulai`, `lokasi` minimal 2 karakter, `agenda` minimal 10 karakter, `anggaran` >= 0.
- `POST /events/{id}/plans/{plan_id}/submit` mengubah status menjadi `Menunggu Persetujuan` dan membuat approval tahap `RENCANA`.
- Product Manager memutuskan lewat endpoint yang sama (`POST /approvals/{id}/decision`):
  - `SETUJUI` -> rencana `Disetujui`.
  - `REVISI` -> rencana `Perlu Revisi`; PIC membuat versi rencana baru (`POST /plans`) lalu submit ulang.
  - `TOLAK` -> rencana `Ditolak`.
- Rencana tidak bisa diubah setelah kegiatan diumumkan.

### Tahap 5: Pengumuman manual lewat Telegram (PIC)

- `GET /events/{id}/announcement` mengembalikan teks pengumuman siap salin (tanggal, waktu, lokasi, PIC, agenda, imbauan ketidakhadiran) dan flag `dapat_diumumkan`.
- PIC menyalin teks dan mengirimnya sendiri ke grup Telegram (backend tidak terhubung ke Telegram).
- Setelah terkirim, PIC memanggil `POST /events/{id}/announcement/acknowledge`:
  - Syarat: rencana terbaru sudah `Disetujui` dan belum pernah diumumkan.
  - Efek: `announced_at` terisi, tahap kegiatan menjadi `DIUMUMKAN`.
- Kehadiran dan laporan baru aktif setelah `announced_at` terisi (sebelumnya `409`).

### Tahap 6: Kehadiran

- Semua panitia (semua pengguna aktif) default berstatus `HADIR`. Tabel `attendances` hanya menyimpan yang tidak hadir.
- `GET /attendance` menampilkan kegiatan yang sudah diumumkan beserta status kehadiran milik pengguna yang login.
- `PUT /events/{id}/attendance/me` dengan `{ "alasan": "...", "catatan"?: "..." }` menyatakan tidak hadir.
- `DELETE /events/{id}/attendance/me` membatalkan ketidakhadiran (kembali hadir).
- Alasan yang valid: `SAKIT`, `CUTI`, `DINAS_LUAR`, `KEPERLUAN_PRIBADI`, `LAINNYA`.
- Ketidakhadiran masih bisa diubah atau dibatalkan sampai PIC memfinalisasi rekap.
- `GET /events/{id}/attendance`:
  - Semua yang berhak melihat kegiatan mendapat status sendiri (`saya`) dan ringkasan agregat (`ringkasan`: total, hadir, tidak hadir).
  - Daftar lengkap anggota (`daftar`) hanya untuk PIC kegiatan dan Product Manager.
- Koreksi oleh PIC: `PATCH /events/{id}/attendance/{user_id}` dengan `{ "status": "HADIR" | "TIDAK_HADIR", "alasan"?: ..., "catatan"?: ... }`.
- Finalisasi: `POST /events/{id}/attendance/finalize` (PIC).
  - Mengunci perubahan kehadiran.
  - Membuat draft laporan kegiatan bila belum ada, dengan rekap ketidakhadiran otomatis.
- Ekspor CSV: `GET /events/{id}/attendance/export` (PIC atau Product Manager).

### Tahap 7: Laporan, evaluasi, dan penutupan

- Laporan hanya dapat dilihat dan disunting oleh PIC kegiatan dan Product Manager.
- `PUT /events/{id}/report` (PIC) menyimpan `ringkasan`, `rekap_ketidakhadiran`, `tautan_dokumentasi`. Tidak bisa diubah jika laporan sudah `Final`.
- `POST /events/{id}/report/finalize` (PIC) mensyaratkan `ringkasan` tidak kosong, mengubah status laporan menjadi `Final`, dan tahap kegiatan menjadi `SELESAI`.
- Evaluasi Monthly Meeting diisi PIC lewat `PUT /events/{id}/evaluation`:
  - `ringkasan_diskusi`, `catatan_perbaikan`, `tanggal_monthly_meeting` (opsional).
  - Product Manager dapat melihat, tidak mengubah.
- `GET /reports` menampilkan daftar kegiatan yang sudah diumumkan beserta status laporannya. Product Manager melihat semua; PIC hanya kegiatan yang dipimpinnya; peran lain mendapat daftar kosong.
- `GET /events/{id}/report` mengembalikan `kegiatan`, `laporan`, `evaluasi`, `ringkasan_kehadiran`, `daftar_tidak_hadir`, `rekap_otomatis`, dan `izin` (`sunting`, `sunting_evaluasi`, `finalkan`).

## Status dan perpindahannya

**Kegiatan (`events.status` dan `events.stage`)**

| Field | Nilai | Kapan |
| --- | --- | --- |
| `status` | `Draft` | Proposal baru dibuat |
| `status` | `Menunggu Persetujuan` | Proposal diajukan |
| `status` | `Perlu Revisi` | PM meminta revisi proposal |
| `status` | `Perlu Revisi` / `Ditolak` / `Disetujui` | Hasil keputusan PM atas proposal |
| `stage` | `PROPOSAL` | Sebelum proposal disetujui |
| `stage` | `PEMILIHAN_PIC` | Proposal disetujui, PIC belum ditetapkan |
| `stage` | `RENCANA` | PIC ditetapkan, menyusun dan mereview rencana |
| `stage` | `DIUMUMKAN` | PIC menandai pengumuman sudah dikirim |
| `stage` | `SELESAI` | Laporan kegiatan difinalisasi |

**Rencana (`event_plans.status`)**: `Draft` -> `Menunggu Persetujuan` -> `Disetujui` / `Perlu Revisi` / `Ditolak`. Revisi diselesaikan dengan membuat versi baru.

**Pemilihan PIC (`pic_selections.status`, `method`)**: `DIBUKA` -> `SELESAI`. Metode: `VOTING`, `SUKARELA`, `PENUNJUKAN_LANGSUNG`.

**Laporan (`event_reports.status`)**: `Draft` -> `Final`. Sebelum ada laporan, API mengembalikan status `Belum dibuat`.

**Persetujuan (`approvals`)**: `stage` = `PROPOSAL` atau `RENCANA`; `status` = `Menunggu Persetujuan`, `Disetujui`, `Perlu Revisi`, `Ditolak`. Keputusan API: `SETUJUI`, `TOLAK`, `REVISI`.

**Kehadiran (`attendances`)**: baris hanya ada untuk `TIDAK_HADIR`; tidak ada baris berarti `HADIR`.

## Daftar endpoint per kelompok

Semua path di bawah diawali `/api/v1`, kecuali health (`/api/health`). Kolom Akses: `Publik` (tanpa token), `Login` (semua peran yang login), `Admin`, `PM`, `PIC`.

### Auth

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| POST | `/auth/login` | Publik | Login email + password, mengembalikan JWT dan profil |
| GET | `/auth/me` | Login | Profil pengguna yang sedang masuk |

### Pengguna

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| GET | `/roles` | Login | Daftar peran yang tersedia |
| GET | `/users?q=&peran=` | Admin | Cari dan filter pengguna |
| POST | `/users` | Admin | Tambah pengguna (`nama`, `email`, `subteam`, `peran`, `password` min 8) |
| PATCH | `/users/{user_id}` | Admin | Ubah nama, subteam, atau status aktif |
| PATCH | `/users/{user_id}/role` | Admin | Ubah peran pengguna |

### Kegiatan

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| GET | `/events?scope=kegiatan\|proposal` | Login | Daftar kegiatan yang sudah disetujui, atau daftar proposal milik sendiri/PM |
| POST | `/events` | Login (bukan Admin) | Buat proposal baru (`Draft`) |
| GET | `/events/{event_id}` | Login (berhak) | Detail kegiatan, rencana, panitia, riwayat persetujuan, pemilihan PIC, izin aksi |
| PATCH | `/events/{event_id}` | Pengaju | Ubah proposal saat `Draft` atau `Perlu Revisi` |
| DELETE | `/events/{event_id}` | Pengaju | Hapus proposal `Draft` |
| POST | `/events/{event_id}/submit` | Pengaju | Ajukan proposal ke Product Manager |

### Persetujuan

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| GET | `/approvals?status=menunggu` | PM | Antrean menunggu tinjauan, atau riwayat bila `status` bukan `menunggu` |
| GET | `/approvals/{approval_id}` | PM | Detail satu dokumen persetujuan |
| POST | `/approvals/{approval_id}/decision` | PM | Putuskan `SETUJUI`, `TOLAK`, atau `REVISI` dengan `catatan` |

### Pemilihan PIC

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| GET | `/pic-selections` | Login | Daftar sesi pemilihan yang sedang berjalan |
| GET | `/events/{event_id}/pic-selection` | Login (berhak) | Detail sesi pemilihan sebuah kegiatan |
| POST | `/events/{event_id}/pic-selection` | PM | Buka sesi (`metode`, `batas_waktu` opsional) |
| POST | `/events/{event_id}/pic-selection/candidates` | Login | Tambah kandidat |
| POST | `/events/{event_id}/pic-selection/candidates/{candidate_id}/vote` | Login | Beri atau ganti suara (khusus `VOTING`) |
| DELETE | `/events/{event_id}/pic-selection/vote` | Login | Batalkan suara sendiri |
| POST | `/events/{event_id}/pic-selection/appoint` | PM | Tetapkan PIC langsung (`user_id`) |
| POST | `/events/{event_id}/pic-selection/close` | PM | Tutup sesi dan tetapkan pemenang (`candidate_id` opsional) |

### Rencana & Kepanitiaan

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| GET | `/events/{event_id}/plans` | Login (berhak) | Riwayat versi rencana |
| POST | `/events/{event_id}/plans` | PIC | Buat rencana versi baru (`Draft`) |
| PATCH | `/events/{event_id}/plans/{plan_id}` | PIC | Ubah rencana `Draft` |
| POST | `/events/{event_id}/plans/{plan_id}/submit` | PIC | Ajukan rencana ke Product Manager |
| GET | `/events/{event_id}/committees` | Login (berhak) | Daftar panitia kegiatan |

### Pengumuman

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| GET | `/events/{event_id}/announcement` | Login (berhak) | Teks pengumuman manual dan status kesiapan |
| POST | `/events/{event_id}/announcement/acknowledge` | PIC | Tandai pengumuman sudah dikirim, tahap jadi `DIUMUMKAN` |

### Kehadiran

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| GET | `/attendance` | Login | Daftar kegiatan yang sudah diumumkan + status kehadiran sendiri |
| GET | `/events/{event_id}/attendance` | Login (berhak) | Detail kehadiran (daftar lengkap hanya PIC/PM) |
| PUT | `/events/{event_id}/attendance/me` | Login (panitia) | Sampaikan ketidakhadiran |
| DELETE | `/events/{event_id}/attendance/me` | Login (panitia) | Batalkan ketidakhadiran |
| PATCH | `/events/{event_id}/attendance/{user_id}` | PIC | Koreksi kehadiran anggota |
| POST | `/events/{event_id}/attendance/finalize` | PIC | Kunci rekap dan buat draft laporan |
| GET | `/events/{event_id}/attendance/export` | PIC, PM | Unduh rekap CSV |

### Laporan & Evaluasi

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| GET | `/reports` | Login | Daftar laporan (PM semua, PIC miliknya sendiri) |
| GET | `/events/{event_id}/report` | PIC, PM | Detail laporan, evaluasi, ringkasan kehadiran, izin |
| PUT | `/events/{event_id}/report` | PIC | Simpan laporan (`ringkasan`, `rekap_ketidakhadiran`, `tautan_dokumentasi`) |
| POST | `/events/{event_id}/report/finalize` | PIC | Finalisasi laporan, tahap jadi `SELESAI` |
| GET | `/events/{event_id}/evaluation` | PIC, PM | Ambil catatan evaluasi Monthly Meeting |
| PUT | `/events/{event_id}/evaluation` | PIC | Simpan catatan evaluasi |

### Dashboard dan Sistem

| Method | Path | Akses | Fungsi |
| --- | --- | --- | --- |
| GET | `/dashboard` | Login | Ringkasan sesuai peran: `fokus`, `statistik`, `aktivitas`, `agenda`, `antrean` (PM), `proposal_saya` |
| GET | `/api/health` | Publik | Cek status layanan (`{"status": "ok"}`) |

## Aturan akses dan kesalahan

- Siapa yang boleh melihat detail kegiatan: Product Manager, pengaju proposal, PIC kegiatan, atau siapa pun yang login setelah proposal disetujui (`status = Disetujui` dan `stage != PROPOSAL`).
- Selain itu, `GET /events/{event_id}` dan endpoint turunannya membalas `403`.
- Format error selalu `{"detail": "pesan dalam Bahasa Indonesia"}`. Validasi Pydantic membalas `422` dengan daftar kesalahan.
- Kode status umum: `401` belum login/token kedaluwarsa, `403` akses ditolak, `404` data tidak ditemukan, `409` konflik aturan bisnis (misal voting sudah ditutup atau rekap sudah difinalisasi), `422` input tidak valid.
- Waktu disimpan sebagai datetime lokal tanpa zona waktu (WIB), dikirim dalam format ISO `YYYY-MM-DDTHH:MM:SS`.
- Anggaran dalam Rupiah (integer).

## Database

Database MySQL 8 dengan 12 tabel:

| Tabel | Isi |
| --- | --- |
| `roles` | 4 peran pengguna |
| `users` | Akun, hash password, subteam, peran, status aktif, waktu login terakhir |
| `events` | Proposal dan kegiatan (status, tahap, pengaju, PIC, waktu pengumuman, waktu finalisasi kehadiran) |
| `event_plans` | Versi rencana kegiatan (waktu, lokasi, anggaran, agenda, status) |
| `approvals` | Riwayat persetujuan proposal dan rencana |
| `pic_selections` | Sesi pemilihan PIC (metode, status, batas waktu) |
| `pic_candidates` | Kandidat PIC per sesi |
| `pic_votes` | Suara per anggota (unik per sesi per pemilih) |
| `event_committees` | Panitia kegiatan (unik per kegiatan per pengguna) |
| `attendances` | Catatan ketidakhadiran (unik per kegiatan per pengguna) |
| `event_reports` | Laporan kegiatan (satu per kegiatan) |
| `event_evaluations` | Catatan evaluasi Monthly Meeting (satu per kegiatan) |

Backend tidak menyediakan file seed atau migrasi otomatis; skema dan akun administrator sudah tersedia di database. Untuk lingkungan baru, siapkan tabel dari dump SQL skema yang sama, lalu isi akun Administrator lewat SQL atau buat pengguna dengan peran Administrator.

## Catatan pengembangan

- `requirements.txt` berisi dependensi runtime dan `pytest`/`httpx` untuk pengujian.
- Tidak ada integrasi Telegram otomatis: pengumuman disalin manual oleh PIC.
- Tidak ada payment gateway, ticketing publik, booking ruangan, atau chatbot.
- Perbandingan rencana vs realisasi pada laporan belum menyimpan angka realisasi terpisah; laporan dinilai "Sesuai" setelah difinalisasi.
