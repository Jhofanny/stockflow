#!/bin/sh
set -eu
# Aman dijalankan berulang: init-db tidak menghapus data user.
# --seed-demo membuat / me-reset data akun demo portofolio tiap deploy;
# tanpa flag itu, init-db hanya membuat tabel.
python -m flask --app app init-db --seed-demo
exec gunicorn app:app --bind "0.0.0.0:${PORT:-10000}" --workers 2 --timeout 90
