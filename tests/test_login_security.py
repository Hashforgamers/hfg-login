"""Attempt limits, password storage and session renewal against a real (SQLite) schema."""
import pytest
from flask import Flask
from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

import utils.demo_mode as demo_mode
import utils.rate_limit as rate_limit
from app.extension import db
from models.passwordManager import PasswordManager
from models.passwordResetCode import PasswordResetCode
from models.vendor import Vendor
from models.vendorAccount import VendorAccount
from models.vendorPin import VendorPin
from routes import auth_routes
from utils import jwt_helper, passwords

EMAIL = "owner@example.com"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(rate_limit, "_memory", {})
    monkeypatch.setattr(demo_mode, "_rl_redis", None)
    monkeypatch.setattr(demo_mode, "_rl_redis_ready", True)
    monkeypatch.setattr(auth_routes, "_PASSWORD_FLAG_COLUMN_READY", True)
    monkeypatch.delenv("PASSWORD_ARGON2_ENABLED", raising=False)
    app = Flask("login")
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://",
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}})
    db.init_app(app)
    app.register_blueprint(auth_routes.auth_bp, url_prefix="/api")
    with app.app_context():
        db.create_all()
        account = VendorAccount(email=EMAIL, name="Owner")
        db.session.add(account)
        db.session.flush()
        for number in (1, 2):
            db.session.add(Vendor(id=number, account_id=account.id, cafe_name=f"Cafe {number}", owner_name="Owner"))
            db.session.add(PasswordManager(userid=EMAIL, password="plain-secret", parent_id=number, parent_type="vendor"))
        db.session.add(VendorPin(vendor_id=1, pin_code="4321"))
        db.session.commit()
        yield app.test_client()
        db.session.remove()


def _login(client, password, ip="10.0.0.1", email=EMAIL):
    return client.post("/api/login", json={"email": email, "password": password, "parent_type": "vendor"},
                       headers={"CF-Connecting-IP": ip})


def _pin(client, pin, ip="10.0.0.1", vendor=1):
    return client.post("/api/validatePin", json={"vendor_id": vendor, "pin": pin}, headers={"CF-Connecting-IP": ip})


def _stored():
    db.session.expire_all()
    return [row.password for row in PasswordManager.query.order_by(PasswordManager.id)]


def test_wrong_passwords_are_limited_but_correct_ones_never_are(client):
    assert {_login(client, "plain-secret").status_code for _ in range(40)} == {200}
    assert [_login(client, "nope").status_code for _ in range(10)] == [401] * 10
    blocked = _login(client, "plain-secret")
    assert blocked.status_code == 429
    assert "Too many attempts" in blocked.get_json()["message"] and int(blocked.headers["Retry-After"]) > 0
    # Another network of the same owner still gets in.
    assert _login(client, "plain-secret", ip="10.0.0.2").status_code == 200


def test_success_clears_the_wrong_attempts(client):
    for _ in range(3):
        assert [_login(client, "nope").status_code for _ in range(9)] == [401] * 9
        assert _login(client, "plain-secret").status_code == 200


def test_pin_guessing_from_many_networks_stops_and_the_cafe_still_opens(client):
    assert _pin(client, "4321", ip="192.0.2.1").status_code == 200
    codes = [_pin(client, "0000", ip=f"198.51.100.{i}").status_code for i in range(61)]
    assert codes == [401] * 60 + [429]
    assert _pin(client, "4321", ip="203.0.113.9").status_code == 429
    assert _pin(client, "4321", ip="192.0.2.1").status_code == 200


def test_limits_can_be_switched_off(client, monkeypatch):
    monkeypatch.setenv("LOGIN_RATE_LIMIT_ENABLED", "false")
    assert {_login(client, "nope").status_code for _ in range(20)} == {401}


def test_a_failing_counter_never_blocks_a_sign_in(client, monkeypatch):
    def boom(*_):
        raise RuntimeError("store down")
    for name in ("_read", "_add", "_clear"):
        monkeypatch.setattr(rate_limit, name, boom)
    assert _login(client, "plain-secret").status_code == 200
    assert _login(client, "nope").status_code == 401


def test_reset_code_guesses_and_reset_emails_are_limited(client, monkeypatch):
    monkeypatch.setattr(auth_routes, "send_template", lambda *a, **k: None)
    mails = [client.post("/api/forgot-password", json={"email": EMAIL}).status_code for _ in range(6)]
    assert mails == [200] * 5 + [429]
    code = PasswordResetCode.query.filter_by(is_used=False).one().code
    wrong = "111111" if code != "111111" else "222222"
    body = {"email": EMAIL, "code": code, "new_password": "brand-new-1", "confirm_password": "different-1"}
    # A typo in the new password is not a guess at the code.
    assert {client.post("/api/reset-password", json=body).status_code for _ in range(12)} == {400}
    body["confirm_password"] = "brand-new-1"
    assert client.post("/api/reset-password", json=body).status_code == 200
    assert _stored() == ["brand-new-1"] * 2
    guesses = [client.post("/api/verify-reset-code", json={"email": EMAIL, "code": wrong}).status_code for _ in range(11)]
    assert guesses == [400] * 10 + [429]


def test_passwords_stay_as_they_are_until_argon2_is_switched_on(client):
    assert _login(client, "plain-secret").status_code == 200
    assert _stored() == ["plain-secret"] * 2


def test_argon2_upgrades_every_cafe_of_the_owner_at_sign_in(client, monkeypatch):
    monkeypatch.setenv("PASSWORD_ARGON2_ENABLED", "true")
    assert _login(client, "nope").status_code == 401
    assert _stored() == ["plain-secret"] * 2
    assert _login(client, "plain-secret").status_code == 200
    stored = _stored()
    assert all(value.startswith("$argon2id$") for value in stored)
    assert _login(client, "plain-secret").status_code == 200
    assert _stored() == stored
    assert _login(client, stored[0]).status_code == 401
    # Turning the switch off again keeps upgraded owners signed in.
    monkeypatch.delenv("PASSWORD_ARGON2_ENABLED")
    assert _login(client, "plain-secret").status_code == 200
    changed = client.post("/api/change-password", json={"email": EMAIL, "current_password": "plain-secret",
                                                        "new_password": "another-1", "confirm_password": "another-1"})
    assert changed.status_code == 200 and _login(client, "another-1").status_code == 200


def test_a_leaked_hash_is_not_a_password():
    hashed = generate_password_hash("secret")
    assert passwords.verify_password(hashed, "secret")
    assert not passwords.verify_password(hashed, hashed)
    assert not passwords.verify_password("", "") and not passwords.verify_password(None, "x")
    assert passwords.verify_password("pässword", "pässword")


def test_owner_sessions_can_be_renewed(client):
    token = _pin(client, "4321").get_json()["data"]["token"]
    renewed = client.post("/api/refresh-token", headers={"Authorization": f"Bearer {token}"})
    assert renewed.status_code == 200
    claims = jwt_helper.decode_token(renewed.get_json()["data"]["token"])
    assert claims["sub"] == {"id": 1, "type": "vendor", "email": EMAIL}


def test_scoped_tokens_are_not_renewed_into_unscoped_ones(client):
    for identity in ("55", None):
        token = jwt_helper.create_jwt_token(identity)
        assert client.post("/api/refresh-token", headers={"Authorization": f"Bearer {token}"}).status_code == 401
