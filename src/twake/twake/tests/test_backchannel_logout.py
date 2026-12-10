"""A logout at the SSO ends the Docs sessions of the person, through the back-channel.

The token endpoint of the SSO gives no sid, so a Docs session holds none: the
logout token names the person by her sub, with or without a sid.
"""

import time
import uuid
from unittest import mock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mozilla_django_oidc.auth import OIDCAuthenticationBackend
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

ISSUER = "https://sso.example.net"
CLIENT_ID = "docs"
BACKCHANNEL_LOGOUT = "/api/v1.0/backchannel-logout/"
ME = "/api/v1.0/users/me/"

SSO_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def sso(settings):
    settings.OIDC_OP_URL = ISSUER
    settings.OIDC_RP_CLIENT_ID = CLIENT_ID
    settings.OIDC_OP_JWKS_ENDPOINT = f"{ISSUER}/jwks"
    jwk = jwt.PyJWK(
        jwt.algorithms.RSAAlgorithm.to_jwk(SSO_KEY.public_key(), as_dict=True), "RS256"
    )
    with mock.patch.object(
        OIDCAuthenticationBackend, "retrieve_matching_jwk", return_value=jwk
    ):
        yield


def logout_token(sub, sid=None, key=SSO_KEY, iss=ISSUER):
    now = int(time.time())
    claims = {
        "iss": iss,
        "aud": CLIENT_ID,
        "iat": now,
        "exp": now + 60,
        "jti": str(uuid.uuid4()),
        "sub": sub,
        "events": {"http://schemas.openid.net/event/backchannel-logout": {}},
    }
    if sid:
        claims["sid"] = sid
    return jwt.encode(claims, key, algorithm="RS256", headers={"typ": "logout+jwt"})


def logged_in(user):
    """A browser session as the OIDC login leaves it with this SSO: no oidc_sid."""
    client = APIClient()
    client.force_login(user)
    session = client.session
    session["oidc_sid"] = None
    session.save()
    return client


def backchannel_logout(token):
    return APIClient().post(BACKCHANNEL_LOGOUT, {"logout_token": token})


@pytest.mark.parametrize("sid", [None, "sso-session-1"])
def test_a_logout_at_the_sso_ends_the_docs_sessions_of_the_person(alice, bob, sid):
    browsers = [logged_in(alice), logged_in(alice)]
    colleague = logged_in(bob)
    assert browsers[0].get(ME).status_code == 200

    response = backchannel_logout(logout_token(alice.sub, sid))

    assert response.status_code == 204
    assert [browser.get(ME).status_code for browser in browsers] == [401, 401]
    assert colleague.get(ME).status_code == 200


@pytest.mark.parametrize(
    "token",
    [
        pytest.param({"key": OTHER_KEY}, id="another-key"),
        pytest.param({"iss": "https://other-sso.example.net"}, id="another-issuer"),
    ],
)
def test_a_logout_token_not_from_the_sso_is_refused(alice, token):
    browser = logged_in(alice)

    response = backchannel_logout(logout_token(alice.sub, **token))

    assert response.status_code == 400
    assert browser.get(ME).status_code == 200
