"""Limits on repeated wrong sign-in attempts.

Only failures count, so a busy cafe that signs in correctly is never slowed down.
Each secret has two limits: a small one per network, and a larger one across all
networks that stops guessing from many addresses. A network that signed in
correctly in the last 30 days skips the second one, so an attacker cannot lock an
owner out of their own cafe.

Counts live in Redis (REDIS_URL), or in process memory when Redis is unreachable.
An error in here never blocks a sign-in. LOGIN_RATE_LIMIT_ENABLED=false turns it off.
"""
import hashlib
import os
import threading
import time
from functools import wraps

from flask import current_app, g, jsonify, make_response, request

from utils.demo_mode import _rate_redis, client_ip

KNOWN_NETWORK_SECONDS = 30 * 24 * 3600
_memory: dict = {}
_lock = threading.Lock()


def _enabled() -> bool:
    return (os.getenv("LOGIN_RATE_LIMIT_ENABLED") or "true").strip().lower() not in ("false", "0", "no", "off")


def _network() -> str:
    address = client_ip()
    if address == (request.remote_addr or "unknown").strip():
        # Render sits behind Cloudflare, which overwrites this header with the real caller.
        address = request.headers.get("CF-Connecting-IP") or address
    return address.strip()[:64]


def _key(scope: str, *parts) -> str:
    digest = hashlib.sha256("|".join(str(part) for part in parts).encode()).hexdigest()[:32]
    return f"auth-limit:{scope}:{digest}"


def _read(key: str):
    """(count, seconds left)"""
    client = _rate_redis()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.get(key)
            pipe.ttl(key)
            value, ttl = pipe.execute()
            return int(value or 0), max(1, int(ttl))
        except Exception:
            pass
    with _lock:
        count, expires = _memory.get(key, (0, 0))
    left = expires - time.time()
    return (count, max(1, int(left))) if left > 0 else (0, 1)


def _add(key: str, window: int) -> None:
    client = _rate_redis()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.set(key, 0, ex=window, nx=True)
            pipe.incr(key)
            pipe.execute()
            return
        except Exception:
            pass
    now = time.time()
    with _lock:
        if len(_memory) > 5000:
            for stale in [k for k, (_, expires) in _memory.items() if expires <= now]:
                _memory.pop(stale, None)
        count, expires = _memory.get(key, (0, 0))
        _memory[key] = (count + 1, expires) if expires > now else (1, now + window)


def _clear(key: str) -> None:
    client = _rate_redis()
    if client is not None:
        try:
            client.delete(key)
        except Exception:
            pass
    with _lock:
        _memory.pop(key, None)


def _too_many(seconds: int):
    minutes = max(1, -(-seconds // 60))
    wait = "1 minute" if minutes == 1 else f"{minutes} minutes"
    response = jsonify({"status": "fail", "code": "too_many_attempts",
                        "message": f"Too many attempts. Please try again in {wait}."})
    response.status_code = 429
    response.headers["Retry-After"] = str(seconds)
    return response


def limit_failures(scope, field, window, per_network=None, overall=None, count_all=False):
    """Refuse with 429 once ``field`` of the JSON body has failed too often.

    A failure is a 401 answer, or any answer after the view set ``g.auth_failed``.
    ``count_all`` counts every call instead (for sending email).
    """
    def decorate(view):
        @wraps(view)
        def limited(*args, **kwargs):
            own = everyone = known = None
            try:
                data = request.get_json(silent=True)
                subject = str(data.get(field) or "").strip().lower() if isinstance(data, dict) else ""
                if subject and _enabled():
                    network = _network()
                    own = _key(scope, subject, network)
                    everyone = _key(scope + ":all", subject)
                    known = _key(scope + ":known", subject, network)
                    if per_network:
                        count, left = _read(own)
                        if count >= per_network:
                            return _too_many(left)
                    if overall:
                        count, left = _read(everyone)
                        if count >= overall and not (per_network and _read(known)[0]):
                            current_app.logger.warning("auth_limit_reached scope=%s", scope)
                            return _too_many(left)
            except Exception:
                current_app.logger.warning("auth limit check failed", exc_info=True)
                own = None

            response = make_response(view(*args, **kwargs))
            if own is None:
                return response
            try:
                if count_all or response.status_code == 401 or getattr(g, "auth_failed", False):
                    if per_network:
                        _add(own, window)
                    if overall:
                        _add(everyone, window)
                elif response.status_code == 200 and per_network:
                    _clear(own)
                    _clear(known)
                    _add(known, KNOWN_NETWORK_SECONDS)
            except Exception:
                current_app.logger.warning("auth limit update failed", exc_info=True)
            return response
        return limited
    return decorate
