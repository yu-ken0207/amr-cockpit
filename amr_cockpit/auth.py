"""Who may use the cockpit, and what they may do (docs/accounts.md).

Three ways in, configurable together:
- an account: a name and a password, made on the settings page, with a role;
- the token of the config file: whoever has it is an admin;
- allow_networks: requests from these networks need no login (for example localhost or a VPN). They get the role the
  settings page gives those networks, admin unless it was changed. Signing in from there goes by the account instead.
And a phone signs in by scanning a code someone already in shows (Settings › Open on a phone): it gets their account's
session, or without an account a phone session of their role, signed with a key of all phones' own, which a new key
signs out at once.

Accounts are in accounts.json in the data folder, readable by this user only, passwords as scrypt hashes. A session
cookie is signed with a key of its account's own, renewed with the password, so a new password, or removing the
account, signs it out everywhere. The token's cookie is an HMAC of the token: changing the token does the same.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .files import write_text
from .protocol import Account, AccountsDoc, Role

COOKIE = "amr_cockpit_session"
COOKIE_MAX_AGE = 30 * 24 * 3600
RANK: dict[Role, int] = {"viewer": 0, "operator": 1, "admin": 2}
NAME = re.compile(r"[\w][\w .\-]{0,39}")
MIN_PASSWORD = 8
TRIES, TRIES_S = 10, 600.0  # this many wrong passwords from one address in this long, and it has to wait
QR_S = 600.0  # a sign-in code for a phone works this long, once
PHONE = "phone"  # a phone session's cookie starts with this


@dataclass(frozen=True)
class Who:
    """Whoever sent a request."""
    name: str  # of the account; "" for the token and for a network that needs no login
    role: Role
    signed_in: bool  # with a cookie, so they can sign out

    def may(self, role: Role) -> bool:
        return RANK[self.role] >= RANK[role]


class AccountError(ValueError):
    """What was asked cannot be done; the text is a code the page has words for."""


class Networks:
    def __init__(self, networks: list[str]):
        self.networks = [ipaddress.ip_network(n, strict=False) for n in networks]

    def __contains__(self, host: str | None) -> bool:
        try:
            ip = ipaddress.ip_address(host or "")
        except ValueError:
            return False
        return any(ip in n for n in self.networks)


# Names nobody can have a public name server point somewhere: single words, what is kept for private networks, and
# Tailscale's own (it alone answers for them).
PRIVATE_NAMES = ("localhost", "local", "internal", "home.arpa", "ts.net")


def host_name(host: str | None) -> str:
    """The name or address in a Host header, without the port."""
    try:
        return (urlsplit(f"//{host or ''}").hostname or "").rstrip(".")
    except ValueError:
        return ""


def private_name(host: str | None, names: frozenset[str] = frozenset()) -> bool:
    """The page was opened at an address or a name of ours. A website can have its own name answer with an address of
    this network (DNS rebinding) and its page then talks to the cockpit from a browser here; the name in the Host
    header is still the website's, so a network lets nobody in under it (`names`: [server] names)."""
    name = host_name(host)
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return bool(name) and ("." not in name or name in names or name.endswith(tuple("." + n for n in PRIVATE_NAMES)))


def _hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


class Accounts:
    def __init__(self, data_dir: Path, token: bool = False):
        """`token`: the config file has a token, so there is a way in as an admin whatever happens here."""
        self.path, self.token = data_dir / "accounts.json", token
        self.lock = threading.Lock()
        # A file that cannot be read stops the server: going on without it would let the networks in as admins.
        doc = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.network_role: Role = doc.get("network_role", "admin")
        self.all: dict[str, dict] = doc.get("accounts", {})  # name -> role, salt, hash, key
        self.phone_key: str = doc.get("phone_key") or secrets.token_hex(32)  # signs the sessions of phones without an account
        self.phone_key_kept = "phone_key" in doc

    def doc(self) -> AccountsDoc:
        with self.lock:
            return AccountsDoc(accounts=[Account(name=n, role=a["role"]) for n, a in sorted(self.all.items())],
                               network_role=self.network_role)

    def check(self, name: str, password: str) -> bool:
        a = self.all.get(name)
        # a name nobody has takes as long as a wrong password: the time does not tell which names there are
        right = _hash(password, a["salt"] if a else "00" * 16)
        return a is not None and hmac.compare_digest(right, a["hash"])

    def add(self, name: str, role: Role, password: str) -> None:
        name = name.strip()
        if not NAME.fullmatch(name):
            raise AccountError("bad_name")
        made = self._with_password({"role": role}, password)
        with self.lock:
            if name.casefold() in {n.casefold() for n in self.all}:
                raise AccountError("name_taken")
            self._store({**self.all, name: made}, self.network_role)

    def change(self, name: str, role: Role | None = None, password: str | None = None) -> None:
        made = self._with_password({}, password) if password is not None else {}
        with self.lock:
            if name not in self.all:
                raise AccountError("no_account")
            self._store({**self.all, name: {**self.all[name], **({"role": role} if role else {}), **made}}, self.network_role)

    def remove(self, name: str) -> None:
        with self.lock:
            if name not in self.all:
                raise AccountError("no_account")
            self._store({n: a for n, a in self.all.items() if n != name}, self.network_role)

    def set_network_role(self, role: Role) -> None:
        with self.lock:
            self._store(self.all, role)

    def keep_phone_key(self) -> None:
        """Store the phones' key before the first phone signs in with it, so it outlasts a restart."""
        with self.lock:
            if not self.phone_key_kept:
                self._store(self.all, self.network_role)

    def sign_out_phones(self) -> None:
        """A new key for phone sessions: every phone signed in without an account has to scan again."""
        with self.lock:
            self.phone_key = secrets.token_hex(32)
            self._store(self.all, self.network_role)

    @staticmethod
    def _with_password(account: dict, password: str) -> dict:
        if len(password) < MIN_PASSWORD:
            raise AccountError("short_password")
        salt = secrets.token_hex(16)
        return {**account, "salt": salt, "hash": _hash(password, salt), "key": secrets.token_hex(32)}

    def _store(self, accounts: dict, network_role: Role) -> None:
        """Write, then use (call with the lock held)."""
        if network_role != "admin" and not self.token and all(a["role"] != "admin" for a in accounts.values()):
            raise AccountError("no_admin_left")  # nobody could change anything here again
        write_text(self.path, json.dumps({"network_role": network_role, "accounts": accounts, "phone_key": self.phone_key},
                                         ensure_ascii=False, indent=1), private=True)
        self.all, self.network_role, self.phone_key_kept = accounts, network_role, True


class Auth:
    def __init__(self, token: str | None, allow_networks: list[str], accounts: Accounts, names: list[str] = ()):
        self.token, self.networks, self.accounts = token or None, Networks(allow_networks), accounts
        self.names = frozenset(n.lower().rstrip(".") for n in (*names, socket.gethostname()) if n)
        self.wrong: dict[str, list[float]] = {}  # address -> when it got a password wrong
        self.codes: dict[str, tuple[Who, float]] = {}  # a phone's sign-in code -> whose, until when (monotonic)

    def who(self, host: str | None, cookie: str | None, asked: tuple[str | None, ...] = ("localhost",)) -> Who | None:
        """Whoever asks from the address `host`, or None when they have to sign in first. `asked`: the names they
        opened the cockpit at; under one that is not ours a network lets nobody in (private_name)."""
        if cookie and (signed := self._signed_in(cookie)) is not None:
            return signed
        if host not in self.networks or not all(private_name(n, self.names) for n in asked):
            return None
        return Who("", self.accounts.network_role, False)

    def login(self, name: str, password: str) -> str | None:
        """The session cookie for a name and its password, or for no name and the token; None when wrong."""
        if name:
            return self._cookie(name, int(time.time()) + COOKIE_MAX_AGE) if self.accounts.check(name, password) else None
        right = self.token is not None and hmac.compare_digest(password.encode(), self.token.encode())
        return self._token_cookie() if right else None

    def phone_code(self, w: Who) -> str:
        """A code a phone signs in with as `w`: once, within QR_S."""
        now = time.monotonic()
        self.codes = {c: v for c, v in self.codes.items() if v[1] > now}
        code = secrets.token_urlsafe(18)
        self.codes[code] = (w, now + QR_S)
        return code

    def scan(self, code: str) -> str | None:
        """The session cookie a phone gets for a code, or None when it is wrong, used or too old."""
        w, until = self.codes.pop(code, (None, 0.0))
        if w is None or until < time.monotonic():
            return None
        if w.name and w.name in self.accounts.all:
            return self._cookie(w.name, int(time.time()) + COOKIE_MAX_AGE)
        if w.name:  # the account is gone
            return None
        self.accounts.keep_phone_key()
        said = f"{PHONE}.{w.role}.{int(time.time()) + COOKIE_MAX_AGE}"
        return f"{said}.{self._phone_mac(said)}"

    def must_wait(self, host: str | None) -> bool:
        since = time.monotonic() - TRIES_S
        self.wrong = {h: recent for h, at in self.wrong.items() if (recent := [t for t in at if t > since])}
        return len(self.wrong.get(host or "", [])) >= TRIES

    def got_wrong(self, host: str | None) -> None:
        self.wrong.setdefault(host or "", []).append(time.monotonic())

    def _signed_in(self, cookie: str) -> Who | None:
        if self.token is not None and hmac.compare_digest(cookie.encode(), self._token_cookie().encode()):
            return Who("", "admin", True)
        if cookie.startswith(PHONE + "."):
            return self._phone(cookie)
        try:
            who, until, _ = cookie.split(".")
            name = base64.urlsafe_b64decode(who).decode()
            expires = int(until)
        except ValueError:
            return None
        a = self.accounts.all.get(name)
        if a is None or expires < time.time() or not hmac.compare_digest(cookie.encode(), self._cookie(name, expires).encode()):
            return None
        return Who(name, a["role"], True)

    def _cookie(self, name: str, until: int) -> str:
        said = f"{base64.urlsafe_b64encode(name.encode()).decode()}.{until}"
        return f"{said}.{hmac.new(bytes.fromhex(self.accounts.all[name]['key']), said.encode(), hashlib.sha256).hexdigest()}"

    def _phone(self, cookie: str) -> Who | None:
        try:
            _, role, until, mac = cookie.split(".")
            expires = int(until)
        except ValueError:
            return None
        said = f"{PHONE}.{role}.{until}"
        if role not in RANK or expires < time.time() or not hmac.compare_digest(mac.encode(), self._phone_mac(said).encode()):
            return None
        return Who("", role, True)  # type: ignore[arg-type]  # one of RANK's

    def _phone_mac(self, said: str) -> str:
        return hmac.new(bytes.fromhex(self.accounts.phone_key), said.encode(), hashlib.sha256).hexdigest()

    def _token_cookie(self) -> str:
        return hmac.new(self.token.encode(), b"amr-cockpit-session-v1", hashlib.sha256).hexdigest()
