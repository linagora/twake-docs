"""A person's e-mail changes in the directory: Docs follows them to the new one."""

from datetime import timedelta

from django.utils import timezone

import pytest

from core import factories, models

from twake.models import EmailChange, Grant, ManagedInvitation, WorkplaceUser

from .test_grant_members import (
    BOB,
    DRIVE,
    GROUP,
    T0,
    T1,
    T2,
    T3,
    T4,
    end_drive,
    post,
    post_drive,
    put,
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


@pytest.fixture
def group(alice):
    document = factories.DocumentFactory(
        title="RH", link_reach="restricted", users=[(alice, "owner")]
    )
    return Grant.objects.create(
        document=document,
        source_kind="group",
        source_id=GROUP,
        organization_id="acme",
        external_id="rh",
        role="reader",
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


def test_rows_rewritten_then_the_change_of_the_stack_keep_the_access(
    admin_client, drive, bob_user
):
    put_source(admin_client, T0, [BOB])
    change(admin_client, OLD, NEW, T1)

    post_drive(admin_client, T2, add=[on_new()], remove=[{"email": OLD}])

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


def test_a_list_naming_the_former_email_after_the_change_keeps_the_access(
    admin_client, drive, bob_user
):
    put_source(admin_client, T0, [BOB])
    change(admin_client, OLD, NEW, T2)

    put_source(admin_client, T3, [BOB])

    assert live(drive) == [(NEW, BOB["workplace_fqdn"])]
    assert role_of(bob_user, drive.document) == "editor"
    assert not models.Invitation.objects.filter(email__iexact=OLD).exists()
    assert not models.User.objects.filter(email__iexact=OLD).exists()


def test_a_group_member_removed_under_the_new_email_loses_the_row(
    admin_client, group, bob_user
):
    post(admin_client, T0, add=[{"email": OLD, "sub": "bob"}])
    assert role_of(bob_user, group.document) == "reader"
    change(admin_client, OLD, NEW, T1)

    post(admin_client, T2, remove=[{"email": NEW, "sub": "bob"}])

    assert live(group) == []
    assert role_of(bob_user, group.document) is None


def test_a_group_member_removed_under_the_former_email_loses_the_row(
    admin_client, group, bob_user
):
    post(admin_client, T0, add=[{"email": OLD, "sub": "bob"}])
    change(admin_client, OLD, NEW, T1)

    post(admin_client, T2, remove=[{"email": OLD, "sub": "bob"}])

    assert live(group) == []
    assert role_of(bob_user, group.document) is None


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


@pytest.mark.parametrize("order", ["in order", "out of order"])
def test_two_changes_end_on_the_last_email(admin_client, drive, bob_user, order):
    put_source(admin_client, T0, [BOB])
    changes = [(OLD, NEW, T1), (NEW, LAST, T2)]
    if order == "out of order":
        changes.reverse()

    for previous, email, as_of in changes:
        assert change(admin_client, previous, email, as_of).status_code == 200

    bob_user.refresh_from_db()
    assert bob_user.email == LAST
    assert live(drive) == [(LAST, BOB["workplace_fqdn"])]
    assert role_of(bob_user, drive.document) == "editor"
    put_source(admin_client, T4, [BOB])
    assert live(drive) == [(LAST, BOB["workplace_fqdn"])]


@pytest.mark.parametrize("order", ["in order", "out of order"])
def test_a_change_undone_comes_back_to_the_first_email(
    admin_client, drive, bob_user, order
):
    put_source(admin_client, T0, [BOB])
    changes = [(OLD, NEW, T1), (NEW, OLD, T2)]
    if order == "out of order":
        changes.reverse()

    for previous, email, as_of in changes:
        assert change(admin_client, previous, email, as_of).status_code == 200

    bob_user.refresh_from_db()
    assert bob_user.email == OLD
    assert live(drive) == [(OLD, BOB["workplace_fqdn"])]
    assert role_of(bob_user, drive.document) == "editor"
    put_source(admin_client, T3, [{**BOB, "email": NEW}])
    assert live(drive) == [(OLD, BOB["workplace_fqdn"])]


def test_the_invitations_of_the_new_email_become_accesses(admin_client, alice, bob_user):
    """Docs refuses an invitation to the e-mail of an account: the former one has
    none, only the new one may."""
    invited = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    held = factories.DocumentFactory(
        link_reach="restricted", users=[(alice, "owner"), (bob_user, "editor")]
    )
    factories.InvitationFactory(document=invited, email=NEW, role="editor", issuer=alice)
    factories.InvitationFactory(document=held, email=NEW, role="reader", issuer=alice)

    change(admin_client, OLD, NEW, T1)

    assert role_of(bob_user, invited) == "editor"
    assert role_of(bob_user, held) == "editor"
    assert not models.Invitation.objects.exists()


def test_without_an_account_a_direct_invitation_takes_the_new_email(
    admin_client, alice
):
    invited = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    factories.InvitationFactory(document=invited, email=OLD, role="editor", issuer=alice)

    change(admin_client, OLD, NEW, T1)

    assert list(models.Invitation.objects.values_list("email", flat=True)) == [NEW]
    bob = factories.UserFactory(sub="bob", email=NEW)
    assert role_of(bob, invited) == "editor"


@pytest.mark.parametrize("roles", [("editor", "reader"), ("reader", "editor")])
def test_two_invitations_of_one_document_become_one_with_the_stronger_role(
    admin_client, alice, roles
):
    """Docs holds one invitation per e-mail and document."""
    invited = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    factories.InvitationFactory(document=invited, email=OLD, role=roles[0], issuer=alice)
    factories.InvitationFactory(document=invited, email=NEW, role=roles[1], issuer=alice)

    assert change(admin_client, OLD, NEW, T1).status_code == 200

    assert list(models.Invitation.objects.values_list("email", "role")) == [
        (NEW, "editor")
    ]


def test_invitations_of_two_former_emails_become_one(admin_client, alice):
    invited = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    change(admin_client, OLD, NEW, T1)
    factories.InvitationFactory(document=invited, email=OLD, role="editor", issuer=alice)
    factories.InvitationFactory(document=invited, email=NEW, role="reader", issuer=alice)

    assert change(admin_client, NEW, LAST, T2).status_code == 200

    assert list(models.Invitation.objects.values_list("email", "role")) == [
        (LAST, "editor")
    ]


def test_an_expired_invitation_does_not_raise_the_role(admin_client, alice, settings):
    invited = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    expired = factories.InvitationFactory(
        document=invited, email=OLD, role="editor", issuer=alice
    )
    factories.InvitationFactory(document=invited, email=NEW, role="reader", issuer=alice)
    models.Invitation.objects.filter(pk=expired.pk).update(
        created_at=expired.created_at
        - timedelta(seconds=settings.INVITATION_VALIDITY_DURATION + 1)
    )

    change(admin_client, OLD, NEW, T1)

    assert list(models.Invitation.objects.values_list("email", "role")) == [
        (NEW, "reader")
    ]


def test_an_invitation_of_a_grant_follows_the_grant(admin_client, drive, alice):
    """Without a Docs account the grant invites; the invitation follows the row."""
    put_source(admin_client, T0, [BOB])
    assert models.Invitation.objects.filter(email=OLD).exists()

    change(admin_client, OLD, NEW, T1)

    assert list(models.Invitation.objects.values_list("email", flat=True)) == [NEW]
    assert live(drive) == [(NEW, BOB["workplace_fqdn"])]


def test_a_direct_invitation_meets_the_one_of_a_grant_on_the_new_email(
    admin_client, drive, plan, alice
):
    """The drive told the new e-mail first: its invitation gives way to the
    direct one, and the grant keeps its row."""
    factories.InvitationFactory(document=plan, email=OLD, role="reader", issuer=alice)
    put_source(admin_client, T0, [{**BOB, "email": NEW}])
    assert models.Invitation.objects.filter(email=NEW).exists()

    assert change(admin_client, OLD, NEW, T1).status_code == 200

    assert list(models.Invitation.objects.values_list("email", "role")) == [
        (NEW, "reader")
    ]
    assert not ManagedInvitation.objects.exists()
    assert live(drive) == [(NEW, BOB["workplace_fqdn"])]
    create_account(admin_client, NEW)
    assert role_of(models.User.objects.get(sub="bob"), plan) == "editor"


@pytest.mark.parametrize(
    "drive_role,group_role", [("editor", "reader"), ("reader", "editor")]
)
def test_the_role_kept_of_an_ended_drive_follows_the_new_email(
    admin_client, drive, group, drive_role, group_role
):
    """A document of the drive is also shared with a group of its owner."""
    document = drive.document
    drive.role = drive_role
    drive.save()
    group.document, group.role = document, group_role
    group.save()
    put(admin_client, group, T0, [BOB])
    put_source(admin_client, T0, [BOB])
    end_drive(admin_client, T1)

    change(admin_client, OLD, NEW, T2)

    assert list(models.Invitation.objects.values_list("email", "role")) == [
        (NEW, drive_role)
    ]
    create_account(admin_client, NEW)
    bob = models.User.objects.get(sub="bob")
    assert role_of(bob, document) == "editor"
    put(admin_client, group, T3, [])
    assert role_of(bob, document) == drive_role


@pytest.mark.parametrize(
    "drive_role,group_role", [("editor", "reader"), ("reader", "editor")]
)
def test_the_role_kept_of_an_ended_drive_reaches_the_account_of_the_new_email(
    admin_client, drive, group, drive_role, group_role
):
    """The account of the new e-mail was created before the change was told."""
    document = drive.document
    drive.role = drive_role
    drive.save()
    group.document, group.role = document, group_role
    group.save()
    put(admin_client, group, T0, [BOB])
    put_source(admin_client, T0, [BOB])
    end_drive(admin_client, T1)
    bob = factories.UserFactory(sub="bob", email=NEW)

    change(admin_client, OLD, NEW, T2)

    assert role_of(bob, document) == "editor"
    put(admin_client, group, T3, [])
    assert role_of(bob, document) == drive_role


def create_account(client, email, sub="bob"):
    return client.post(
        "/twake/users/",
        {"sub": sub, "email": email, "workplace_fqdn": BOB["workplace_fqdn"]},
        format="json",
    )


def test_a_creation_replayed_under_the_former_email_makes_no_second_account(
    admin_client, bob_user
):
    change(admin_client, OLD, NEW, T1)

    assert create_account(admin_client, OLD).status_code == 200

    assert list(models.User.objects.values_list("email", flat=True).filter(sub="bob")) == [
        NEW
    ]
    assert not models.User.objects.filter(email__iexact=OLD).exists()


def test_a_first_creation_under_the_former_email_takes_the_new_one(
    admin_client, plan, alice
):
    factories.InvitationFactory(document=plan, email=OLD, role="editor", issuer=alice)
    change(admin_client, OLD, NEW, T1)

    assert create_account(admin_client, OLD).status_code == 201

    bob = models.User.objects.get(sub="bob")
    assert bob.email == NEW
    assert role_of(bob, plan) == "editor"


def test_a_creation_of_another_sub_under_the_former_email_is_refused(
    admin_client, bob_user
):
    change(admin_client, OLD, NEW, T1)

    assert create_account(admin_client, OLD, sub="carol").status_code == 409

    assert list(models.User.objects.values_list("sub", "email")) == [("bob", NEW)]
    assert EmailChange.objects.filter(previous_email=OLD).exists()


def test_managed_accesses_naming_the_former_email_reach_the_account(
    admin_client, plan, bob_user
):
    change(admin_client, OLD, NEW, T1)

    admin_client.put(
        f"/twake/documents/{plan.pk}/managed-accesses/",
        {"accesses": [{"email": OLD, "role": "editor"}]},
        format="json",
    )

    assert role_of(bob_user, plan) == "editor"
    assert not models.Invitation.objects.exists()


def test_a_share_typed_to_the_former_email_keeps_it(
    admin_client, session_client, plan, bob_user, settings
):
    """A person sharing does not learn the new e-mail from a former one."""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    change(admin_client, OLD, NEW, T1)

    response = session_client.post(
        f"/api/v1.0/twake/documents/{plan.pk}/accesses/",
        {"email": OLD, "role": "reader"},
        format="json",
    )

    assert response.json()["kind"] == "invitation"
    assert role_of(bob_user, plan) is None
    assert list(models.Invitation.objects.values_list("email", flat=True)) == [OLD]


def test_settings_naming_the_former_email_are_applied(admin_client, bob_user):
    change(admin_client, OLD, NEW, T1)

    response = admin_client.put(
        "/twake/users/settings/", {"email": OLD, "language": "fr-fr"}, format="json"
    )

    assert response.json()["applied"] is True
    bob_user.refresh_from_db()
    assert bob_user.language == "fr-fr"


def test_a_gesture_by_the_former_email_is_done_by_the_account(
    admin_client, plan, bob_user
):
    factories.UserDocumentAccessFactory(document=plan, user=bob_user, role="editor")
    change(admin_client, OLD, NEW, T1)

    response = admin_client.post(
        f"/twake/documents/{plan.pk}/gestures/apply/",
        {
            "field": "title",
            "title": "Plan B",
            "as_of": T2,
            "author_email": OLD,
            "author_instance": BOB["workplace_fqdn"],
        },
        format="json",
    )

    assert response.status_code == 200, response.json()
    plan.refresh_from_db()
    assert plan.title == "Plan B"


def test_the_route_needs_the_service_token(session_client):
    assert change(session_client, OLD, NEW, T1).status_code in (401, 403)


def test_the_list_of_a_grant_naming_the_former_email_is_read_at_the_new_one(
    admin_client, group, bob_user
):
    change(admin_client, OLD, NEW, T1)

    put(admin_client, group, T2, [{"email": OLD}])

    assert live(group) == [(NEW, "")]
    assert role_of(bob_user, group.document) == "reader"


def test_an_addition_naming_the_former_email_is_read_at_the_new_one(
    admin_client, group, bob_user
):
    change(admin_client, OLD, NEW, T1)

    post(admin_client, T2, add=[{"email": OLD}])

    assert live(group) == [(NEW, "")]
    assert role_of(bob_user, group.document) == "reader"


def test_the_owner_of_an_ended_drive_named_by_the_former_email_is_found(
    admin_client, drive, bob_user
):
    put_source(admin_client, T0, [{"email": OLD}])
    change(admin_client, OLD, NEW, T1)

    end_drive(admin_client, T2, owner={"email": OLD})

    assert role_of(bob_user, drive.document) == "editor"


@pytest.mark.parametrize(
    "named",
    [{}, {"workplace_fqdn": BOB["workplace_fqdn"]}],
    ids=["by e-mail", "by e-mail and instance"],
)
def test_the_members_a_move_brings_are_read_at_the_new_email(
    admin_client, plan, bob_user, named
):
    change(admin_client, OLD, NEW, T1)

    response = admin_client.post(
        f"/twake/documents/{plan.pk}/gestures/apply/",
        {
            "field": "move",
            "as_of": T2,
            "sub": "alice",
            "arrived": {
                "source_id": DRIVE,
                "owner_instance": "acme.example.net",
                "name": "X",
                "members": [{"email": OLD, **named}],
                "members_as_of": T2,
            },
        },
        format="json",
    )

    assert response.status_code == 200, response.json()
    assert role_of(bob_user, plan) == "editor"
    assert live(plan.twake_grants.get()) == [(NEW, named.get("workplace_fqdn", ""))]


@pytest.mark.parametrize("minutes,expected", [(4, 200), (6, 400)])
def test_a_change_dated_ahead_of_the_clock_is_refused(
    admin_client, bob_user, minutes, expected
):
    as_of = (timezone.now() + timedelta(minutes=minutes)).isoformat()

    assert change(admin_client, OLD, NEW, as_of).status_code == expected

    assert EmailChange.objects.exists() == (expected == 200)
