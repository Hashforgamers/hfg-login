"""Public demo: demo-login, demo PIN, read-only guard. No database or Redis needed."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import jwt
from flask import Flask, jsonify

os.environ.setdefault("DEMO_VENDOR_IDS", "41,98")
os.environ.setdefault("DEMO_ACCOUNT_ID", "17")

from routes import demo_routes  # noqa: E402
from utils import jwt_helper  # noqa: E402
from utils.demo_mode import install_demo_guard  # noqa: E402

ROWS = [SimpleNamespace(id=41, cafe_name="Vortex", display_name="", owner_name="O", description="", pc_count=3),
        SimpleNamespace(id=98, cafe_name="GAME BOX", display_name="Game Box", owner_name="O", description="", pc_count=0)]


def build_app():
    app = Flask(__name__)
    app.config.update(DEMO_LOGIN_ENABLED=True, DEMO_OWNER_PIN="0000", DEMO_TOKEN_TTL_MINUTES=120,
                      DEMO_LOGIN_RATE_LIMIT_PER_HOUR=3)
    app.redis_client = None
    app.register_blueprint(demo_routes.demo_bp, url_prefix="/api")

    @app.post("/api/validatePin")
    def validate_pin():  # mirrors the demo branch of routes/auth_routes.validate_pin
        from flask import request
        body = request.get_json(silent=True) or {}
        token = demo_routes.demo_bearer_token()
        if token:
            return demo_routes.demo_validate_pin(token, int(body["vendor_id"]), str(body["pin"]))
        return jsonify(status="fail", message="Invalid vendor ID or PIN."), 401

    @app.post("/api/vendor/<int:vendor_id>/settings")
    def write(vendor_id):
        return jsonify(saved=True)

    @app.get("/api/vendor/<int:vendor_id>/settings")
    def read(vendor_id):
        return jsonify(vendor_id=vendor_id)

    install_demo_guard(app, allow_write_paths=("/api/auth/demo-login", "/api/validatePin"))
    return app


class DemoLoginTests(unittest.TestCase):
    def setUp(self):
        demo_routes._memory_hits.clear()
        self.rows = patch.object(demo_routes, "_demo_vendor_rows", return_value=ROWS)
        self.rows.start()
        self.client = build_app().test_client()

    def tearDown(self):
        self.rows.stop()

    def login(self, ip="1.1.1.1"):
        return self.client.post("/api/auth/demo-login", environ_base={"REMOTE_ADDR": ip},
                                headers={"Origin": "https://demo.hashforgamers.com"})

    def test_demo_login_lists_demo_cafes_with_short_read_only_token(self):
        res = self.login()
        self.assertEqual(res.status_code, 200, res.json)
        self.assertEqual([v["id"] for v in res.json["vendors"]], [41, 98])
        self.assertEqual(res.json["vendors"][1]["cafe_name"], "Game Box")
        claims = jwt.decode(res.json["token"], jwt_helper.SECRET_KEY, algorithms=["HS256"], options={"verify_sub": False})
        self.assertIs(claims["demo"], True)
        self.assertEqual(claims["scope"], "demo_read")
        self.assertLessEqual(claims["exp"] - claims["iat"], 2 * 3600)
        self.assertEqual(res.json["owner_pin_hint"], "0000")

    def test_demo_login_refuses_other_origins(self):
        res = self.client.post("/api/auth/demo-login", headers={"Origin": "https://evil.example"})
        self.assertEqual(res.status_code, 403)

    def test_demo_login_is_rate_limited_per_ip(self):
        for _ in range(3):
            self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.login().status_code, 429)
        self.assertEqual(self.login(ip="2.2.2.2").status_code, 200)

    def test_demo_pin_unlocks_demo_cafe_only_with_demo_token(self):
        token = self.login().json["token"]
        auth = {"Authorization": f"Bearer {token}", "Origin": "https://demo.hashforgamers.com"}
        ok = self.client.post("/api/validatePin", json={"vendor_id": 41, "pin": "0000"}, headers=auth)
        self.assertEqual(ok.status_code, 200, ok.json)
        cafe = jwt.decode(ok.json["data"]["token"], jwt_helper.SECRET_KEY, algorithms=["HS256"], options={"verify_sub": False})
        self.assertEqual(cafe["sub"], {"id": 41, "type": "vendor", "email": None})
        self.assertIs(cafe["demo"], True)
        self.assertEqual(self.client.post("/api/validatePin", json={"vendor_id": 41, "pin": "1234"}, headers=auth).status_code, 401)
        self.assertEqual(self.client.post("/api/validatePin", json={"vendor_id": 7, "pin": "0000"}, headers=auth).status_code, 403)
        # Without a demo token, 0000 is just a wrong PIN.
        self.assertEqual(self.client.post("/api/validatePin", json={"vendor_id": 41, "pin": "0000"}).status_code, 401)

    def test_forged_or_expired_demo_token_cannot_unlock(self):
        forged = jwt.encode({"sub": {"type": "demo"}, "demo": True, "scope": "demo_read",
                             "exp": datetime.now(timezone.utc) + timedelta(hours=1)}, "wrong-secret", algorithm="HS256")
        expired = demo_routes.issue_demo_token({"type": "demo"}, datetime.now(timezone.utc) - timedelta(minutes=1))
        for token in (forged, expired):
            res = self.client.post("/api/validatePin", json={"vendor_id": 41, "pin": "0000"},
                                   headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(res.status_code, 401)

    def test_guard_blocks_demo_writes_and_other_cafes(self):
        token = self.login().json["token"]
        auth = {"Authorization": f"Bearer {token}"}
        blocked = self.client.post("/api/vendor/41/settings", json={}, headers=auth)
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json, {"demo": True, "message": "Demo mode: changes are not saved"})
        self.assertEqual(self.client.get("/api/vendor/41/settings", headers=auth).status_code, 200)
        self.assertEqual(self.client.get("/api/vendor/7/settings", headers=auth).status_code, 403)
        # Regular callers are untouched.
        self.assertEqual(self.client.post("/api/vendor/41/settings", json={}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
