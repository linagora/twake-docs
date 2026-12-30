"""Leaving a document a grant gives (MBR-11, MBR-12): the next recompute of the
grant would give it back, so Docs refuses, and names the group or the drive."""

from unittest import mock

from django.utils import timezone

import pytest
from rest_framework.test import APIClient

from core import factories, models

from twake import middleware, views
from twake.models import Grant, GrantMember, ManagedAccess, WorkplaceUser

pytestmark = pytest.mark.django_db

API = "/api/v1.0/"


@pytest.fixture
def plan(alice):
    return factories.DocumentFactory(
        title="Plan", link_reach="restricted", users=[(alice, "owner")]
    )


@pytest.fixture
def team(plan, bob):
    """The drive « Équipe » gives bob the document as an editor."""
    grant = Grant.objects.create(
        document=plan,
        source_kind="shared_drive",
        source_id="team",
        name="Équipe",
        owner_instance="acme.example.net",
        role="editor",
    )
    GrantMember.objects.create(grant=grant, email=bob.email.lower(), at=timezone.now())
    return grant


def client_of(user):
    client = APIClient()
    client.force_login(user)
    return client


def held(plan, bob, previous=""):
    access = models.DocumentAccess.objects.create(document=plan, user=bob, role="editor")
    ManagedAccess.objects.create(access=access, previous_role=previous)
    return access


def test_leaving_a_document_a_drive_gives_is_refused(plan, team, bob):
    access = held(plan, bob)

    response = client_of(bob).post(f"{API}documents/{plan.pk}/leave/")

    assert response.status_code == 403
    assert response.json() == {"code": "held_by_grant", "grants": ["Équipe"]}
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "editor"


def test_leaving_names_the_drive_that_knows_the_member_by_their_instance(plan, team, bob):
    """A member of a drive is recognised by their instance first: the
    refusal still names the drive."""
    WorkplaceUser.objects.create(user=bob, workplace_fqdn="bob.example.net")
    team.members.update(email="", workplace_fqdn="bob.example.net")
    held(plan, bob)

    response = client_of(bob).post(f"{API}documents/{plan.pk}/leave/")

    assert response.status_code == 403
    assert response.json() == {"code": "held_by_grant", "grants": ["Équipe"]}


def test_deleting_her_own_access_a_drive_gives_is_refused(plan, team, bob):
    access = held(plan, bob)

    response = client_of(bob).delete(f"{API}documents/{plan.pk}/accesses/{access.pk}/")

    assert response.status_code == 403
    assert response.json()["code"] == "held_by_grant"
    assert models.DocumentAccess.objects.filter(pk=access.pk).exists()


def test_leaving_drops_only_the_direct_role_when_a_drive_gives_the_document_too(
    plan, team, bob
):
    """Shared by hand as an administrator, and editor through the drive: leaving
    takes the direct role away, the role of the drive stays."""
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")

    response = client_of(bob).post(f"{API}documents/{plan.pk}/leave/")

    assert response.status_code == 204
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "editor"
    assert ManagedAccess.objects.get(access=access).previous_role == ""


def test_leaving_a_document_no_grant_gives_is_left_to_docs(plan, bob):
    models.DocumentAccess.objects.create(document=plan, user=bob, role="editor")

    response = client_of(bob).post(f"{API}documents/{plan.pk}/leave/")

    assert response.status_code == 204
    assert not models.DocumentAccess.objects.filter(document=plan, user=bob).exists()


def test_an_administrator_removing_a_direct_role_leaves_the_role_of_the_drive(
    plan, team, alice, bob
):
    """bob was shared by hand and is editor through the drive: alice removes
    his line, only the direct role goes (twake-qa of 01/12, RV-01)."""
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")

    response = client_of(alice).delete(f"{API}documents/{plan.pk}/accesses/{access.pk}/")

    assert response.status_code == 204
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "editor"
    assert ManagedAccess.objects.get(access=access).previous_role == ""


def test_an_administrator_removing_the_line_of_a_drive_is_refused(plan, team, alice, bob):
    access = held(plan, bob)

    response = client_of(alice).delete(f"{API}documents/{plan.pk}/accesses/{access.pk}/")

    assert response.status_code == 403
    assert response.json() == {"code": "held_by_grant", "grants": ["Équipe"]}
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "editor"


def test_a_reader_cannot_remove_the_direct_role_of_another(plan, team, bob):
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")
    carol = factories.UserFactory()
    models.DocumentAccess.objects.create(document=plan, user=carol, role="reader")

    response = client_of(carol).delete(f"{API}documents/{plan.pk}/accesses/{access.pk}/")

    assert response.status_code == 403
    assert response.json().get("code") != "held_by_grant"
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "administrator"


def csrf_client_of(user):
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(user)
    return client


def test_leaving_needs_the_csrf_token(plan, team, bob):
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")

    response = csrf_client_of(bob).post(f"{API}documents/{plan.pk}/leave/")

    assert response.status_code == 403
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "administrator"


def test_removing_a_line_needs_the_csrf_token(plan, team, alice, bob):
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")

    response = csrf_client_of(alice).delete(
        f"{API}documents/{plan.pk}/accesses/{access.pk}/"
    )

    assert response.status_code == 403
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "administrator"


def test_a_line_is_removed_under_its_own_document_only(plan, team, alice, bob):
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")
    other = factories.DocumentFactory(users=[(alice, "owner")])

    client_of(alice).delete(f"{API}documents/{other.pk}/accesses/{access.pk}/")

    assert models.DocumentAccess.objects.get(pk=access.pk).role == "administrator"


# twake-qa of 01/12, INH-01: a role changed in the modal is the direct role


def set_role(user, plan, access, role):
    return client_of(user).patch(
        f"{API}documents/{plan.pk}/accesses/{access.pk}/", {"role": role}, format="json"
    )


def test_a_lowered_direct_role_keeps_the_role_of_the_drive_and_stays_lowered(
    plan, team, alice, bob
):
    """bob, administrator by hand and editor through the drive, lowered to
    reader: editor while the drive gives it, reader once it does not."""
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")

    response = set_role(alice, plan, access, "reader")

    assert response.status_code == 200, response.content
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "editor"
    assert ManagedAccess.objects.get(access=access).previous_role == "reader"

    team.members.update(removed=True)
    views.recompute_accesses(plan, notify=False)
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "reader"


def test_a_raised_direct_role_outlives_the_drive(plan, team, alice, bob):
    access = held(plan, bob, previous="reader")

    response = set_role(alice, plan, access, "administrator")

    assert response.status_code == 200, response.content
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "administrator"
    team.members.update(removed=True)
    views.recompute_accesses(plan, notify=False)
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "administrator"


def test_a_role_change_refused_by_docs_changes_nothing(plan, team, bob):
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")
    carol = factories.UserFactory()
    models.DocumentAccess.objects.create(document=plan, user=carol, role="reader")

    response = set_role(carol, plan, access, "reader")

    assert response.status_code == 403
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "administrator"
    assert ManagedAccess.objects.get(access=access).previous_role == "administrator"


def test_a_refused_role_change_leaves_a_lower_direct_role_as_it_is(plan, team, bob):
    """Reader by hand, editor through the drive: a refused change must not
    make the role of the drive, nor the one asked, the direct role."""
    access = held(plan, bob, previous="reader")
    carol = factories.UserFactory()
    models.DocumentAccess.objects.create(document=plan, user=carol, role="reader")

    response = set_role(carol, plan, access, "administrator")

    assert response.status_code == 403
    assert ManagedAccess.objects.get(access=access).previous_role == "reader"
    team.members.update(removed=True)
    views.recompute_accesses(plan, notify=False)
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "reader"


def test_a_line_of_the_drive_made_owner_stays_owner(plan, team, alice, bob):
    """Editor through the drive only, made owner in the dialog: the access is
    direct from now on, a recompute does not take it away (review of
    61a873969, A1)."""
    access = held(plan, bob)

    response = set_role(alice, plan, access, "owner")

    assert response.status_code == 200, response.content
    assert not ManagedAccess.objects.filter(access=access).exists()
    views.recompute_accesses(plan, notify=False)
    team.members.update(removed=True)
    views.recompute_accesses(plan, notify=False)
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "owner"


def test_the_direct_role_is_the_one_asked_even_if_a_recompute_runs_meanwhile(
    plan, team, alice, bob
):
    """The role is read from the request: a recompute between the write of
    Docs and this one would have the role of the drive taken for it."""
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")
    real = middleware.hold_direct_role

    def recompute_first(*args):
        models.DocumentAccess.objects.filter(pk=access.pk).update(role="editor")
        return real(*args)

    with mock.patch.object(middleware, "hold_direct_role", side_effect=recompute_first):
        response = set_role(alice, plan, access, "reader")

    assert response.status_code == 200, response.content
    assert ManagedAccess.objects.get(access=access).previous_role == "reader"


# Crash-- (CTO), 01/12: an administrator through a grant only does not give
# herself a direct role, her access follows the grant


@pytest.fixture
def admin_by_team(plan, team, bob):
    team.role = "administrator"
    team.save(update_fields=["role"])
    access = held(plan, bob)
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")
    return access


@pytest.mark.parametrize("role", ["owner", "administrator", "reader"])
def test_an_administrator_by_a_drive_cannot_set_her_own_role(
    plan, bob, admin_by_team, role
):
    response = set_role(bob, plan, admin_by_team, role)

    assert response.status_code == 403
    assert response.json()["code"] == "own_role_from_grant"
    assert ManagedAccess.objects.get(access=admin_by_team).previous_role == ""
    assert (
        models.DocumentAccess.objects.get(pk=admin_by_team.pk).role == "administrator"
    )


def test_an_administrator_by_a_drive_cannot_share_with_herself(
    plan, bob, admin_by_team
):
    response = client_of(bob).post(
        f"{API}twake/documents/{plan.pk}/accesses/",
        {"email": bob.email, "role": "owner"},
        format="json",
    )

    assert response.status_code == 403
    assert response.json()["code"] == "own_role_from_grant"
    assert ManagedAccess.objects.get(access=admin_by_team).previous_role == ""


def test_a_direct_administrator_still_sets_her_own_role(plan, team, bob):
    access = held(plan, bob, previous="administrator")
    models.DocumentAccess.objects.filter(pk=access.pk).update(role="administrator")

    response = set_role(bob, plan, access, "reader")

    assert response.status_code == 200, response.content
    assert ManagedAccess.objects.get(access=access).previous_role == "reader"
