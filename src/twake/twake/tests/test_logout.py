"""Logging out of Docs ends its session at once, then sends the person to the SSO.

The logout page of the SSO does not come back to Docs: a session kept until
that return would never end.
"""

from urllib.parse import parse_qs, urlsplit

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

SSO_LOGOUT = "https://sso.example.net/oauth2/logout"
LOGOUT = "/api/v1.0/logout/"
ME = "/api/v1.0/users/me/"


@pytest.fixture(autouse=True)
def sso(settings):
    settings.OIDC_OP_LOGOUT_ENDPOINT = SSO_LOGOUT
    settings.OIDC_RP_CLIENT_ID = "docs"
    settings.LOGOUT_REDIRECT_URL = "https://docs.example.net/"


def logged_in(user, id_token="the-id-token"):
    client = APIClient()
    client.force_login(user)
    if id_token:
        session = client.session
        session["oidc_id_token"] = id_token
        session.save()
    return client


@pytest.mark.parametrize("method", ["get", "post"])
def test_the_logout_ends_the_docs_session_then_goes_to_the_sso(alice, method):
    browser = logged_in(alice)

    response = getattr(browser, method)(LOGOUT)

    assert response.status_code == 302
    location = urlsplit(response["Location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == SSO_LOGOUT
    assert parse_qs(location.query) == {
        "id_token_hint": ["the-id-token"],
        "client_id": ["docs"],
    }
    assert browser.get(ME).status_code == 401


def test_without_an_id_token_the_logout_stays_in_docs(alice):
    browser = logged_in(alice, id_token=None)

    response = browser.get(LOGOUT)

    assert response.status_code == 302
    assert response["Location"] == "https://docs.example.net/"
    assert browser.get(ME).status_code == 401


def test_without_a_logout_endpoint_the_logout_stays_in_docs(alice, settings):
    settings.OIDC_OP_LOGOUT_ENDPOINT = None
    browser = logged_in(alice)

    response = browser.get(LOGOUT)

    assert response["Location"] == "https://docs.example.net/"
    assert browser.get(ME).status_code == 401
