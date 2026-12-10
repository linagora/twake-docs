"""The on-behalf authentication: the service token plus the user's sub."""

import pytest
from rest_framework.test import APIClient

from core import factories

from twake.models import WorkplaceUser

pytestmark = pytest.mark.django_db

DOCUMENTS = "/api/v1.0/documents/"


def test_on_behalf_acts_as_the_user(alice, bob, on_behalf):
    """The permissions of Docs apply to the named user."""
    doc = factories.DocumentFactory(
        users=[(alice, "owner")], title="A", link_reach="restricted"
    )

    response = on_behalf(alice).get(f"{DOCUMENTS}{doc.pk}/")
    assert response.status_code == 200
    assert response.json()["user_role"] == "owner"

    assert on_behalf(bob).get(f"{DOCUMENTS}{doc.pk}/").status_code == 403

    factories.UserDocumentAccessFactory(document=doc, user=bob, role="reader")
    assert on_behalf(bob).get(f"{DOCUMENTS}{doc.pk}/").json()["user_role"] == "reader"


def test_on_behalf_reads_one_document_and_nothing_else(alice, on_behalf):
    """The list, a write, a subroute: refused, the token is not a session."""
    doc = factories.DocumentFactory(users=[(alice, "owner")], link_reach="restricted")
    assert on_behalf(alice).get(DOCUMENTS).status_code == 401
    assert on_behalf(alice).get(f"{DOCUMENTS}{doc.pk}/accesses/").status_code == 401
    response = on_behalf(alice).patch(
        f"{DOCUMENTS}{doc.pk}/", {"title": "B"}, format="json"
    )
    assert response.status_code == 401


def test_on_behalf_refuses_a_bad_token_or_an_unknown_sub(alice):
    """A wrong token or an unknown user get 403, never a session."""
    doc = factories.DocumentFactory(users=[(alice, "owner")], link_reach="restricted")
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer wrong", HTTP_X_USER_SUB="alice")
    assert client.get(f"{DOCUMENTS}{doc.pk}/").status_code in (401, 403)
    client.credentials(
        HTTP_AUTHORIZATION="Bearer s2s-test-token", HTTP_X_USER_SUB="nobody"
    )
    assert client.get(f"{DOCUMENTS}{doc.pk}/").status_code in (401, 403)


def by_instance(instance, sub="instance-id", **headers):
    """The stack names a person by an id of her instance Docs does not know."""
    client = APIClient()
    client.credentials(
        HTTP_AUTHORIZATION="Bearer s2s-test-token",
        HTTP_X_USER_SUB=sub,
        HTTP_X_USER_INSTANCE=instance,
        **headers,
    )
    return client


def test_on_behalf_finds_the_person_by_her_instance(alice, bob, workplaces):
    doc = factories.DocumentFactory(users=[(alice, "owner")], link_reach="restricted")
    for client in (
        by_instance("https://alice.example.net"),
        by_instance("alice.example.net", HTTP_X_USER_EMAIL="alice.contact@example.org"),
    ):
        response = client.get(f"{DOCUMENTS}{doc.pk}/")
        assert response.status_code == 200
        assert response.json()["user_role"] == "owner"
    assert by_instance("bob.example.net", sub="alice").get(f"{DOCUMENTS}{doc.pk}/").status_code == 403


def test_on_behalf_refuses_an_instance_of_nobody_several_or_a_bad_port(
    alice, workplaces
):
    doc = factories.DocumentFactory(users=[(alice, "owner")], link_reach="restricted")
    url = f"{DOCUMENTS}{doc.pk}/"
    assert by_instance("nowhere.example.net", sub="alice").get(url).status_code == 401
    assert by_instance("alice.example.net:99999").get(url).status_code == 401
    twin = factories.UserFactory(sub="twin", email="alice@example.com")
    WorkplaceUser.objects.create(user=twin, workplace_fqdn="alice.example.net")
    assert by_instance("alice.example.net").get(url).status_code == 401


def test_without_the_header_the_session_applies(alice, session_client):
    """A plain session request still works."""
    doc = factories.DocumentFactory(users=[(alice, "owner")], link_reach="restricted")
    assert session_client.get(f"{DOCUMENTS}{doc.pk}/").status_code == 200
