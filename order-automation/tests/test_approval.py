import time

import pytest

from order_automation.approval import (
    TokenPayload,
    build_approval_links,
    sign_token,
    verify_token,
)


def test_round_trip_token():
    secret = "s3cret"
    p = TokenPayload(run_id="abc", action="approve", exp=int(time.time()) + 60)
    tok = sign_token(p, secret)
    decoded = verify_token(tok, secret)
    assert decoded.run_id == "abc"
    assert decoded.action == "approve"


def test_bad_signature_rejected():
    secret = "s3cret"
    p = TokenPayload(run_id="abc", action="approve", exp=int(time.time()) + 60)
    tok = sign_token(p, secret)
    with pytest.raises(ValueError, match="Bad signature"):
        verify_token(tok, "different-secret")


def test_expired_rejected():
    secret = "s3cret"
    p = TokenPayload(run_id="abc", action="approve", exp=int(time.time()) - 1)
    tok = sign_token(p, secret)
    with pytest.raises(ValueError, match="expired"):
        verify_token(tok, secret)


def test_action_validated():
    secret = "s3cret"
    with pytest.raises(ValueError):
        # Manually craft a token with a bogus action. Easiest path: round-trip a valid one,
        # then verify rejects it because the contained action is bad.
        p = TokenPayload(run_id="abc", action="not-an-action", exp=int(time.time()) + 60)
        tok = sign_token(p, secret)
        verify_token(tok, secret)


def test_build_links_contains_run_id_and_distinct_actions():
    a, r = build_approval_links("https://example.test/exec", "run-1", "secret", 1)
    assert a.startswith("https://example.test/exec?t=")
    assert r.startswith("https://example.test/exec?t=")
    assert a != r
