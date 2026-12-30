"""A change of e-mail is told while a member list is being written: the list
must not leave the former e-mail behind."""

import threading
from unittest import mock

from django.db import connection

import pytest
from rest_framework.test import APIClient

from core import factories

from twake import views
from twake.models import Grant

from .conftest import S2S_TOKEN
from .test_email_change import NEW, OLD, change, live
from .test_grant_members import BOB, DRIVE, GROUP, T1, T2, post, put, put_source

pytestmark = pytest.mark.django_db(transaction=True)


def client():
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {S2S_TOKEN}")
    return api


def grant_of(source_kind, source_id):
    document = factories.DocumentFactory(link_reach="restricted")
    return Grant.objects.create(
        document=document, source_kind=source_kind, source_id=source_id, role="reader"
    )


def tell_change():
    try:
        change(client(), OLD, NEW, T1)
    finally:
        connection.close()


@pytest.mark.parametrize(
    "source,write",
    [
        (("group", GROUP), lambda grant: put(client(), grant, T2, [{"email": OLD}])),
        (("shared_drive", DRIVE), lambda _: put_source(client(), T2, [{"email": OLD}])),
        (("group", GROUP), lambda _: post(client(), T2, add=[{"email": OLD}])),
    ],
    ids=["list of a grant", "list of a source", "addition to a source"],
)
def test_a_change_told_during_a_member_write_waits_for_it(source, write):
    factories.UserFactory(sub="bob", email=OLD)
    grant = grant_of(*source)
    original = views.write_member
    changing = threading.Thread(target=tell_change)

    def crossing(*args, **kwargs):
        changing.start()
        # Done at once without the lock; still waiting for this write with it
        changing.join(timeout=1)
        return original(*args, **kwargs)

    with mock.patch.object(views, "write_member", crossing):
        assert write(grant).status_code == 200
    changing.join()

    assert live(grant) == [(NEW, "")]


@pytest.mark.parametrize(
    "in_drive,during",
    [(False, "write_member"), (True, "ensure_drive_grant")],
    ids=["entering", "already in"],
)
def test_a_change_told_during_a_move_waits_for_it(alice, in_drive, during):
    """Entering, the change comes between the read of the members and their write.
    Already in the drive, the move has locked a row the change renames under: it
    must hold the changes before that, or each waits for the other."""
    factories.UserFactory(sub="bob", email=OLD)
    document = factories.DocumentFactory(
        link_reach="restricted", users=[(alice, "owner")]
    )
    if in_drive:
        Grant.objects.create(
            document=document,
            source_kind="shared_drive",
            source_id=DRIVE,
            owner_instance="acme.example.net",
            role="editor",
        ).members.create(email=OLD, at=T1)
    original = getattr(views, during)
    told = []

    def tell():
        try:
            told.append(change(client(), OLD, NEW, T1).status_code)
        finally:
            connection.close()

    changing = threading.Thread(target=tell)

    def crossing(*args, **kwargs):
        done = original(*args, **kwargs) if in_drive else None
        changing.start()
        changing.join(timeout=1)
        return done if in_drive else original(*args, **kwargs)

    arrived = {
        "source_id": DRIVE,
        "owner_instance": "acme.example.net",
        "name": "X",
        "members": [{"email": OLD}],
        "members_as_of": T2,
    }
    with mock.patch.object(views, during, crossing):
        response = client().post(
            f"/twake/documents/{document.pk}/gestures/apply/",
            {"field": "move", "as_of": T2, "sub": "alice", "arrived": arrived},
            format="json",
        )
    changing.join()

    assert (response.status_code, told) == (200, [200])
    assert live(document.twake_grants.get()) == [(NEW, "")]


def test_a_change_told_between_two_batches_of_a_list_is_read_by_the_next():
    factories.UserFactory(sub="bob", email=OLD)
    grants = [grant_of("shared_drive", DRIVE) for _ in range(2)]
    original = views.write_source_batch
    told = []

    def between(*args, **kwargs):
        documents = original(*args, **kwargs)
        if not told:
            told.append(change(client(), OLD, NEW, T1))
        return documents

    with (
        mock.patch.object(views, "SOURCE_BATCH", 1),
        mock.patch.object(views, "write_source_batch", between),
    ):
        assert put_source(client(), T2, [BOB]).status_code == 200

    assert [live(grant) for grant in grants] == [[(NEW, BOB["workplace_fqdn"])]] * 2
