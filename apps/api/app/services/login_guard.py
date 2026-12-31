"""Slow down password guessing without letting a stranger lock an organisation out.

Tries are counted per email *and* network address, so only whoever is guessing is
paused. A much higher count per email alone covers guessing spread over many
addresses. Counts live in Redis because the API runs several processes.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging

import redis

from app.config import settings

logger = logging.getLogger(__name__)

MAX_TRIES = 5
MAX_TRIES_PER_EMAIL = 100
WINDOW_SECONDS = 15 * 60
_PREFIX = "login_tries"

_client: redis.Redis | None = None


def _redis() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(
            settings.REDIS_URL, socket_timeout=1, socket_connect_timeout=1, decode_responses=True
        )
    return _client


def _email_key(email: str) -> str:
    digest = hashlib.sha256(email.strip().casefold().encode()).hexdigest()[:32]
    return f"{_PREFIX}:{digest}"


def client_ip(forwarded_for: str | None, peer: str | None) -> str:
    """The caller's address as our own proxies saw it.

    Each proxy appends the address it received from, so the last public address is
    the one our front proxy saw. Anything further left came from the caller and
    could be made up.
    """
    for value in reversed((forwarded_for or "").split(",")):
        try:
            address = ipaddress.ip_address(value.strip())
        except ValueError:
            continue
        if address.is_global:
            return str(address)
    return peer or "unknown"


def begin(email: str, ip: str) -> bool:
    """Count a try before checking the password; False when it must be refused."""
    key = _email_key(email)
    mine = f"{key}:{ip}"
    try:
        with _redis().pipeline() as pipe:
            pipe.set(mine, 0, ex=WINDOW_SECONDS, nx=True)
            pipe.incr(mine)
            pipe.get(key)
            _, tries, everyone = pipe.execute()
        if tries == MAX_TRIES:
            # The pause, if this try is wrong too, runs from now.
            _redis().expire(mine, WINDOW_SECONDS)
        return tries <= MAX_TRIES and int(everyone or 0) < MAX_TRIES_PER_EMAIL
    except redis.RedisError:
        # Signing in must not depend on Redis being up.
        logger.warning("Sign-in try counter unavailable", exc_info=True)
        return True


def failed(email: str) -> None:
    """Record a wrong password against the email as a whole."""
    key = _email_key(email)
    try:
        with _redis().pipeline() as pipe:
            pipe.set(key, 0, ex=WINDOW_SECONDS, nx=True)
            pipe.incr(key)
            pipe.execute()
    except redis.RedisError:
        logger.warning("Sign-in try counter unavailable", exc_info=True)


def succeeded(email: str, ip: str) -> None:
    """A correct password clears this address's count."""
    try:
        _redis().delete(f"{_email_key(email)}:{ip}")
    except redis.RedisError:
        logger.warning("Sign-in try counter unavailable", exc_info=True)


def clear(email: str) -> None:
    """Lift every pause on ``email`` (used when the team resets its password)."""
    key = _email_key(email)
    try:
        client = _redis()
        client.delete(key, *client.scan_iter(f"{key}:*"))
    except redis.RedisError:
        # The reset itself has happened; a pause ends by itself within 15 minutes.
        logger.warning("Couldn't clear sign-in tries", exc_info=True)
