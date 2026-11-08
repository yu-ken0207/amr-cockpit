"""Who may use the cockpit.

Two ways in, configurable together:
- allow_networks: requests from these networks need no login (for example localhost or a VPN);
- token: anyone else signs in once with the token and gets a session cookie.
The cookie is an HMAC of the token, so changing the token signs everybody out.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress

COOKIE = "amr_cockpit_session"
COOKIE_MAX_AGE = 30 * 24 * 3600


class Auth:
    def __init__(self, token: str | None, allow_networks: list[str]):
        self.token = token or None
        self.networks = [ipaddress.ip_network(n, strict=False) for n in allow_networks]

    @property
    def login_available(self) -> bool:
        return self.token is not None

    def network_allowed(self, host: str | None) -> bool:
        try:
            ip = ipaddress.ip_address(host or "")
        except ValueError:
            return False
        return any(ip in n for n in self.networks)

    def session_value(self) -> str | None:
        if not self.token:
            return None
        return hmac.new(self.token.encode(), b"amr-cockpit-session-v1", hashlib.sha256).hexdigest()

    def token_ok(self, token: str) -> bool:
        return bool(self.token) and hmac.compare_digest(token.encode(), self.token.encode())

    def authorized(self, host: str | None, cookie: str | None) -> bool:
        if self.network_allowed(host):
            return True
        expected = self.session_value()
        return expected is not None and cookie is not None and hmac.compare_digest(cookie, expected)
