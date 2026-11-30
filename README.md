<div align="center">
  <img src="static/img/logo.svg" alt="StockFlow logo" width="72" height="72">
  <h1>StockFlow</h1>
  <p><strong>Stok rapi, jualan lancar.</strong></p>
  <p>Aplikasi web untuk mengelola persediaan barang — catat stok masuk dan keluar, pantau barang menipis, dan lihat laporan inventaris dalam satu dashboard.</p>

  <p>
    <a href="https://stockflow.meyzel.my.id/"><strong>Live Demo</strong></a> ·
    <a href="#fitur">Fitur</a> ·
    <a href="#coba-langsung">Coba Langsung</a> ·
    <a href="#jalankan-lokal">Jalankan Lokal</a>
  </p>

  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="Flask" src="https://img.shields.io/badge/Flask-3.x-111827?style=flat-square&logo=flask&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-Database-003B57?style=flat-square&logo=sqlite&logoColor=white">
  <img alt="Tests" src="https://img.shields.io/badge/Tests-16%20passing-22c55e?style=flat-square">
</div>

---

## Fitur

| Fitur | Yang bisa dilakukan |
| --- | --- |
| Dashboard | Total produk, nilai persediaan, stok menipis, grafik pergerakan stok 14 hari, dan distribusi kategori. |
| Produk | Tambah, edit, dan arsipkan produk dengan SKU unik per pemilik. |
| Cari & filter | Cari nama atau SKU, filter kategori dan status stok, lengkap dengan pagination. |
| Stok masuk & keluar | Catat perubahan stok dengan validasi jumlah — stok tidak akan pernah negatif. |
| Riwayat & ekspor CSV | Setiap perubahan stok tercatat (stok sebelum dan sesudah), bisa diunduh sebagai CSV. |
| Laporan | Nilai persediaan, aktivitas stok 30 hari, dan ringkasan per kategori. |
| Akun & keamanan | Login dengan password ter-hash, proteksi CSRF, rate limit login, dan header keamanan. |
| Tampilan | Responsif di HP dan PC, mode terang/gelap. |

## Coba langsung

Buka **[stockflow.meyzel.my.id](https://stockflow.meyzel.my.id/)** dan masuk dengan akun demo:

| | |
| --- | --- |
| Email | `demo@stockflow.local` |
| Password | `Demo12345!` |

Akun demo hanya untuk coba-coba: datanya fiktif, terpisah dari data pengguna lain, direset berkala, dan tidak bisa mengarsipkan produk.

## Jalankan lokal

```bash
git clone https://github.com/Jhofanny/stockflow.git
cd stockflow

python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1
# macOS / Linux: source .venv/bin/activate

pip install -r requirements.txt
python -m flask --app app init-db --seed-demo
python -m flask --app app run
```

Buka **[http://127.0.0.1:5000](http://127.0.0.1:5000)** di browser.

Perintah `init-db --seed-demo` membuat tabel dan akun demo beserta contoh produk. Tanpa `--seed-demo`, hanya tabel yang dibuat. Mode debug hanya untuk pengembangan lokal (`FLASK_DEBUG=1`).

## Tech stack

Python · Flask · Flask-SQLAlchemy · SQLite (lokal) / PostgreSQL (hosting) · Jinja2 · Chart.js · Lucide · Gunicorn · unittest

## Struktur proyek

```text
stockflow/
├── app.py               # Model, routes, auth, dan logika bisnis
├── templates/           # Halaman HTML/Jinja2
├── static/              # CSS, JS, dan logo
├── tests/test_app.py    # 16 skenario pengujian otomatis
├── requirements.txt
├── .env.example         # Contoh konfigurasi environment
├── render.yaml          # Konfigurasi alternatif untuk Render
└── start.sh             # Startup script untuk hosting
```

## Deployment

Versi live berjalan di VPS (Gunicorn + Nginx + HTTPS) di [stockflow.meyzel.my.id](https://stockflow.meyzel.my.id/).

Di repo ini juga tersedia `render.yaml` dan `start.sh` sebagai opsi deploy ke Render dengan PostgreSQL. `SECRET_KEY` wajib diisi dari environment (lihat `.env.example`) — jangan pernah menulis kredensial asli ke source code.

## Pengujian

```bash
python -m unittest discover -s tests -v
```

16 skenario pengujian: autentikasi, CRUD produk, SKU duplikat, stok masuk/keluar, penolakan stok tidak cukup, pengarsipan, CSRF, ekspor CSV, rate limit login, dan header keamanan. CI di `.github/workflows/ci.yml` menjalankan `unittest` dan `pip-audit` di setiap push/PR, dan build gagal bila ada file `.env` atau database yang ikut ter-commit.

## Rencana pengembangan

- Pencatatan penjualan dan perhitungan laba
- Manajemen supplier dan pengadaan barang
- REST API dan dokumentasi endpoint
- Backup data dan notifikasi stok rendah

---

<div align="center">
  <strong>StockFlow</strong><br>
  Python Backend Development Portfolio
</div>
