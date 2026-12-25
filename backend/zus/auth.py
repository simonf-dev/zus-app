"""Účty: hesla, uživatelská jména, přihlášení přes cookie a brzda proti hádání hesel."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
import unicodedata

SCRYPT = dict(n=2**14, r=8, p=1)
WORDS = ("housle", "smycec", "struna", "kobylka", "melodie", "allegro", "andante", "sonata", "valcik", "koncert", "partitura", "metronom")
MAX_FAILS = 10
FAIL_WINDOW_S = 300


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **SCRYPT).hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    return hmac.compare_digest(hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **SCRYPT).hex(), digest)


def new_password() -> str:
    """Heslo, které dítě opíše z papíru: slovo-slovo-čísla."""
    return f"{secrets.choice(WORDS)}-{secrets.choice(WORDS)}-{secrets.randbelow(9000) + 1000}"


def username_from(text: str) -> str:
    """„Žák“ -> zak, „Jan Novák“ -> jan.novak"""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", ".", plain).strip(".")[:40]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class LoginBrake:
    """Po MAX_FAILS špatných pokusech z jedné adresy chvíli nepustí dál."""

    def __init__(self) -> None:
        self.fails: dict[str, list[float]] = {}

    def blocked(self, ip: str) -> bool:
        cutoff = time.monotonic() - FAIL_WINDOW_S
        self.fails = {k: kept for k, v in self.fails.items() if (kept := [t for t in v if t > cutoff])}
        return len(self.fails.get(ip, [])) >= MAX_FAILS

    def failed(self, ip: str) -> None:
        self.fails.setdefault(ip, []).append(time.monotonic())

    def ok(self, ip: str) -> None:
        self.fails.pop(ip, None)
