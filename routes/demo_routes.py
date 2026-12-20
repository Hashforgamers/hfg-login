"""Public demo login (demo.hashforgamers.com).

POST /api/auth/demo-login takes no credentials. It answers the demo account's
cafes (DEMO_VENDOR_IDS of DEMO_ACCOUNT_ID) and a short-lived demo token
(claim demo=true, scope demo_read). The dashboard then unlocks a cafe through
/api/validatePin with that token and the demo owner PIN (DEMO_OWNER_PIN,
default 0000). The demo PIN is checked here only, never stored in the database,
and only for requests that carry a valid demo token. Every backend refuses
writes made with a demo token (utils/demo_mode.py).

The regular /api/login for the demo account's email keeps working only with
the real password.
"""
from __future__ import annotations

import hmac
import threading
import time
from datetime import datetime, timedelta, timezone

import jwt
from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import and_, func

from utils import jwt_helper
from utils.demo_mode import (
    DEMO_SCOPE,
    client_ip,
    demo_account_id,
    demo_allowed_origins,
    demo_vendor_ids,
)

demo_bp = Blueprint("demo_auth", __name__)

_memory_hits: dict = {}
_memory_lock = threading.Lock()


def _ttl_minutes() -> int:
    try:
        value = int(current_app.config.get("DEMO_TOKEN_TTL_MINUTES", 120) or 120)
    except (TypeError, ValueError):
        value = 120
    return max(5, min(value, 120))


def _client_ip() -> str:
    # ProxyFix (TRUST_PROXY) maps X-Forwarded-For into remote_addr; behind the
    # dashboard's API proxy the real IP comes in X-Hash-Client-IP (see demo_mode).
    return client_ip()


def _rate_limited(ip: str) -> bool:
    """Fixed one-hour window per IP: Redis when reachable, else process memory."""
    limit = int(current_app.config.get("DEMO_LOGIN_RATE_LIMIT_PER_HOUR", 10) or 10)
    window = int(time.time() // 3600)
    key = f"demo-login:{ip}:{window}"
    client = getattr(current_app, "redis_client", None)
    if client is not None:
        try:
            hits = client.incr(key)
            if hits == 1:
                client.expire(key, 3600)
            return int(hits) > limit
        except Exception:
            current_app.logger.warning("demo_login rate limit: redis unavailable, using memory")
    with _memory_lock:
        for stale in [k for k in _memory_hits if not k.endswith(f":{window}")]:
            _memory_hits.pop(stale, None)
        _memory_hits[key] = _memory_hits.get(key, 0) + 1
        return _memory_hits[key] > limit


def _origin_allowed() -> bool:
    origin = (request.headers.get("Origin") or "").rstrip("/")
    return not origin or origin in demo_allowed_origins()


def _encode(claims: dict) -> str:
    return jwt.encode(claims, jwt_helper.SECRET_KEY, algorithm="HS256")


def issue_demo_token(sub: dict, expires_at: datetime) -> str:
    now = datetime.now(timezone.utc)
    return _encode({
        "sub": sub,
        "demo": True,
        "scope": DEMO_SCOPE,
        "iat": now,
        "exp": expires_at,
    })


def verified_demo_claims(token: str):
    """Claims of a valid, unexpired demo token signed by this service, else None."""
    try:
        claims = jwt.decode(
            token,
            jwt_helper.SECRET_KEY,
            algorithms=["HS256"],
            options={"verify_sub": False},
        )
    except Exception:
        return None
    if claims.get("demo") is not True or claims.get("scope") != DEMO_SCOPE:
        return None
    return claims


def demo_bearer_token():
    header = request.headers.get("Authorization") or ""
    if not header.startswith("Bearer "):
        return None
    token = header.split(" ", 1)[1].strip()
    if not token:
        return None
    try:
        unverified = jwt.decode(token, options={"verify_signature": False, "verify_exp": False})
    except Exception:
        return None
    if not isinstance(unverified, dict) or unverified.get("demo") is not True:
        return None
    return token


def _demo_vendor_rows():
    from models.console import Console
    from models.vendor import Vendor

    ids = sorted(demo_vendor_ids())
    account_id = demo_account_id()
    if not ids or account_id is None:
        return []
    return (
        Vendor.query
        .outerjoin(Console, and_(Console.vendor_id == Vendor.id, func.lower(Console.console_type) == "pc"))
        .filter(Vendor.account_id == account_id, Vendor.id.in_(ids))
        .with_entities(
            Vendor.id, Vendor.cafe_name, Vendor.display_name, Vendor.owner_name, Vendor.description,
            func.count(Console.id).label("pc_count"),
        )
        .group_by(Vendor.id, Vendor.cafe_name, Vendor.display_name, Vendor.owner_name, Vendor.description)
        .order_by(Vendor.id)
        .all()
    )


@demo_bp.route("/auth/demo-login", methods=["POST"])
def demo_login():
    if not current_app.config.get("DEMO_LOGIN_ENABLED", True):
        return jsonify({"status": "fail", "message": "The demo is not available."}), 404
    if not _origin_allowed():
        return jsonify({"status": "fail", "demo": True, "message": "The demo opens only from demo.hashforgamers.com."}), 403
    if _rate_limited(_client_ip()):
        return jsonify({"status": "fail", "demo": True, "message": "Too many demo sessions from this network. Try again in an hour."}), 429

    rows = _demo_vendor_rows()
    if not rows:
        return jsonify({"status": "fail", "message": "The demo is not available."}), 404

    vendors = [{
        "id": row.id,
        "cafe_name": (getattr(row, "display_name", None) or "").strip() or row.cafe_name,
        "owner_name": row.owner_name,
        "description": row.description,
        "pc_count": int(row.pc_count or 0),
    } for row in rows]

    ttl = _ttl_minutes()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=ttl)
    token = issue_demo_token({"type": "demo", "account_id": demo_account_id()}, expires_at)
    current_app.logger.info("demo_login issued vendors=%s ttl_min=%s", len(vendors), ttl)
    return jsonify({
        "status": "success",
        "demo": True,
        "message": "Demo session started.",
        "vendors": vendors,
        "token": token,
        "expires_in": ttl * 60,
        "owner_pin_hint": str(current_app.config.get("DEMO_OWNER_PIN", "0000")),
    }), 200


def demo_validate_pin(token: str, vendor_id, pin: str):
    """validatePin for a demo session. Returns a Flask response tuple."""
    claims = verified_demo_claims(token)
    if not claims:
        return jsonify({"status": "fail", "demo": True, "message": "Demo session expired. Start the demo again."}), 401
    if vendor_id not in demo_vendor_ids():
        return jsonify({"status": "fail", "demo": True, "message": "Demo sessions can only open the demo cafes."}), 403
    expected = str(current_app.config.get("DEMO_OWNER_PIN", "0000"))
    if not hmac.compare_digest(str(pin).encode(), expected.encode()):
        return jsonify({"status": "fail", "demo": True, "message": f"Demo owner PIN is {expected}."}), 401

    # The cafe session never outlives the demo login that started it.
    login_exp = datetime.fromtimestamp(int(claims["exp"]), tz=timezone.utc)
    expires_at = min(login_exp, datetime.now(timezone.utc) + timedelta(minutes=_ttl_minutes()))
    cafe_token = issue_demo_token({"id": vendor_id, "type": "vendor", "email": None}, expires_at)
    expires_in = max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds()))
    return jsonify({
        "status": "success",
        "demo": True,
        "message": "PIN validated successfully.",
        "data": {"token": cafe_token, "expires_in": expires_in},
    }), 200
