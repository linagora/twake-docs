"""No own direct role from a grant, on the document or one of its subpages
(Crash--, 01/12); the others are still managed. From the probes of the review
of 0e634097 (v10)."""

from django.utils import timezone

import pytest
from rest_framework.test import APIClient

from core import factories, models

from twake import views
from twake.models import Grant, GrantMember, ManagedAccess

pytestmark = pytest.mark.django_db
API = "/api/v1.0/"


def client_of(user):
    client = APIClient()
    client.force_login(user)
    return client


@pytest.fixture
def tree(alice, bob):
    """A drive gives bob administrator on the parent; the subpage has no line for him."""
    parent = factories.DocumentFactory(
        title="P", link_reach="restricted", users=[(alice, "owner")]
    )
    child = factories.DocumentFactory(parent=parent, title="C", link_reach="restricted")
    grant = Grant.objects.create(
        document=parent,
        source_kind="shared_drive",
        source_id="team",
        name="Équipe",
        owner_instance="acme.example.net",
        role="administrator",
    )
    GrantMember.objects.create(grant=grant, email=bob.email.lower(), at=timezone.now())
    views.recompute_accesses(parent, notify=False)
    assert parent.get_role(bob) == "administrator"
    return parent, child, grant


def test_an_admin_by_grant_on_the_parent_does_not_share_a_subpage_with_herself(
    tree, bob
):
    parent, child, grant = tree

    response = client_of(bob).post(
        f"{API}twake/documents/{child.pk}/accesses/",
        {"email": bob.email, "role": "administrator"},
        format="json",
    )

    assert (response.status_code, response.json()["code"]) == (
        403,
        "own_role_from_grant",
    )
    grant.members.update(removed=True)
    views.recompute_accesses(parent, notify=False)
    assert child.get_role(bob) is None


def test_the_route_of_docs_gives_her_no_own_access_on_a_subpage(tree, bob):
    parent, child, grant = tree

    response = client_of(bob).post(
        f"{API}documents/{child.pk}/accesses/",
        {"user_id": str(bob.pk), "role": "administrator"},
        format="json",
    )

    assert (response.status_code, response.json()["code"]) == (
        403,
        "own_role_from_grant",
    )
    grant.members.update(removed=True)
    views.recompute_accesses(parent, notify=False)
    assert child.get_role(bob) is None


def test_an_admin_by_grant_still_changes_the_role_of_another(tree, bob):
    parent, _, _ = tree
    carol = factories.UserFactory(email="carol@example.com")
    access = models.DocumentAccess.objects.create(
        document=parent, user=carol, role="reader"
    )

    response = client_of(bob).patch(
        f"{API}documents/{parent.pk}/accesses/{access.pk}/",
        {"role": "editor"},
        format="json",
    )

    assert response.status_code == 200, response.content
    access.refresh_from_db()
    assert access.role == "editor"


def test_an_admin_by_grant_still_gives_a_subpage_to_another(tree, bob):
    _, child, _ = tree
    carol = factories.UserFactory(email="carol@example.com")

    response = client_of(bob).post(
        f"{API}documents/{child.pk}/accesses/",
        {"user_id": str(carol.pk), "role": "reader"},
        format="json",
    )

    assert response.status_code == 201, response.content


def test_a_direct_admin_under_a_grant_still_sets_her_own_role(alice, bob):
    doc = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    grant = Grant.objects.create(
        document=doc,
        source_kind="shared_drive",
        source_id="team",
        owner_instance="acme.example.net",
        role="editor",
    )
    GrantMember.objects.create(grant=grant, email=bob.email.lower(), at=timezone.now())
    access = models.DocumentAccess.objects.create(
        document=doc, user=bob, role="administrator"
    )
    ManagedAccess.objects.create(access=access, previous_role="administrator")

    response = client_of(bob).patch(
        f"{API}documents/{doc.pk}/accesses/{access.pk}/",
        {"role": "editor"},
        format="json",
    )

    assert response.status_code == 200, response.content


def test_a_role_set_as_a_form_is_held_too(alice, bob):
    doc = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    grant = Grant.objects.create(
        document=doc,
        source_kind="shared_drive",
        source_id="team",
        owner_instance="acme.example.net",
        role="editor",
    )
    GrantMember.objects.create(grant=grant, email=bob.email.lower(), at=timezone.now())
    views.recompute_accesses(doc, notify=False)
    access = models.DocumentAccess.objects.get(document=doc, user=bob)

    response = client_of(alice).patch(
        f"{API}documents/{doc.pk}/accesses/{access.pk}/",
        {"role": "administrator"},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    views.recompute_accesses(doc, notify=False)
    assert models.DocumentAccess.objects.get(pk=access.pk).role == "administrator"


# Crash-- (CTO), 01/12: the decision covers moving a page under one's own
# document too (review v11)


def move(user, page, target):
    return client_of(user).post(
        f"{API}documents/{page.pk}/move/",
        {"target_document_id": str(target.pk), "position": "first-child"},
        format="json",
    )


def test_an_admin_by_grant_does_not_take_a_subpage_under_her_own_document(
    tree, alice, bob
):
    parent, child, grant = tree
    mine = factories.DocumentFactory(title="Mine", users=[(bob, "owner")])

    response = move(bob, child, mine)

    assert (response.status_code, response.json()["code"]) == (
        403,
        "own_role_from_grant",
    )
    child.refresh_from_db()
    assert child.get_parent() == parent
    grant.members.update(removed=True)
    views.recompute_accesses(parent, notify=False)
    assert child.get_role(alice) == "owner"


def move_to(user, page, target, position):
    return client_of(user).post(
        f"{API}documents/{page.pk}/move/",
        {"target_document_id": str(target.pk), "position": position},
        format="json",
    )


def test_an_admin_by_grant_still_tidies_the_tree_of_the_drive(tree, bob):
    """The page stays under the root the drive holds: it is still the drive's."""
    parent, child, _ = tree
    other = factories.DocumentFactory(parent=parent, title="D")

    under = move_to(bob, child, other, "first-child")
    assert under.status_code == 200, under.content
    beside = move_to(bob, child, other, "left")
    assert beside.status_code == 200, beside.content
    back = move_to(bob, child, parent, "last-child")
    assert back.status_code == 200, back.content


def test_an_admin_by_grant_does_not_take_a_page_out_beside_the_root(tree, alice, bob):
    parent, child, _ = tree

    response = move_to(bob, child, parent, "left")

    assert (response.status_code, response.json()["code"]) == (
        403,
        "own_role_from_grant",
    )
    child.refresh_from_db()
    assert child.get_parent() == parent


def test_a_direct_admin_still_moves_a_subpage(alice, bob):
    parent = factories.DocumentFactory(
        title="P", users=[(alice, "owner"), (bob, "administrator")]
    )
    child = factories.DocumentFactory(parent=parent, title="C")
    mine = factories.DocumentFactory(title="Mine", users=[(bob, "owner")])

    response = move(bob, child, mine)

    assert response.status_code == 200, response.content


def drive_on(document, user, role, source):
    grant = Grant.objects.create(
        document=document,
        source_kind="shared_drive",
        source_id=source,
        owner_instance="acme.example.net",
        role=role,
    )
    GrantMember.objects.create(grant=grant, email=user.email.lower(), at=timezone.now())
    views.recompute_accesses(document, notify=False)
    return grant


def test_a_reader_grant_higher_up_does_not_widen_the_tree(alice, bob):
    """R gives bob reader through a group, P under R administrator through the
    drive A, X under R is his by hand: moving C out of P to X takes it out of
    the drive that makes him administrator (review v12, C1)."""
    r = factories.DocumentFactory(title="R", users=[(alice, "owner")])
    p = factories.DocumentFactory(parent=r, title="P")
    c = factories.DocumentFactory(parent=p, title="C")
    x = factories.DocumentFactory(parent=r, title="X")
    models.DocumentAccess.objects.create(document=x, user=bob, role="administrator")
    drive_on(r, bob, "reader", "group-r")
    drive_a = drive_on(p, bob, "administrator", "drive-a")

    response = move(bob, c, x)

    assert (response.status_code, response.json()["code"]) == (
        403,
        "own_role_from_grant",
    )
    drive_a.members.update(removed=True)
    views.recompute_accesses(p, notify=False)
    c.refresh_from_db()
    assert c.get_parent() == p


def test_under_a_reader_grant_the_tree_of_the_admin_grant_is_still_tidied(
    alice, bob
):
    r = factories.DocumentFactory(title="R", users=[(alice, "owner")])
    p = factories.DocumentFactory(parent=r, title="P")
    c = factories.DocumentFactory(parent=p, title="C")
    d = factories.DocumentFactory(parent=p, title="D")
    drive_on(r, bob, "reader", "group-r")
    drive_on(p, bob, "administrator", "drive-a")

    response = move(bob, c, d)

    assert response.status_code == 200, response.content
