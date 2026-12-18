"""StockFlow — aplikasi inventaris Flask, SQLite/PostgreSQL.

Jalankan:
    flask --app app init-db
    flask --app app run
Mode debug hanya untuk pengembangan lokal (FLASK_DEBUG=1).
"""
from __future__ import annotations

import csv
import hmac
import io
import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

import click
from flask import (
    Flask, abort, flash, g, redirect, render_template, request, Response,
    session, url_for,
)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, or_, update
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash


db = SQLAlchemy()

# S-1: akun demo portofolio. Kredensial demo ini dipublikasikan (README /
# halaman login) agar pengunjung bisa mencoba; datanya terpisah dari data
# user lain dan di-reset tiap kali init-db dijalankan dengan --seed-demo.
# Password bisa diganti lewat env DEMO_PASSWORD tanpa mengubah kode.
DEMO_EMAIL = "demo@stockflow.local"
DEMO_PASSWORD_DEFAULT = "Demo12345!"
DEMO_MAX_PRODUCTS = 20
DEMO_MAX_MOVEMENTS = 50
DEMO_PRODUCT_LIMIT_MESSAGE = "Akun demo maksimal 20 produk. Data demo direset otomatis setiap hari jam 03:00 WIB."
DEMO_MOVEMENT_LIMIT_MESSAGE = "Akun demo maksimal 50 transaksi. Data demo direset otomatis setiap hari jam 03:00 WIB."


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(200), unique=True, nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    password_hash = db.Column(db.String(300), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    sku = db.Column(db.String(40), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(60), nullable=False, default="Lainnya")
    price = db.Column(db.Integer, nullable=False, default=0)
    stock = db.Column(db.Integer, nullable=False, default=0)
    min_stock = db.Column(db.Integer, nullable=False, default=5)
    active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint("user_id", "sku", name="uq_owner_sku"),)

    @property
    def low_stock(self):
        return self.stock <= self.min_stock


class LoginAttempt(db.Model):
    """Satu baris per percobaan login gagal. Disimpan di DB (bukan memori)
    agar rate limit berlaku sama di semua worker Gunicorn dan bertahan
    saat service restart (temuan pentest #2)."""
    id = db.Column(db.Integer, primary_key=True)
    ip = db.Column(db.String(45), nullable=False, index=True)
    email = db.Column(db.String(200), nullable=False, index=True)
    attempted_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)


class StockMovement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False)
    kind = db.Column(db.String(10), nullable=False)  # in atau out
    quantity = db.Column(db.Integer, nullable=False)
    before_stock = db.Column(db.Integer, nullable=False)
    after_stock = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(250), nullable=False, default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
    product = db.relationship("Product", lazy="joined")


def rupiah(value):
    return "Rp " + f"{int(value or 0):,}".replace(",", ".")


def wib_time(value):
    """Waktu DB disimpan UTC; tampilkan sebagai WIB untuk staf toko."""
    return (value + timedelta(hours=7)).strftime("%d %b, %H.%M")


def parse_nonnegative(value: str | None, label: str, *, minimum: int = 0) -> int:
    try:
        if value is None or not str(value).strip() or any(c in str(value) for c in (".", ",", "e", "E")):
            raise ValueError
        number = int(value)
    except (ValueError, TypeError):
        raise ValueError(f"{label} harus berupa angka bulat.") from None
    if number < minimum:
        raise ValueError(f"{label} minimal {minimum}.")
    if number > 1_000_000_000:
        raise ValueError(f"{label} terlalu besar.")
    return number


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    db_url = os.getenv("DATABASE_URL", "sqlite:///" + str(Path(app.instance_path) / "stockflow.db").replace("\\", "/"))
    if db_url.startswith("postgres://"):
        db_url = "postgresql://" + db_url[len("postgres://"):]
    if db_url.startswith("postgresql://"):
        db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)
    # S-2: SECRET_KEY wajib dari environment (atau test_config saat tes).
    # Tidak ada lagi fallback yang diketahui publik. Tanpa SECRET_KEY di
    # environment, pakai secret acak per proses agar sesi tidak bisa
    # dipalsukan — tapi sesi tidak bertahan antar restart, jadi deploy
    # produksi wajib mengatur SECRET_KEY (lihat .env.example).
    secret_key = os.getenv("SECRET_KEY") or (test_config or {}).get("SECRET_KEY")
    if not secret_key:
        secret_key = secrets.token_hex(32)
    app.config.update(
        SECRET_KEY=secret_key,
        SQLALCHEMY_DATABASE_URI=db_url,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Secure cookie hanya jika HTTPS benar-benar dipakai (RENDER atau
        # SESSION_COOKIE_SECURE=1). Di HTTP biasa cookie Secure tidak pernah
        # dikirim balik browser, sehingga session/CSRF hilang dan login 400.
        SESSION_COOKIE_SECURE=bool(os.getenv("RENDER") or os.getenv("SESSION_COOKIE_SECURE") == "1"),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    db.init_app(app)
    app.jinja_env.filters["rupiah"] = rupiah
    app.jinja_env.filters["wib_time"] = wib_time
    # Di balik Nginx (reverse proxy), IP pengunjung asli ada di
    # X-Forwarded-For; ProxyFix x_for=1 mengambil nilai TERAKHIR yang
    # ditambahkan Nginx, bukan nilai pertama yang bisa dipalsukan klien
    # (temuan pentest #1: rate limit bisa di-bypass total via XFF palsu).
    # Tanpa ini remote_addr selalu 127.0.0.1 dan rate limit login
    # mengunci semua orang sekaligus.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    def current_user():
        if "current_user" not in g:
            g.current_user = db.session.get(User, session["user_id"]) if session.get("user_id") else None
        return g.current_user

    # S-3: rate limit login tersimpan di DB (tabel login_attempt) agar
    # berlaku sama di semua worker Gunicorn dan bertahan saat restart
    # (temuan pentest #2: state in-memory membuat batas efektif 10, bukan 5).
    LOGIN_MAX_ATTEMPTS = 5
    LOGIN_WINDOW = timedelta(minutes=15)

    def login_blocked(key):
        ip, email = key
        cutoff = datetime.utcnow() - LOGIN_WINDOW
        count = LoginAttempt.query.filter(
            LoginAttempt.ip == ip,
            LoginAttempt.email == email,
            LoginAttempt.attempted_at >= cutoff,
        ).count()
        return count >= LOGIN_MAX_ATTEMPTS

    def record_failed_login(key):
        ip, email = key
        cutoff = datetime.utcnow() - LOGIN_WINDOW
        LoginAttempt.query.filter(LoginAttempt.attempted_at < cutoff).delete()
        db.session.add(LoginAttempt(ip=ip, email=email))
        db.session.commit()

    def clear_failed_logins(key):
        ip, email = key
        LoginAttempt.query.filter_by(ip=ip, email=email).delete()
        db.session.commit()

    # Hash dummy untuk menyamakan waktu login saat email tidak ditemukan
    # (temuan pentest #3: timing membocorkan email terdaftar atau tidak).
    dummy_password_hash = {"value": None}

    def is_demo_user(user):
        # S-1: akun demo dikenali dari emailnya; tidak ada kolom baru di DB
        # agar deploy yang sudah ada tidak rusak (tanpa migrasi).
        return user is not None and user.email == DEMO_EMAIL

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if current_user() is None:
                flash("Silakan masuk terlebih dahulu.", "warning")
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapped

    def own_product(product_id: int, *, include_archived=False):
        query = Product.query.filter_by(id=product_id, user_id=current_user().id)
        if not include_archived:
            query = query.filter_by(active=True)
        return query.first_or_404()

    @app.before_request
    def csrf_and_user():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            submitted = request.form.get("csrf_token", "")
            if not hmac.compare_digest(session["csrf_token"], submitted):
                abort(400, description="Token keamanan tidak valid. Segarkan halaman dan ulangi.")

    @app.after_request
    def security_headers(response):
        # S-3: header keamanan dasar. Chart.js & Lucide dilayani lokal;
        # hanya Google Fonts yang masih dari CDN.
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if os.getenv("RENDER") or os.getenv("FLASK_ENV") == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        # CSP: script hanya dari origin sendiri (Chart.js/Lucide lokal).
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data:; connect-src 'self'; "
            "object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; "
            "upgrade-insecure-requests"
        )
        return response

    @app.context_processor
    def inject_globals():
        return {"user": current_user(), "csrf_token": session.get("csrf_token", ""), "now": datetime.now(), "app_name": "StockFlow"}

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user() is not None:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            # IP dari request.remote_addr (sudah diproses ProxyFix: nilai
            # terakhir X-Forwarded-For yang ditambahkan Nginx). Jangan
            # pernah baca elemen pertama X-Forwarded-For — itu bisa
            # dipalsukan klien untuk mem-bypass rate limit.
            client_ip = request.remote_addr or ""
            attempt_key = (client_ip, email)
            if login_blocked(attempt_key):
                flash("Terlalu banyak percobaan gagal. Coba lagi dalam 15 menit.", "danger")
                return render_template("login.html", title="Masuk")
            account = User.query.filter_by(email=email).first()
            if account is None:
                # Samakan waktu respons dengan email terdaftar: tetap
                # jalankan check_password_hash terhadap hash dummy.
                if dummy_password_hash["value"] is None:
                    dummy_password_hash["value"] = generate_password_hash(secrets.token_hex(16))
                check_password_hash(dummy_password_hash["value"], password)
            if account is not None and check_password_hash(account.password_hash, password):
                clear_failed_logins(attempt_key)
                session.clear()
                session["user_id"] = account.id
                session["csrf_token"] = secrets.token_urlsafe(32)
                session.permanent = True
                flash("Sudah masuk. Cek stok yang menipis dulu, ya.", "success")
                return redirect(url_for("dashboard"))
            record_failed_login(attempt_key)
            flash("Email atau password tidak sesuai.", "danger")
        return render_template("login.html", title="Masuk")

    @app.post("/login/demo")
    def login_demo():
        # Login demo di sisi server, pola yang sama seperti KasirKu:
        # password demo tidak pernah dikirim ke browser — dulu tampil
        # sebagai teks di halaman login. Route ini hanya bisa masuk
        # sebagai akun demo (DEMO_EMAIL); akun lain tidak bisa lewat sini.
        if current_user() is not None:
            return redirect(url_for("dashboard"))
        # IP dari request.remote_addr (sudah diproses ProxyFix, sama
        # seperti login biasa). Jangan pernah baca elemen pertama
        # X-Forwarded-For — itu bisa dipalsukan klien untuk
        # mem-bypass rate limit (temuan pentest #1).
        client_ip = request.remote_addr or ""
        attempt_key = (client_ip, DEMO_EMAIL)
        if login_blocked(attempt_key):
            flash("Terlalu banyak percobaan gagal. Coba lagi dalam 15 menit.", "danger")
            return redirect(url_for("login"))
        demo = User.query.filter_by(email=DEMO_EMAIL).first()
        if demo is None:
            record_failed_login(attempt_key)
            flash("Akun demo belum dibuat.", "danger")
            return redirect(url_for("login"))
        clear_failed_logins(attempt_key)
        session.clear()
        session["user_id"] = demo.id
        session["csrf_token"] = secrets.token_urlsafe(32)
        session.permanent = True
        flash("Demo StockFlow dibuka. Datanya contoh sparepart dan direset tiap hari.", "success")
        return redirect(url_for("dashboard"))

    @app.post("/logout")
    @login_required
    def logout():
        session.clear()
        flash("Kamu telah keluar dari StockFlow.", "success")
        return redirect(url_for("login"))

    def owner_products():
        return Product.query.filter_by(user_id=current_user().id, active=True)

    def owner_movements():
        return StockMovement.query.filter_by(user_id=current_user().id)

    def summarize_inventory(products, movements, *, days=30):
        """Satu helper agregasi untuk dashboard/reports/categories (Ponytail)."""
        cutoff = datetime.utcnow() - timedelta(days=days)
        recent = [m for m in movements if m.created_at >= cutoff]
        grouped = {}
        for p in products:
            item = grouped.setdefault(p.category, {"name": p.category, "products": 0, "stock": 0, "value": 0})
            item["products"] += 1
            item["stock"] += p.stock
            item["value"] += p.stock * p.price
        return {
            "products": len(products),
            "stock": sum(p.stock for p in products),
            "low": sum(p.low_stock for p in products),
            "transactions": len(recent),
            "inventory_value": sum(p.price * p.stock for p in products),
            "in_count": sum(m.quantity for m in recent if m.kind == "in"),
            "out_count": sum(m.quantity for m in recent if m.kind == "out"),
            "categories": sorted(grouped.values(), key=lambda a: a["name"]),
        }

    @app.get("/")
    @login_required
    def dashboard():
        products = owner_products().all()
        product_ids = {p.id for p in products}
        movements = owner_movements().order_by(StockMovement.created_at.desc(), StockMovement.id.desc()).all()
        summary = summarize_inventory(products, movements)
        low = sorted((p for p in products if p.low_stock), key=lambda p: (p.stock - p.min_stock, p.name))[:5]
        counts = {"products": summary["products"], "stock": summary["stock"], "low": summary["low"], "transactions": summary["transactions"]}
        chart_dates = [(datetime.utcnow().date() - timedelta(days=x)) for x in range(13, -1, -1)]
        by_day = {}
        for m in movements:
            if m.product_id in product_ids and m.kind in ("in", "out"):
                day_totals = by_day.setdefault(m.created_at.date(), {"in": 0, "out": 0})
                day_totals[m.kind] += m.quantity
        incoming = [by_day.get(day, {}).get("in", 0) for day in chart_dates]
        outgoing = [by_day.get(day, {}).get("out", 0) for day in chart_dates]
        chart = {"labels": [d.strftime("%d %b") for d in chart_dates], "incoming": incoming, "outgoing": outgoing, "categories": [c["name"] for c in summary["categories"]], "category_counts": [c["products"] for c in summary["categories"]]}
        return render_template("dashboard.html", title="Dashboard", active="dashboard", counts=counts, low_products=low, recent=movements[:5], chart=chart)

    @app.get("/products")
    @login_required
    def products():
        query = owner_products()
        keyword = request.args.get("q", "").strip()[:100]
        category = request.args.get("category", "").strip()[:60]
        status = request.args.get("status", "")
        if keyword:
            query = query.filter(or_(Product.name.ilike(f"%{keyword}%"), Product.sku.ilike(f"%{keyword}%")))
        if category:
            query = query.filter_by(category=category)
        if status == "low":
            query = query.filter(Product.stock <= Product.min_stock)
        elif status == "healthy":
            query = query.filter(Product.stock > Product.min_stock)
        page = request.args.get("page", 1, type=int)
        results = query.order_by(Product.created_at.desc(), Product.id.desc()).paginate(page=max(page,1), per_page=8, error_out=False)
        category_options = sorted({p.category for p in owner_products().all()})
        return render_template("products.html", title="Produk", active="products", pagination=results, keyword=keyword, category=category, status=status, category_options=category_options)

    def product_form_values():
        values = {
            "sku": request.form.get("sku", "").strip().upper(),
            "name": request.form.get("name", "").strip(),
            "category": request.form.get("category", "").strip(),
            "price": request.form.get("price", ""),
            "stock": request.form.get("stock", ""),
            "min_stock": request.form.get("min_stock", ""),
        }
        if not values["sku"] or len(values["sku"]) > 40:
            raise ValueError("Kode SKU wajib diisi (maksimal 40 karakter).")
        if not values["name"] or len(values["name"]) > 150:
            raise ValueError("Nama produk wajib diisi (maksimal 150 karakter).")
        if not values["category"] or len(values["category"]) > 60:
            raise ValueError("Kategori wajib diisi (maksimal 60 karakter).")
        values["price"] = parse_nonnegative(values["price"], "Harga")
        values["stock"] = parse_nonnegative(values["stock"], "Stok awal")
        values["min_stock"] = parse_nonnegative(values["min_stock"], "Batas minimum stok")
        return values

    @app.route("/products/new", methods=["GET", "POST"])
    @login_required
    def product_new():
        if request.method == "POST":
            try:
                if is_demo_user(current_user()) and Product.query.filter_by(user_id=current_user().id).count() >= DEMO_MAX_PRODUCTS:
                    raise ValueError(DEMO_PRODUCT_LIMIT_MESSAGE)
                values = product_form_values()
                record = Product(user_id=current_user().id, **values)
                db.session.add(record)
                db.session.flush()
                if record.stock:
                    db.session.add(StockMovement(user_id=current_user().id, product_id=record.id, kind="in", quantity=record.stock, before_stock=0, after_stock=record.stock, note="Stok awal produk"))
                db.session.commit()
                flash("Produk baru berhasil ditambahkan.", "success")
                return redirect(url_for("products"))
            except ValueError as err:
                flash(str(err), "danger")
            except IntegrityError:
                db.session.rollback()
                flash("Kode SKU sudah digunakan. Gunakan kode lain.", "danger")
        return render_template("product_form.html", title="Tambah Produk", active="products", product=None)

    @app.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
    @login_required
    def product_edit(product_id):
        product = own_product(product_id)
        if request.method == "POST":
            try:
                values = product_form_values()
                # Perubahan jumlah stok hanya boleh dilakukan lewat menu Stok Masuk/Keluar.
                values.pop("stock")
                for key, value in values.items():
                    setattr(product, key, value)
                db.session.commit()
                flash("Perubahan produk berhasil disimpan.", "success")
                return redirect(url_for("products"))
            except ValueError as err:
                flash(str(err), "danger")
            except IntegrityError:
                db.session.rollback()
                flash("Kode SKU sudah digunakan. Gunakan kode lain.", "danger")
        return render_template("product_form.html", title="Edit Produk", active="products", product=product)

    @app.post("/products/<int:product_id>/archive")
    @login_required
    def product_archive(product_id):
        product = own_product(product_id)
        if is_demo_user(current_user()):
            flash("Akun demo tidak dapat mengarsipkan produk.", "warning")
            return redirect(url_for("products"))
        product.active = False
        db.session.commit()
        flash("Produk diarsipkan. Riwayat transaksinya tetap tersimpan.", "success")
        return redirect(url_for("products"))

    @app.route("/stock/<kind>", methods=["GET", "POST"])
    @login_required
    def stock_form(kind):
        if kind not in ("in", "out"):
            abort(404)
        available = owner_products().order_by(Product.name.asc()).all()
        default_product = request.args.get("product", type=int)
        if request.method == "POST":
            try:
                if is_demo_user(current_user()) and StockMovement.query.filter_by(user_id=current_user().id).count() >= DEMO_MAX_MOVEMENTS:
                    raise ValueError(DEMO_MOVEMENT_LIMIT_MESSAGE)
                product_id = parse_nonnegative(request.form.get("product_id"), "Produk", minimum=1)
                quantity = parse_nonnegative(request.form.get("quantity"), "Jumlah", minimum=1)
                note = request.form.get("note", "").strip()
                if len(note) > 250:
                    raise ValueError("Catatan maksimal 250 karakter.")
                product = own_product(product_id)
                if kind == "out":
                    # Conditional UPDATE menjaga stok dari menjadi negatif.
                    new_stock = db.session.execute(
                        update(Product).where(Product.id == product.id, Product.user_id == current_user().id, Product.active.is_(True), Product.stock >= quantity)
                        .values(stock=Product.stock - quantity).returning(Product.stock)
                    ).scalar_one_or_none()
                    if new_stock is None:
                        db.session.rollback()
                        raise ValueError("Stok tidak mencukupi untuk transaksi ini.")
                    old_stock = new_stock + quantity
                else:
                    new_stock = db.session.execute(
                        update(Product).where(Product.id == product.id, Product.user_id == current_user().id, Product.active.is_(True))
                        .values(stock=Product.stock + quantity).returning(Product.stock)
                    ).scalar_one_or_none()
                    if new_stock is None:
                        db.session.rollback()
                        raise ValueError("Produk tidak tersedia.")
                    old_stock = new_stock - quantity
                db.session.add(StockMovement(user_id=current_user().id, product_id=product.id, kind=kind, quantity=quantity, before_stock=old_stock, after_stock=new_stock, note=note))
                db.session.commit()
                flash("Transaksi stok berhasil disimpan.", "success")
                return redirect(url_for("movements"))
            except ValueError as err:
                flash(str(err), "danger")
        return render_template("stock_form.html", title="Stok Masuk" if kind == "in" else "Stok Keluar", active="stock-in" if kind == "in" else "stock-out", kind=kind, available=available, default_product=default_product)

    @app.get("/movements")
    @login_required
    def movements():
        kind = request.args.get("kind", "")
        query = owner_movements()
        if kind in ("in", "out"):
            query = query.filter_by(kind=kind)
        page = max(request.args.get("page", 1, type=int), 1)
        results = query.order_by(StockMovement.created_at.desc(), StockMovement.id.desc()).paginate(page=page, per_page=12, error_out=False)
        return render_template("movements.html", title="Riwayat Transaksi", active="movements", pagination=results, kind=kind)

    @app.get("/movements/export")
    @login_required
    def movements_export():
        kind = request.args.get("kind", "")
        query = owner_movements()
        if kind in ("in", "out"):
            query = query.filter_by(kind=kind)
        records = query.order_by(StockMovement.created_at.desc()).all()
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["Tanggal (UTC)", "SKU", "Produk", "Jenis", "Jumlah", "Stok Sebelum", "Stok Sesudah", "Catatan"])

        def csv_safe(value):
            text = str(value)
            return "'" + text if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else text

        for row in records:
            writer.writerow([row.created_at.strftime("%Y-%m-%d %H:%M"), csv_safe(row.product.sku), csv_safe(row.product.name), "Masuk" if row.kind == "in" else "Keluar", row.quantity, row.before_stock, row.after_stock, csv_safe(row.note)])
        return Response("\ufeff" + buffer.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="stockflow-transaksi.csv"'})

    @app.get("/categories")
    @login_required
    def categories():
        data = owner_products().all()
        grouped = summarize_inventory(data, [])["categories"]
        return render_template("categories.html", title="Kategori Produk", active="categories", categories=grouped)

    @app.get("/reports")
    @login_required
    def reports():
        products = owner_products().all()
        movements = owner_movements().all()
        summary = summarize_inventory(products, movements)
        stats = {"inventory_value": summary["inventory_value"], "in_count": summary["in_count"], "out_count": summary["out_count"], "low": summary["low"]}
        top = sorted(products, key=lambda p: p.price * p.stock, reverse=True)[:6]
        return render_template("reports.html", title="Laporan", active="reports", stats=stats, top=top)

    @app.cli.command("init-db")
    @click.option("--no-seed", is_flag=True, help="Buat tabel tanpa menambah data demo.")
    @click.option("--seed-demo", is_flag=True, help="Buat/reset data demo (juga bila SEED_DEMO=true).")
    def init_db(no_seed, seed_demo):
        """Membuat tabel; data demo hanya bila diminta (tidak menghapus data user lain)."""
        db.create_all()
        seed = (seed_demo or os.getenv("SEED_DEMO", "").lower() == "true") and not no_seed
        if not seed:
            click.echo("Tabel database berhasil dibuat (tanpa data demo).")
            return
        demo_email = DEMO_EMAIL
        demo_password = os.getenv("DEMO_PASSWORD", DEMO_PASSWORD_DEFAULT)
        demo = User.query.filter_by(email=demo_email).first()
        if demo:
            # Reset otomatis data demo: hapus produk & riwayat demo lama,
            # lalu seed ulang contoh. Data user lain tidak disentuh.
            StockMovement.query.filter_by(user_id=demo.id).delete()
            Product.query.filter_by(user_id=demo.id).delete()
            db.session.flush()
        else:
            demo = User(name="Admin Demo", email=demo_email, password_hash=generate_password_hash(demo_password))
            db.session.add(demo)
            db.session.flush()
        # Data demo sengaja tidak seragam: jumlah, jam kerja WIB, dan
        # catatan mutasi berbeda-beda seperti buku stok toko sparepart.
        # Format mutasi: (jenis, jumlah, hari_lalu, jam_wib, menit, catatan).
        examples = [
            ("KNP-R9", "Knalpot Racing R9", "Knalpot", 1750000, 15, 5, [
                ("in", 18, 12, 9, 12, "Kiriman distributor"),
                ("out", 1, 9, 14, 5, "Penjualan bengkel"),
                ("out", 2, 4, 10, 37, "Penjualan online"),
            ]),
            ("SPN-CNC", "Spion CNC Universal", "Spion", 250000, 3, 5, [
                ("in", 10, 11, 8, 48, "Kiriman distributor"),
                ("out", 4, 8, 13, 21, "Penjualan bengkel"),
                ("out", 2, 3, 16, 2, "Penjualan online"),
                ("out", 1, 1, 9, 44, "Penjualan bengkel"),
            ]),
            ("CVR-V125", "Cover Radiator Vario 125", "Cover & Body", 180000, 4, 5, [
                ("in", 9, 10, 10, 15, "Kiriman distributor"),
                ("out", 3, 6, 11, 28, "Penjualan bengkel"),
                ("out", 2, 2, 15, 17, "Penjualan online"),
            ]),
            ("HND-RCB", "Handgrip RCB", "Aksesoris", 135000, 12, 8, [
                ("in", 20, 12, 13, 36, "Kiriman distributor"),
                ("out", 5, 7, 9, 51, "Penjualan bengkel"),
                ("out", 3, 2, 10, 9, "Penjualan online"),
            ]),
            ("LMP-LED", "Lampu LED Projie", "Elektrikal", 320000, 24, 8, [
                ("in", 30, 11, 15, 4, "Kiriman distributor"),
                ("out", 4, 5, 13, 47, "Penjualan bengkel"),
                ("out", 2, 1, 16, 31, "Penjualan bengkel"),
            ]),
            ("BRK-CNC", "Handle Rem CNC", "Aksesoris", 175000, 9, 5, [
                ("in", 14, 9, 9, 27, "Kiriman distributor"),
                ("out", 2, 6, 15, 42, "Penjualan online"),
                ("out", 3, 3, 10, 56, "Penjualan bengkel"),
            ]),
            ("FLR-MTX", "Filter Udara Racing", "Mesin", 115000, 18, 6, [
                ("in", 24, 10, 8, 39, "Kiriman distributor"),
                ("out", 4, 4, 14, 18, "Penjualan bengkel"),
                ("out", 2, 1, 11, 23, "Penjualan online"),
            ]),
            ("KPL-VAR", "Kampas Kopling Vario", "Mesin", 290000, 7, 5, [
                ("in", 16, 12, 10, 44, "Kiriman distributor"),
                ("out", 6, 8, 10, 31, "Penjualan bengkel"),
                ("out", 2, 5, 16, 12, "Penjualan online"),
                ("out", 1, 2, 9, 18, "Penjualan bengkel"),
            ]),
            ("OLI-1040", "Oli Mesin 10W-40 1L", "Mesin", 68000, 21, 10, [
                ("in", 36, 13, 9, 5, "Kiriman distributor"),
                ("out", 9, 7, 15, 26, "Penjualan bengkel"),
                ("out", 6, 3, 13, 14, "Penjualan bengkel"),
            ]),
            ("BSI-NGK", "Busi NGK CPR9EA", "Elektrikal", 42000, 16, 10, [
                ("in", 28, 11, 11, 41, "Kiriman distributor"),
                ("out", 7, 6, 10, 22, "Penjualan bengkel"),
                ("out", 5, 2, 14, 49, "Penjualan online"),
            ]),
            ("KRM-DPN", "Kampas Rem Depan Beat", "Rem", 55000, 6, 6, [
                ("in", 15, 10, 13, 8, "Kiriman distributor"),
                ("out", 5, 5, 9, 37, "Penjualan bengkel"),
                ("out", 4, 1, 15, 6, "Penjualan bengkel"),
            ]),
            ("BAN-9014", "Ban Luar 90/80-14", "Ban", 235000, 8, 4, [
                ("in", 12, 12, 15, 52, "Kiriman distributor"),
                ("out", 2, 7, 11, 11, "Penjualan bengkel"),
                ("out", 2, 3, 16, 24, "Penjualan online"),
            ]),
        ]
        now = datetime.utcnow()
        for idx, (sku, name, category, price, stock, min_stock, movements) in enumerate(examples):
            product = Product(user_id=demo.id, sku=sku, name=name, category=category, price=price, stock=stock, min_stock=min_stock, created_at=now - timedelta(days=13 - (idx % 5), hours=idx % 4))
            db.session.add(product)
            db.session.flush()
            running = 0
            for kind, quantity, days_ago, hour_wib, minute, note in movements:
                before = running
                running += quantity if kind == "in" else -quantity
                # Jam di atas adalah WIB; DB menyimpan UTC (WIB - 7 jam).
                created = (now - timedelta(days=days_ago)).replace(
                    hour=hour_wib, minute=minute, second=0, microsecond=0
                ) - timedelta(hours=7)
                db.session.add(StockMovement(
                    user_id=demo.id, product_id=product.id, kind=kind,
                    quantity=quantity, before_stock=before, after_stock=running,
                    note=note, created_at=created,
                ))
            if running != stock:
                raise RuntimeError(f"Seed {sku} tidak cocok: {running} != {stock}")
        db.session.commit()
        click.echo("Database dan data demo berhasil dibuat.")
        if demo_password == DEMO_PASSWORD_DEFAULT:
            click.echo("Login: demo@stockflow.local / Demo12345! (hanya untuk demo)")
        else:
            click.echo("Login demo memakai DEMO_PASSWORD dari environment.")

    @app.errorhandler(400)
    def bad_request(err):
        return render_template("error.html", title="Permintaan Tidak Valid", error_code=400, message=str(err.description)), 400

    @app.errorhandler(404)
    def not_found(err):
        return render_template("error.html", title="Tidak Ditemukan", error_code=404, message="Halaman atau produk tidak ditemukan."), 404

    return app


app = create_app()

if __name__ == "__main__":
    # S-4: debug hanya bila FLASK_DEBUG=1 (lokal). Jangan pernah di deploy.
    app.run(debug=os.getenv("FLASK_DEBUG", "") == "1")
