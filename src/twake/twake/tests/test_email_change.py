"""A person's e-mail changes in the directory: Docs follows them to the new one."""

import pytest

from core import factories

from twake.models import EmailChange, Grant, WorkplaceUser

from .test_grant_members import (
    BOB,
    DRIVE,
    T0,
    T1,
    T2,
    post_drive,
    put_source,
    role_of,
)

pytestmark = pytest.mark.django_db

OLD = BOB["email"]
NEW = "bob.new@docs-drive.test"
LAST = "bob.last@docs-drive.test"


@pytest.fixture
def bob_user():
    user = factories.UserFactory(sub="bob", email=OLD, language="en-us")
    WorkplaceUser.objects.create(user=user, workplace_fqdn=BOB["workplace_fqdn"])
    return user


@pytest.fixture
def plan(alice):
    return factories.DocumentFactory(
        title="Plan", link_reach="restricted", users=[(alice, "owner")]
    )


@pytest.fixture
def drive(plan):
    return Grant.objects.create(
        document=plan,
        source_kind="shared_drive",
        source_id=DRIVE,
        owner_instance="acme.example.net",
        role="editor",
    )


def change(client, previous, email, as_of):
    return client.post(
        "/twake/users/email/",
        {"previous_email": previous, "email": email, "as_of": as_of},
        format="json",
    )


def live(grant):
    return sorted(
        grant.members.filter(removed=False).values_list("email", "workplace_fqdn")
    )


def on_new(email=NEW):
    return {"email": email, "workplace_fqdn": BOB["workplace_fqdn"], "read_only": False}


def test_the_account_and_the_rows_take_the_new_email(admin_client, drive, bob_user):
    put_source(admin_client, T0, [BOB])

    response = change(admin_client, OLD, NEW, T1)

    assert response.status_code == 200
    bob_user.refresh_from_db()
    assert bob_user.email == NEW
    assert live(drive) == [(NEW, BOB["workplace_fqdn"])]
    assert role_of(bob_user, drive.document) == "editor"


def test_the_change_of_the_stack_then_the_rows_rewritten_keep_one_row(
    admin_client, drive, bob_user
):
    put_source(admin_client, T0, [BOB])
    post_drive(admin_client, T1, add=[on_new()], remove=[{"email": OLD}])

    response = change(admin_client, OLD, NEW, T2)

    assert response.status_code == 200
    assert drive.members.filter(email=NEW).count() == 1
    assert live(drive) == [(NEW, BOB["workplace_fqdn"])]
    assert role_of(bob_user, drive.document) == "editor"


def test_two_accounts_are_never_merged(admin_client, drive, bob_user):
    put_source(admin_client, T0, [BOB])
    other = factories.UserFactory(sub="bob-again", email=NEW)

    response = change(admin_client, OLD, NEW, T1)

    assert response.status_code == 409
    bob_user.refresh_from_db()
    other.refresh_from_db()
    assert (bob_user.email, other.email) == (OLD, NEW)
    assert live(drive) == [(OLD, BOB["workplace_fqdn"])]
    assert not EmailChange.objects.exists()


def test_an_account_already_on_the_new_email_is_no_conflict(
    admin_client, drive, bob_user
):
    """Docs renames the account itself at the sign in."""
    put_source(admin_client, T0, [BOB])
    bob_user.email = NEW
    bob_user.save()

    assert change(admin_client, OLD, NEW, T1).status_code == 200

    assert live(drive) == [(NEW, BOB["workplace_fqdn"])]
    assert role_of(bob_user, drive.document) == "editor"


def test_the_same_email_in_another_case_moves_nothing(admin_client, drive, bob_user):
    put_source(admin_client, T0, [BOB])

    response = change(admin_client, OLD.upper(), OLD, T1)

    assert response.status_code == 200
    assert response.json()["changed"] is False
    assert not EmailChange.objects.exists()
    assert live(drive) == [(OLD, BOB["workplace_fqdn"])]


@pytest.mark.parametrize("again", [T1, T0])
def test_a_change_given_again_or_older_does_nothing(admin_client, drive, bob_user, again):
    put_source(admin_client, T0, [BOB])
    change(admin_client, OLD, NEW, T1)

    response = change(admin_client, OLD, LAST, again)

    assert response.json()["changed"] is False
    bob_user.refresh_from_db()
    assert bob_user.email == NEW
    assert live(drive) == [(NEW, BOB["workplace_fqdn"])]


def test_the_same_change_twice_changes_once(admin_client, drive, bob_user):
    put_source(admin_client, T0, [BOB])

    first = change(admin_client, OLD, NEW, T1)
    second = change(admin_client, OLD, NEW, T1)

    assert (first.json()["changed"], second.json()["changed"]) == (True, False)
    assert live(drive) == [(NEW, BOB["workplace_fqdn"])]


def test_the_route_needs_the_service_token(session_client):
    assert change(session_client, OLD, NEW, T1).status_code in (401, 403)
