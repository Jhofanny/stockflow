"""Jalankan dengan: python -m unittest discover -s tests -v"""
import os
import tempfile
import unittest
from unittest import mock

from werkzeug.security import generate_password_hash
from app import create_app, db, Product, StockMovement, User


class StockFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///" + os.path.join(self.tmp.name, "test.db").replace("\\", "/"),
        })
        with self.app.app_context():
            db.create_all()
            user = User(email="unit@example.com", name="Tester", password_hash=generate_password_hash("secret123"))
            db.session.add(user)
            db.session.commit()
            self.user_id = user.id
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        self.tmp.cleanup()

    def csrf(self):
        with self.client.session_transaction() as state:
            return state["csrf_token"]

    def login(self):
        self.client.get("/login")
        return self.client.post("/login", data={"email": "unit@example.com", "password": "secret123", "csrf_token": self.csrf()}, follow_redirects=True)

    def add_product(self, *, sku="SKU-001", stock=10):
        return self.client.post("/products/new", data={
            "csrf_token": self.csrf(), "sku": sku, "name": "Knalpot Racing", "category": "Knalpot", "price": "250000", "stock": str(stock), "min_stock": "5"
        }, follow_redirects=True)

    def test_dashboard_requires_login(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)

    def test_login_and_dashboard(self):
        response = self.login()
        self.assertIn(b"Selamat datang", response.data)
        self.assertEqual(response.status_code, 200)

    def test_wrong_password_cannot_login(self):
        self.client.get("/login")
        response = self.client.post("/login", data={"email": "unit@example.com", "password": "wrong", "csrf_token": self.csrf()})
        self.assertIn(b"tidak sesuai", response.data)
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_new_product_and_initial_movement(self):
        self.login()
        response = self.add_product(stock=12)
        self.assertIn(b"berhasil ditambahkan", response.data)
        with self.app.app_context():
            product = Product.query.filter_by(sku="SKU-001").first()
            self.assertEqual(product.stock, 12)
            self.assertEqual(StockMovement.query.filter_by(product_id=product.id).count(), 1)

    def test_duplicate_sku_rejected(self):
        self.login()
        self.add_product()
        response = self.add_product()
        self.assertIn(b"sudah digunakan", response.data)
        with self.app.app_context():
            self.assertEqual(Product.query.count(), 1)

    def test_stock_in_and_out(self):
        self.login()
        self.add_product(stock=10)
        with self.app.app_context():
            p = Product.query.first()
            product_id = p.id
        self.client.post("/stock/in", data={"csrf_token": self.csrf(), "product_id": str(product_id), "quantity": "5", "note": "Restock"})
        self.client.post("/stock/out", data={"csrf_token": self.csrf(), "product_id": str(product_id), "quantity": "3", "note": "Terjual"})
        with self.app.app_context():
            p = db.session.get(Product, product_id)
            self.assertEqual(p.stock, 12)
            self.assertEqual(StockMovement.query.filter_by(product_id=product_id).count(), 3)

    def test_cannot_take_more_than_available_stock(self):
        self.login()
        self.add_product(stock=3)
        with self.app.app_context():
            product_id = Product.query.first().id
        result = self.client.post("/stock/out", data={"csrf_token": self.csrf(), "product_id": str(product_id), "quantity": "99"})
        self.assertIn(b"tidak mencukupi", result.data)
        with self.app.app_context():
            self.assertEqual(db.session.get(Product, product_id).stock, 3)
            self.assertEqual(StockMovement.query.count(), 1)

    def test_invalid_quantity_is_rejected(self):
        self.login()
        self.add_product(stock=5)
        with self.app.app_context():
            product_id = Product.query.first().id
        result = self.client.post("/stock/out", data={"csrf_token": self.csrf(), "product_id": str(product_id), "quantity": "-1"})
        self.assertIn(b"minimal 1", result.data)

    def test_archive_preserves_history(self):
        self.login()
        self.add_product(stock=10)
        with self.app.app_context():
            product_id = Product.query.first().id
        self.client.post(f"/products/{product_id}/archive", data={"csrf_token": self.csrf()})
        with self.app.app_context():
            self.assertFalse(db.session.get(Product, product_id).active)
            self.assertEqual(StockMovement.query.count(), 1)
        self.assertNotIn(b"Knalpot Racing", self.client.get("/products").data)

    def test_csrf_is_required(self):
        self.login()
        response = self.client.post("/products/new", data={"sku": "INVALID"})
        self.assertEqual(response.status_code, 400)

    def test_csv_export(self):
        self.login()
        self.add_product()
        response = self.client.get("/movements/export")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"text/csv", response.content_type.encode())
        self.assertIn(b"SKU-001", response.data)

    def test_security_headers_present(self):
        self.login()
        response = self.client.get("/")
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
        csp = response.headers.get("Content-Security-Policy", "")
        self.assertIn("cdn.jsdelivr.net", csp)
        self.assertIn("fonts.googleapis.com", csp)
        # unpkg dipersempit ke path Lucide yang dipakai, bukan seluruh host.
        self.assertIn("https://unpkg.com/lucide@0.468.0/", csp)
        self.assertNotIn("https://unpkg.com;", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("upgrade-insecure-requests", csp)

    def test_login_rate_limit_blocks_after_five_failures(self):
        self.client.get("/login")
        for _ in range(5):
            self.client.post("/login", data={"email": "unit@example.com", "password": "wrong", "csrf_token": self.csrf()})
        response = self.client.post("/login", data={"email": "unit@example.com", "password": "secret123", "csrf_token": self.csrf()})
        self.assertIn(b"Terlalu banyak", response.data)
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_login_rate_limit_cannot_be_bypassed_with_spoofed_xff(self):
        # Penyerang memutar nilai pertama X-Forwarded-For; Nginx menambahkan
        # IP asli di akhir header, jadi kunci rate limit harus IP terakhir.
        self.client.get("/login")
        for n in range(1, 6):
            self.client.post("/login", data={"email": "unit@example.com", "password": "wrong", "csrf_token": self.csrf()},
                             headers={"X-Forwarded-For": f"198.51.100.{n}, 127.0.0.1"})
        response = self.client.post("/login", data={"email": "unit@example.com", "password": "secret123", "csrf_token": self.csrf()},
                                    headers={"X-Forwarded-For": "198.51.100.99, 127.0.0.1"})
        self.assertIn(b"Terlalu banyak", response.data)
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_login_rate_limit_shared_across_app_instances(self):
        # Rate limit tersimpan di DB, jadi berlaku antar worker Gunicorn:
        # instance aplikasi kedua (DB yang sama) harus melihat blokirnya.
        from app import create_app as make_app
        self.client.get("/login")
        for _ in range(5):
            self.client.post("/login", data={"email": "unit@example.com", "password": "wrong", "csrf_token": self.csrf()})
        other = make_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": self.app.config["SQLALCHEMY_DATABASE_URI"],
        })
        with other.app_context():
            db.create_all()
        client2 = other.test_client()
        client2.get("/login")
        with client2.session_transaction() as state:
            token = state["csrf_token"]
        response = client2.post("/login", data={"email": "unit@example.com", "password": "secret123", "csrf_token": token})
        self.assertIn(b"Terlalu banyak", response.data)

    def test_unknown_email_still_runs_password_check(self):
        # Timing: email tak dikenal harus tetap menjalani check_password_hash
        # (terhadap hash dummy) agar waktunya sama dengan email terdaftar.
        import app as app_module
        calls = []

        def spy(password_hash, password):
            calls.append(password_hash)
            return False

        with mock.patch.object(app_module, "check_password_hash", spy):
            self.client.get("/login")
            self.client.post("/login", data={"email": "tidak-ada@example.com", "password": "apapun", "csrf_token": self.csrf()})
        self.assertEqual(len(calls), 1)
        self.assertNotEqual(calls[0], "")

    def post_demo_login(self):
        self.client.get("/login")
        return self.client.post("/login/demo", data={"csrf_token": self.csrf()})

    def test_login_page_shows_no_demo_credentials(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Masuk sebagai Demo", response.data)
        self.assertNotIn(b"Demo12345!", response.data)
        self.assertNotIn(b"demo@stockflow.local", response.data)
        self.assertNotIn("Akun Demo".encode(), response.data)

    def test_demo_login_button_logs_in_without_password(self):
        with self.app.app_context():
            demo = User(email="demo@stockflow.local", name="Admin Demo", password_hash=generate_password_hash("Demo12345!"))
            db.session.add(demo)
            db.session.commit()
        response = self.post_demo_login()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/")
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)

    def test_demo_login_requires_csrf_token(self):
        response = self.client.post("/login/demo", data={})
        self.assertEqual(response.status_code, 400)

    def test_demo_login_get_not_allowed(self):
        response = self.client.get("/login/demo")
        self.assertEqual(response.status_code, 405)

    def test_demo_login_without_demo_account(self):
        response = self.post_demo_login()
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_demo_login_blocked_by_rate_limit(self):
        self.client.get("/login")
        for _ in range(5):
            self.client.post("/login", data={"email": "demo@stockflow.local", "password": "wrong", "csrf_token": self.csrf()})
        response = self.post_demo_login()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/login")
        response = self.client.get("/login")
        self.assertIn(b"Terlalu banyak", response.data)
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_secret_key_is_not_the_known_fallback(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            other = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://"})
            self.assertNotEqual(other.config["SECRET_KEY"], "LOCAL-DEV-ONLY-change-me-before-deploy")
            self.assertEqual(len(other.config["SECRET_KEY"]), 64)

    def login_as(self, email, password):
        self.client.get("/login")
        return self.client.post("/login", data={"email": email, "password": password, "csrf_token": self.csrf()}, follow_redirects=True)

    def login_demo(self):
        with self.app.app_context():
            demo = User(email="demo@stockflow.local", name="Admin Demo", password_hash=generate_password_hash("Demo12345!"))
            db.session.add(demo)
            db.session.commit()
            demo_id = demo.id
        self.login_as("demo@stockflow.local", "Demo12345!")
        return demo_id

    def stock_move(self, kind, product_id, quantity=1):
        return self.client.post(f"/stock/{kind}", data={
            "csrf_token": self.csrf(), "product_id": str(product_id), "quantity": str(quantity), "note": ""
        }, follow_redirects=True)

    def test_demo_product_limit_20(self):
        # Produk user lain tidak boleh dihitung ke batas demo.
        with self.app.app_context():
            for i in range(25):
                db.session.add(Product(user_id=self.user_id, sku=f"OTHER-{i:03d}", name="Produk Lain", category="Lainnya", price=1000, stock=0, min_stock=5))
            db.session.commit()
        demo_id = self.login_demo()
        for i in range(20):
            response = self.add_product(sku=f"DEMO-{i:03d}", stock=0)
            self.assertIn(b"berhasil ditambahkan", response.data)
        response = self.add_product(sku="DEMO-021", stock=0)
        self.assertIn(b"maksimal 20 produk", response.data)
        with self.app.app_context():
            self.assertEqual(Product.query.filter_by(user_id=demo_id).count(), 20)
            self.assertEqual(Product.query.filter_by(user_id=self.user_id).count(), 25)

    def test_demo_movement_limit_50(self):
        # Riwayat user lain tidak boleh dihitung ke batas demo.
        with self.app.app_context():
            other = Product(user_id=self.user_id, sku="OTHER-001", name="Produk Lain", category="Lainnya", price=1000, stock=100, min_stock=5)
            db.session.add(other)
            db.session.flush()
            for _ in range(60):
                db.session.add(StockMovement(user_id=self.user_id, product_id=other.id, kind="in", quantity=1, before_stock=0, after_stock=1, note=""))
            db.session.commit()
        demo_id = self.login_demo()
        self.add_product(sku="DEMO-001", stock=0)
        with self.app.app_context():
            product_id = Product.query.filter_by(user_id=demo_id).first().id
        for _ in range(50):
            response = self.stock_move("in", product_id, 1)
            self.assertIn(b"berhasil disimpan", response.data)
        response = self.stock_move("in", product_id, 1)
        self.assertIn(b"maksimal 50 transaksi", response.data)
        with self.app.app_context():
            self.assertEqual(StockMovement.query.filter_by(user_id=demo_id).count(), 50)
            self.assertEqual(db.session.get(Product, product_id).stock, 50)

    def test_non_demo_can_exceed_demo_limits(self):
        self.login()
        for i in range(21):
            response = self.add_product(sku=f"SKU-{i:03d}", stock=0)
            self.assertIn(b"berhasil ditambahkan", response.data)
        with self.app.app_context():
            self.assertEqual(Product.query.filter_by(user_id=self.user_id).count(), 21)
            product_id = Product.query.filter_by(user_id=self.user_id).first().id
        for _ in range(51):
            response = self.stock_move("in", product_id, 1)
            self.assertIn(b"berhasil disimpan", response.data)
        with self.app.app_context():
            self.assertEqual(StockMovement.query.filter_by(user_id=self.user_id).count(), 51)

    def test_demo_cannot_archive(self):
        with self.app.app_context():
            demo = User(email="demo@stockflow.local", name="Admin Demo", password_hash=generate_password_hash("Demo12345!"))
            db.session.add(demo)
            db.session.commit()
            demo_id = demo.id
        self.client.get("/login")
        self.client.post("/login", data={"email": "demo@stockflow.local", "password": "Demo12345!", "csrf_token": self.csrf()}, follow_redirects=True)
        self.add_product(stock=10)
        with self.app.app_context():
            product_id = Product.query.filter_by(user_id=demo_id).first().id
        response = self.client.post(f"/products/{product_id}/archive", data={"csrf_token": self.csrf()}, follow_redirects=True)
        self.assertIn(b"tidak dapat mengarsipkan", response.data)
        with self.app.app_context():
            self.assertTrue(db.session.get(Product, product_id).active)

    def test_filter_products(self):
        self.login()
        self.add_product(stock=2)
        self.add_product(sku="SKU-002", stock=20)
        response = self.client.get("/products?status=low")
        self.assertIn(b"SKU-001", response.data)
        self.assertNotIn(b"SKU-002", response.data)


if __name__ == "__main__":
    unittest.main()
