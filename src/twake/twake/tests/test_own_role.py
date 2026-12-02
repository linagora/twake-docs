"""No own direct role from a grant, on the document or one of its subpages
(Crash--, 01/12); the others are still managed. From the probes of the review
of 0e634097 (v10)."""

import json

from django.test import Client
from django.utils import timezone

import pytest
from rest_framework import exceptions
from rest_framework.test import APIClient

from core import factories, models

from twake import events, rules, views
from twake.models import Grant, GrantMember, ManagedAccess

from .conftest import outbox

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


@pytest.mark.parametrize(
    "form",
    [
        lambda pk: str(pk).upper(),
        lambda pk: pk.hex,
        lambda pk: f"{{{pk}}}",
        lambda pk: f"urn:uuid:{pk}",
        lambda pk: pk.int,
    ],
)
def test_every_form_of_her_id_is_her_own(tree, bob, form):
    _, child, _ = tree

    response = client_of(bob).post(
        f"{API}documents/{child.pk}/accesses/",
        {"user_id": form(bob.pk), "role": "administrator"},
        format="json",
    )

    assert response.status_code == 403, response.content
    assert response.json()["code"] == "own_role_from_grant"


@pytest.mark.parametrize(
    "content_type", ["application/json", "application/*", "*/*", "*/json", "multipart/*; boundary=B"]
)
def test_her_own_access_is_refused_whatever_the_parser(tree, bob, content_type):
    parent, child, grant = tree
    body = json.dumps({"user_id": str(bob.pk), "role": "administrator"})
    if content_type.startswith("multipart"):
        body = "".join(
            f'--B\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            for name, value in json.loads(body).items()
        ) + "--B--\r\n"

    response = client_of(bob).generic(
        "POST", f"{API}documents/{child.pk}/accesses/", body, content_type=content_type
    )

    assert (response.status_code, response.json()) == (403, {"code": "own_role_from_grant"})
    grant.members.update(removed=True)
    views.recompute_accesses(parent, notify=False)
    assert child.get_role(bob) is None


@pytest.mark.parametrize("method", ["put", "patch"])
def test_her_own_line_is_refused_by_every_method(tree, bob, method):
    parent, _, _ = tree
    access = models.DocumentAccess.objects.get(document=parent, user=bob)

    response = getattr(client_of(bob), method)(
        f"{API}documents/{parent.pk}/accesses/{access.pk}/", {"role": "editor"}, format="json"
    )

    assert (response.status_code, response.json()) == (403, {"code": "own_role_from_grant"})


@pytest.mark.parametrize("content_type", ["application/json", "*/*"])
@pytest.mark.parametrize("method", ["PUT", "PATCH"])
def test_the_role_given_to_another_is_kept_by_every_method(tree, alice, bob, method, content_type):
    parent, _, _ = tree
    access = models.DocumentAccess.objects.get(document=parent, user=bob)

    response = client_of(alice).generic(
        method,
        f"{API}documents/{parent.pk}/accesses/{access.pk}/",
        json.dumps({"role": "owner"}),
        content_type=content_type,
    )

    assert response.status_code == 200, response.content
    views.recompute_accesses(parent, notify=False)
    assert parent.get_role(bob) == "owner"


def test_a_request_without_a_role_keeps_the_access_of_the_grant(tree, alice, bob):
    parent, _, _ = tree
    access = models.DocumentAccess.objects.get(document=parent, user=bob)

    client_of(alice).patch(f"{API}documents/{parent.pk}/accesses/{access.pk}/", {}, format="json")

    assert ManagedAccess.objects.get(access=access).previous_role == ""


def test_she_does_not_accept_her_own_request(alice, bob):
    document = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    ask = models.DocumentAskForAccess.objects.create(document=document, user=bob, role="administrator")
    grant = Grant.objects.create(
        document=document, source_kind="shared_drive", source_id="team", role="administrator"
    )
    GrantMember.objects.create(grant=grant, email=bob.email.lower(), at=timezone.now())
    views.recompute_accesses(document, notify=False)

    response = client_of(bob).post(
        f"{API}documents/{document.pk}/ask-for-access/{ask.pk}/accept/", {"role": "administrator"}, format="json"
    )

    assert (response.status_code, response.json()) == (403, {"code": "own_role_from_grant"})


@pytest.mark.parametrize("role", ["owner", "administrator", "editor", "reader"])
def test_the_role_of_an_accepted_request_is_held(alice, bob, role):
    document = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    grant = drive_on(document, bob, "editor", "team")
    ask = models.DocumentAskForAccess.objects.create(document=document, user=bob, role=role)

    response = client_of(alice).post(
        f"{API}documents/{document.pk}/ask-for-access/{ask.pk}/accept/", {"role": role}, format="json"
    )

    assert response.status_code == 204, response.content
    views.recompute_accesses(document, notify=False)
    # A role weaker than the grant's does not lower it
    assert document.get_role(bob) == ("editor" if role == "reader" else role)
    grant.members.update(removed=True)
    views.recompute_accesses(document, notify=False)
    assert document.get_role(bob) == role


def save_line_in_the_admin(staff, document, access, role):
    """The form of the document in the admin of Django, one line changed."""
    client = Client(raise_request_exception=False)
    client.force_login(staff)
    url = f"/admin/core/document/{document.pk}/change/"
    page = client.get(url)
    form = page.context["adminform"].form
    data = {}
    for name in form.fields:
        value = form[name].value()
        if value not in (None, False):
            data[form.add_prefix(name)] = json.dumps(value) if isinstance(value, (list, dict)) else value
    for inline in page.context["inline_admin_formsets"]:
        management = inline.formset.management_form
        for name in management.fields:
            data[management.add_prefix(name)] = management[name].value() or 0
        for line in inline.formset.initial_forms + inline.formset.extra_forms:
            for name in line.fields:
                value = role if line.instance.pk == access.pk and name == "role" else line[name].value()
                if value not in (None, False):
                    data[line.add_prefix(name)] = value
    return client.post(url, data)


def test_her_own_line_is_refused_in_the_admin(alice, bob):
    document = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    bob.is_staff = bob.is_superuser = True
    bob.save()
    drive_on(document, bob, "administrator", "team")
    access = models.DocumentAccess.objects.get(document=document, user=bob)

    response = save_line_in_the_admin(bob, document, access, "reader")

    assert (response.status_code, response.json()) == (403, {"code": "own_role_from_grant"})
    assert document.get_role(bob) == "administrator"


def test_the_role_staff_gives_to_another_in_the_admin_is_held(alice, bob):
    document = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    drive_on(document, bob, "editor", "team")
    access = models.DocumentAccess.objects.get(document=document, user=bob)
    staff = factories.UserFactory(is_staff=True, is_superuser=True)

    assert save_line_in_the_admin(staff, document, access, "owner").status_code == 302

    views.recompute_accesses(document, notify=False)
    assert document.get_role(bob) == "owner"


def test_a_line_given_to_another_person_with_a_role_is_hers(alice, bob):
    document = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    drive_on(document, bob, "editor", "team")
    access = models.DocumentAccess.objects.get(document=document, user=bob)
    carol = factories.UserFactory(email="carol@example.com")

    access.user, access.role = carol, "administrator"
    access.save()

    views.recompute_accesses(document, notify=False)
    assert (document.get_role(carol), document.get_role(bob)) == ("administrator", "editor")


def test_an_account_with_an_access_is_deleted(alice, bob):
    document = factories.DocumentFactory(users=[(alice, "owner"), (bob, "reader")])
    sub, email = bob.sub, bob.email

    bob.delete()

    data = outbox(events.ACCESS_DELETED)[-1].data
    assert (data["document_id"], data["sub"], data["email"]) == (str(document.pk), sub, email)


def test_a_line_given_to_another_person_is_still_the_grants(alice, bob):
    """The transfer of the documents of an account in the admin of Docs."""
    document = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    drive_on(document, bob, "editor", "team")
    access = models.DocumentAccess.objects.get(document=document, user=bob)
    carol = factories.UserFactory(email="carol@example.com")

    access.user = carol
    access.save()

    views.recompute_accesses(document, notify=False)
    assert document.get_role(carol) is None


def test_she_changes_the_grant_that_gives_her_rights(alice, bob):
    """The recompute of the grant is the write of the app, not hers."""
    document = factories.DocumentFactory(link_reach="restricted", users=[(alice, "owner")])
    grant = Grant.objects.create(
        document=document,
        source_kind="group",
        source_id="b2b",
        role="administrator",
        organization_id="org",
        external_id="hr",
    )
    GrantMember.objects.create(grant=grant, email=bob.email.lower(), at=timezone.now())
    views.recompute_accesses(document, notify=False)

    response = client_of(bob).patch(
        f"{API}twake/documents/{document.pk}/grants/{grant.pk}/", {"role": "editor"}, format="json"
    )

    assert response.status_code == 200, response.content
    assert document.get_role(bob) == "editor"


def test_a_write_of_docs_without_a_view_is_refused_too(tree, bob, rf):
    """Fail closed: only the app says that a write is its own."""
    parent, _, _ = tree
    request = rf.get("/")
    request.user = bob
    access = models.DocumentAccess.objects.get(document=parent, user=bob)
    events.set_request(request)
    try:
        with pytest.raises(exceptions.PermissionDenied):
            access.save()
        with rules.by_the_app():
            access.save()
        with pytest.raises(exceptions.PermissionDenied):
            access.save()
    finally:
        events.set_request(None)


@pytest.mark.parametrize("content_type", ["application/json", "application/*", "*/*"])
def test_the_move_is_read_as_docs_reads_it(tree, alice, bob, content_type):
    parent, child, _ = tree
    other = factories.DocumentFactory(parent=parent, title="D")
    mine = factories.DocumentFactory(users=[(bob, "owner")])

    def move(target):
        return client_of(bob).generic(
            "POST",
            f"{API}documents/{child.pk}/move/",
            json.dumps({"target_document_id": str(target.pk), "position": "last-child"}),
            content_type=content_type,
        )

    assert move(mine).status_code == 403
    assert move(other).status_code == 200


@pytest.mark.parametrize("bad", ["not-an-id", "0" * 33, "a_b"])
def test_an_id_that_is_none_is_no_server_error(tree, bob, bad):
    parent, child, _ = tree
    client = client_of(bob)
    body = {"target_document_id": bad, "position": "last-child"}
    assert client.post(f"{API}documents/{child.pk}/move/", body, format="json").status_code == 403
    for method, path in (
        ("post", f"documents/{bad}/move/"),
        ("post", f"documents/{bad}/leave/"),
        ("patch", f"documents/{parent.pk}/accesses/{bad}/"),
        ("delete", f"documents/{parent.pk}/accesses/{bad}/"),
    ):
        response = getattr(client, method)(f"{API}{path}", body, format="json")
        assert response.status_code in (400, 403, 404), (path, response.content)


@pytest.mark.parametrize("charset", ["hex", "rot13", "no-such-charset"])
def test_a_charset_that_is_no_text_gives_nothing(tree, bob, charset):
    _, child, _ = tree
    body = json.dumps({"user_id": str(bob.pk), "role": "administrator"}).encode()

    client = client_of(bob)
    client.raise_request_exception = False
    client.generic(
        "POST",
        f"{API}documents/{child.pk}/accesses/",
        body.hex() if charset == "hex" else body,
        content_type=f"application/json; charset={charset}",
    )

    assert not models.DocumentAccess.objects.filter(document=child, user=bob).exists()


@pytest.mark.parametrize("charset", ["utf-7", "utf-16", "utf-32"])
def test_the_body_is_read_in_its_charset(tree, bob, charset):
    _, child, _ = tree
    body = json.dumps({"user_id": str(bob.pk), "role": "administrator"})
    # UTF-7 may write any character in base64, the braces of JSON too
    raw = body.replace("{", "+AHs-").encode() if charset == "utf-7" else body.encode(charset)

    response = client_of(bob).generic(
        "POST",
        f"{API}documents/{child.pk}/accesses/",
        raw,
        content_type=f"application/json; charset={charset}",
    )

    assert response.status_code == 403, response.content
    assert not models.DocumentAccess.objects.filter(document=child, user=bob).exists()


def test_an_email_the_database_takes_for_hers_is_hers(tree, bob):
    """U+017F is upper cased to S by the database, and is no lower case s."""
    parent, child, _ = tree
    models.User.objects.filter(pk=bob.pk).update(email="bos@example.com")
    parent.twake_grants.get().members.update(email="bos@example.com")

    response = client_of(models.User.objects.get(pk=bob.pk)).post(
        f"{API}twake/documents/{child.pk}/accesses/",
        {"email": "boſ@example.com", "role": "administrator"},
        format="json",
    )

    assert response.status_code in (400, 403), response.content
    assert not models.DocumentAccess.objects.filter(document=child, user=bob).exists()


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
