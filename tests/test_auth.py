from amr_cockpit.auth import Auth


def test_allowed_network_needs_no_login():
    a = Auth(None, ["127.0.0.0/8", "198.51.100.0/24"])  # documentation addresses (RFC 5737)
    assert a.authorized("127.0.0.1", None)
    assert a.authorized("198.51.100.7", None)
    assert not a.authorized("203.0.113.5", None)
    assert not a.login_available


def test_token_login_cookie():
    a = Auth("s3cret", [])
    assert a.login_available and a.token_ok("s3cret") and not a.token_ok("wrong")
    assert a.authorized("203.0.113.5", a.session_value())
    assert not a.authorized("203.0.113.5", "forged")
    assert Auth("other", []).session_value() != a.session_value()


def test_bad_host_is_not_allowed():
    assert not Auth(None, ["0.0.0.0/0"]).authorized("testclient", None)
