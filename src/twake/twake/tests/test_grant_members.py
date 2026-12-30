"""The members of the grants, and the accesses Docs derives from them."""

import datetime

from django.core import mail

import pytest

from core import factories, models

from twake import events
from twake.models import (
    Grant,
    GrantMember,
    ManagedAccess,
    ManagedInvitation,
    WorkplaceUser,
)

from .conftest import outbox

pytestmark = pytest.mark.django_db

T0 = "2026-11-27T10:00:00.000Z"
T1 = "2026-11-27T10:00:01.000Z"
T2 = "2026-11-27T10:00:02.000Z"
T3 = "2026-11-27T10:00:03.000Z"
T4 = "2026-11-27T10:00:04.000Z"
PLAN = "0b85f827-af0f-4696-991d-45566e4cedba"
GROUP = "b2b-group-7fa0a3f55d63964b97c1d79556dcfcb9"
DRIVE = "b6108553462e0839383f0ee5400371e0"

BOB = {
    "email": "bob@docs-drive.test",
    "sub": "bob",
    "workplace_fqdn": "bob.example.net",
    "read_only": False,
}
ERIN = {
    "email": "erin@docs-drive.test",
    "sub": "erin",
    "workplace_fqdn": "erin.example.net",
    "read_only": False,
}


@pytest.fixture(autouse=True)
def locmem_mail(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


@pytest.fixture
def bob_user():
    return factories.UserFactory(sub="bob", email=BOB["email"], language="en-us")


@pytest.fixture
def erin_user():
    return factories.UserFactory(sub="erin", email=ERIN["email"], language="en-us")


@pytest.fixture
def plan(alice):
    return factories.DocumentFactory(
        id=PLAN, title="Plan", link_reach="restricted", users=[(alice, "owner")]
    )


@pytest.fixture
def group(plan):
    return Grant.objects.create(
        document=plan,
        source_kind="group",
        source_id=GROUP,
        organization_id="acme",
        external_id="rh",
        role="reader",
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


def put(client, grant, as_of, members):
    return client.put(
        f"/twake/grants/{grant.pk}/members/",
        {"as_of": as_of, "members": members},
        format="json",
    )


def post(client, at, add=(), remove=(), source=GROUP):
    return client.post(
        "/twake/grants/members/",
        {
            "source_kind": "group",
            "source_id": source,
            "at": at,
            "add": list(add),
            "remove": list(remove),
        },
        format="json",
    )


def post_drive(client, at, add=(), remove=()):
    return client.post(
        "/twake/grants/members/",
        {
            "source_kind": "shared_drive",
            "source_id": DRIVE,
            "at": at,
            "add": list(add),
            "remove": list(remove),
        },
        format="json",
    )


def put_source(client, as_of, members, source=DRIVE):
    return client.put(
        "/twake/grants/members/",
        {
            "source_kind": "shared_drive",
            "source_id": source,
            "as_of": as_of,
            "members": members,
        },
        format="json",
    )


def role_of(user, document):
    access = models.DocumentAccess.objects.filter(document=document, user=user).first()
    return access.role if access else None


def test_put_members_poses_the_accesses_of_the_contract(
    admin_client, plan, group, bob_user
):
    """The example of the contract, section 6.4."""
    response = put(admin_client, group, T0, [BOB])

    assert response.status_code == 200
    assert response.json() == {
        "document_id": PLAN,
        "member_count": 1,
        "changed": [
            {
                "sub": "bob",
                "email": "bob@docs-drive.test",
                "workplace_fqdn": "bob.example.net",
                "role": "reader",
            }
        ],
        "removed": [],
        "unknown": [],
    }
    assert role_of(bob_user, plan) == "reader"
    assert ManagedAccess.objects.get(access__user=bob_user).previous_role == ""
    group.refresh_from_db()
    assert group.members_as_of.isoformat().startswith("2026-11-27T10:00:00")
    # The sharing email of Docs, as when a person is shared by hand
    assert [m.to for m in mail.outbox] == [[BOB["email"]]]


def test_put_members_is_idempotent(admin_client, group, bob_user):
    put(admin_client, group, T0, [BOB])
    response = put(admin_client, group, T0, [BOB])
    assert response.status_code == 200
    assert response.json()["changed"] == []
    assert len(mail.outbox) == 1


def test_a_list_older_than_the_last_one_is_refused(admin_client, group, bob_user):
    put(admin_client, group, T1, [BOB])
    response = put(admin_client, group, T0, [])
    assert response.status_code == 409
    assert GrantMember.objects.filter(grant=group, removed=False).count() == 1


def test_a_member_left_out_of_the_list_loses_the_access(
    admin_client, plan, group, bob_user, erin_user
):
    put(admin_client, group, T0, [BOB, ERIN])
    response = put(admin_client, group, T1, [ERIN])

    body = response.json()
    assert body["member_count"] == 1
    assert body["removed"] == [
        {
            "sub": "bob",
            "email": "bob@docs-drive.test",
            "workplace_fqdn": "bob.example.net",
        }
    ]
    assert role_of(bob_user, plan) is None
    assert role_of(erin_user, plan) == "reader"
    # The mark stays, a late addition cannot bring bob back
    assert GrantMember.objects.get(grant=group, email=BOB["email"]).removed


def test_a_member_added_while_the_full_list_was_read_stays(
    admin_client, plan, group, bob_user, erin_user
):
    """B5: erin joined at T1, the list was read at T0 without her."""
    post(admin_client, T1, add=[ERIN])
    response = put(admin_client, group, T0, [BOB])

    assert response.status_code == 200
    assert role_of(erin_user, plan) == "reader"
    assert role_of(bob_user, plan) == "reader"
    assert GrantMember.objects.filter(grant=group, removed=False).count() == 2


def test_post_members_matches_the_contract_on_every_grant_of_the_source(
    admin_client, alice, group, erin_user
):
    """The example of the contract, section 6.4, on two documents."""
    other = factories.DocumentFactory(
        title="Other", link_reach="restricted", users=[(alice, "owner")]
    )
    Grant.objects.create(
        document=other, source_kind="group", source_id=GROUP, role="editor"
    )

    response = post(admin_client, T1, add=[ERIN])

    assert response.status_code == 200
    documents = {d["document_id"]: d for d in response.json()["documents"]}
    assert set(documents) == {PLAN, str(other.pk)}
    assert documents[PLAN] == {
        "document_id": PLAN,
        "member_count": 1,
        "changed": [
            {
                "sub": "erin",
                "email": "erin@docs-drive.test",
                "workplace_fqdn": "erin.example.net",
                "role": "reader",
            }
        ],
        "removed": [],
    }
    assert role_of(erin_user, other) == "editor"


def drive_on(alice, title):
    document = factories.DocumentFactory(
        title=title, link_reach="restricted", users=[(alice, "owner")]
    )
    return Grant.objects.create(
        document=document,
        source_kind="shared_drive",
        source_id=DRIVE,
        owner_instance="acme.example.net",
        role="editor",
    )


def test_put_source_members_gives_the_list_to_every_grant_of_the_drive(
    admin_client, alice, drive, bob_user
):
    other = drive_on(alice, "Other")

    response = put_source(admin_client, T0, [BOB])

    assert response.status_code == 200
    documents = {d["document_id"]: d for d in response.json()["documents"]}
    assert set(documents) == {PLAN, str(other.document_id)}
    assert [p["sub"] for p in documents[PLAN]["changed"]] == ["bob"]
    assert documents[PLAN]["unknown"] == []
    assert role_of(bob_user, other.document) == "editor"


def test_the_same_list_again_only_moves_the_date_of_the_grants(
    admin_client, alice, drive, bob_user
):
    """A drive of many documents: a state that changes nothing writes no member,
    recomputes no access and reports no document."""
    drive_on(alice, "Other")
    put_source(admin_client, T0, [BOB])
    BOB_AS_THE_STACK_NAMES_HER = {**BOB, "workplace_fqdn": "Bob.Example.NET", "sub": ""}

    response = put_source(admin_client, T1, [BOB_AS_THE_STACK_NAMES_HER])

    assert response.json() == {"documents": []}
    for grant in Grant.objects.filter(source_id=DRIVE):
        assert grant.members_as_of.isoformat().startswith("2026-11-27T10:00:01")
    # The date moved: a list read between the two is stale
    put_source(admin_client, "2026-11-27T10:00:00.500Z", [])
    assert role_of(bob_user, drive.document) == "editor"


def test_a_list_that_changes_one_member_is_written(admin_client, drive, bob_user, erin_user):
    put_source(admin_client, T0, [BOB, ERIN])

    response = put_source(admin_client, T1, [{**BOB, "read_only": True}, ERIN])

    assert [p["role"] for p in response.json()["documents"][0]["changed"]] == ["reader"]
    assert role_of(bob_user, drive.document) == "reader"
    response = put_source(admin_client, T2, [ERIN])
    assert [p["sub"] for p in response.json()["documents"][0]["removed"]] == ["bob"]


def test_a_member_whose_instance_changed_is_written(admin_client, drive, bob_user):
    """The instance names the account (astra 6.2, B1): a new one under the same
    e-mail is no unchanged list."""
    put_source(admin_client, T0, [BOB])

    put_source(admin_client, T1, [{**BOB, "workplace_fqdn": "bob2.example.net"}])

    # The row of the former instance no longer gives access
    live = drive.members.filter(removed=False)
    assert list(live.values_list("email", "workplace_fqdn")) == [
        (BOB["email"], "bob2.example.net")
    ]


def test_an_email_never_gives_the_drive_to_the_account_of_another_instance(
    admin_client, plan, drive, bob_user
):
    """A member of a drive is followed by their instance, then by their e-mail,
    which never joins two instances (cozy-stack #5754): Bob's e-mail now names a
    member of another instance, where no account is."""
    WorkplaceUser.objects.create(user=bob_user, workplace_fqdn=BOB["workplace_fqdn"])
    put_source(admin_client, T0, [BOB])
    assert role_of(bob_user, plan) == "editor"
    moved = {**BOB, "workplace_fqdn": "bob2.example.net"}

    # The list, then the same one again, as after a batch that failed
    for response in [put_source(admin_client, T1, [moved]) for _ in range(2)]:
        document = response.json()["documents"][0]
        assert document["changed"] == []
        assert [p["sub"] for p in document["removed"]] == ["bob"]
    assert role_of(bob_user, plan) is None
    assert not models.Invitation.objects.filter(document=plan).exists()


def test_a_member_removed_then_listed_again_is_written(admin_client, drive, bob_user):
    put_source(admin_client, T0, [BOB])
    put_source(admin_client, T1, [])

    response = put_source(admin_client, T2, [BOB])

    assert [p["sub"] for p in response.json()["documents"][0]["changed"]] == ["bob"]
    assert role_of(bob_user, drive.document) == "editor"


def test_a_list_older_than_a_grant_leaves_that_grant_only(
    admin_client, alice, drive, bob_user
):
    later = drive_on(alice, "Later")
    put(admin_client, later, T2, [])

    response = put_source(admin_client, T1, [BOB])

    assert [d["document_id"] for d in response.json()["documents"]] == [PLAN]
    assert role_of(bob_user, drive.document) == "editor"
    assert role_of(bob_user, later.document) is None


def test_the_grants_of_a_large_drive_are_written_by_batches(
    admin_client, alice, drive, bob_user, monkeypatch
):
    """A changed list recomputes every document: 146 documents held 3 s on
    docs-drive, a transaction per batch keeps a gesture from waiting on all."""
    from twake import views

    others = [drive_on(alice, f"Other {n}") for n in range(2)]
    monkeypatch.setattr(views, "SOURCE_BATCH", 2)
    batches = []
    write_batch = views.write_source_batch

    def recording(grant_ids, *args):
        batches.append(len(grant_ids))
        return write_batch(grant_ids, *args)

    monkeypatch.setattr(views, "write_source_batch", recording)

    response = put_source(admin_client, T0, [BOB])

    assert batches == [2, 1]
    assert len(response.json()["documents"]) == 3
    assert all(role_of(bob_user, g.document) == "editor" for g in [drive, *others])


def test_a_list_given_again_after_a_failed_batch_reports_every_document(
    admin_client, alice, drive, bob_user, monkeypatch
):
    """Review v18, E1: the first batch was written, the second failed. The list
    given again still reports the documents of the first batch, so that the
    pointers of the people they lost follow."""
    from twake import views

    other = drive_on(alice, "Other")
    put_source(admin_client, T0, [BOB])
    monkeypatch.setattr(views, "SOURCE_BATCH", 1)
    write_batch = views.write_source_batch
    calls = []

    def failing_second(*args):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("database gone")
        return write_batch(*args)

    monkeypatch.setattr(views, "write_source_batch", failing_second)
    with pytest.raises(RuntimeError):
        put_source(admin_client, T1, [])
    monkeypatch.setattr(views, "write_source_batch", write_batch)

    response = put_source(admin_client, T1, [])

    documents = {d["document_id"]: d for d in response.json()["documents"]}
    assert set(documents) == {PLAN, str(other.document_id)}
    assert all([p["sub"] for p in d["removed"]] == ["bob"] for d in documents.values())
    assert role_of(bob_user, drive.document) is None


def test_a_list_given_again_reports_a_member_named_by_her_instance(
    admin_client, alice, drive, bob_user, monkeypatch
):
    """Review v19, F1: the drive names bob by the e-mail of his instance."""
    from twake import views

    WorkplaceUser.objects.create(user=bob_user, workplace_fqdn=BOB["workplace_fqdn"])
    by_instance = {**BOB, "email": "bob.martin@instance-mail.test", "sub": ""}
    other = drive_on(alice, "Other")
    put_source(admin_client, T0, [by_instance])
    assert role_of(bob_user, other.document) == "editor"
    monkeypatch.setattr(views, "SOURCE_BATCH", 1)
    write_batch = views.write_source_batch
    calls = []

    def failing_second(*args):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("database gone")
        return write_batch(*args)

    monkeypatch.setattr(views, "write_source_batch", failing_second)
    with pytest.raises(RuntimeError):
        put_source(admin_client, T1, [])
    monkeypatch.setattr(views, "write_source_batch", write_batch)

    response = put_source(admin_client, T1, [])

    assert all(
        [p["sub"] for p in d["removed"]] == ["bob"] for d in response.json()["documents"]
    )
    assert len(response.json()["documents"]) == 2


def test_a_new_grant_takes_the_list_even_with_no_member(admin_client, drive):
    response = put_source(admin_client, T0, [])

    assert response.json()["documents"][0]["document_id"] == PLAN
    drive.refresh_from_db()
    assert drive.members_as_of is not None


def recompute(client, after=None, limit=200):
    return client.post(
        "/twake/grants/recompute/",
        {"after": after, "limit": limit},
        format="json",
    )


def test_the_night_gives_back_an_access_removed_outside_the_grants(
    admin_client, drive, bob_user
):
    """An unchanged list no longer recomputes: the night does, without an e-mail."""
    put_source(admin_client, T0, [BOB])
    models.DocumentAccess.objects.filter(user=bob_user).delete()
    put_source(admin_client, T1, [BOB])
    assert role_of(bob_user, drive.document) is None
    sent = len(mail.outbox)

    response = recompute(admin_client)

    assert response.status_code == 200
    assert response.json() == {"documents": 1, "restored": 1, "removed": 0, "next": None}
    assert role_of(bob_user, drive.document) == "editor"
    assert len(mail.outbox) == sent


def test_the_night_goes_through_the_documents_with_grants_by_batches(
    admin_client, alice, drive
):
    other = drive_on(alice, "Other")
    factories.DocumentFactory(title="No grant", users=[(alice, "owner")])
    first, second = sorted([str(drive.document_id), str(other.document_id)])

    page = recompute(admin_client, limit=1).json()
    assert (page["documents"], page["next"]) == (1, first)
    page = recompute(admin_client, after=first, limit=1).json()
    assert (page["documents"], page["next"]) == (1, second)
    page = recompute(admin_client, after=second, limit=1).json()
    assert (page["documents"], page["next"]) == (0, None)


def test_a_batch_of_the_night_is_bounded(admin_client):
    assert recompute(admin_client, limit=201).status_code == 400


def test_the_night_route_needs_the_service_token(session_client):
    assert recompute(session_client).status_code in (401, 403)


def test_the_member_count_of_the_grant_follows_the_members(
    admin_client, group, bob_user, erin_user
):
    """Story G1: the modal shows « n members » and nobody patches the grant."""
    put(admin_client, group, T0, [BOB, ERIN])
    group.refresh_from_db()
    assert group.member_count == 2

    post(admin_client, T1, remove=[ERIN])
    group.refresh_from_db()
    assert group.member_count == 1

    post(admin_client, T2, add=[ERIN])
    group.refresh_from_db()
    assert group.member_count == 2
    # No `grant.updated` for the side service to answer
    assert not outbox(events.GRANT_UPDATED)


def test_post_members_removes_and_unknown_source_does_nothing(
    admin_client, plan, group, erin_user
):
    post(admin_client, T0, add=[ERIN])
    response = post(admin_client, T1, remove=[ERIN])
    assert response.json()["documents"][0]["removed"][0]["sub"] == "erin"
    assert role_of(erin_user, plan) is None
    assert post(admin_client, T1, add=[ERIN], source="nothing").json() == {
        "documents": []
    }


def test_a_removal_arriving_before_an_older_addition_wins(
    admin_client, plan, group, erin_user
):
    """B4: `member.removed` (T2) delivered before `member.added` (T1)."""
    post(admin_client, T2, remove=[ERIN])
    post(admin_client, T1, add=[ERIN])
    assert role_of(erin_user, plan) is None
    assert GrantMember.objects.get(grant=group).removed


def test_an_addition_arriving_before_an_older_removal_wins(
    admin_client, plan, group, erin_user
):
    post(admin_client, T2, add=[ERIN])
    post(admin_client, T1, remove=[ERIN])
    assert role_of(erin_user, plan) == "reader"


def test_a_change_older_than_the_full_list_is_ignored(
    admin_client, plan, group, erin_user
):
    """The list read at T1 does not have erin: an addition of T0 is stale."""
    put(admin_client, group, T1, [])
    post(admin_client, T0, add=[ERIN])
    assert role_of(erin_user, plan) is None
    assert not GrantMember.objects.filter(grant=group).exists()


def test_a_change_older_than_the_full_list_is_ignored_for_a_removed_row(
    admin_client, plan, group, erin_user
):
    """Erin's row was removed at T0; the list of T2 does not have erin: an
    addition of T1 is stale (fuzz of 30/11, input d0d83135d6d6d6d6726561645f6f6e6c7930)."""
    post(admin_client, T0, remove=[ERIN])
    put(admin_client, group, T2, [])
    post(admin_client, T1, add=[ERIN])
    assert role_of(erin_user, plan) is None
    assert GrantMember.objects.get(grant=group).removed


def test_a_direct_access_wins_over_the_grants(admin_client, plan, group, bob_user):
    """The strongest role stays, and the direct role comes back with the grant."""
    models.DocumentAccess.objects.create(document=plan, user=bob_user, role="editor")

    put(admin_client, group, T0, [BOB])
    assert role_of(bob_user, plan) == "editor"
    assert ManagedAccess.objects.get(access__user=bob_user).previous_role == "editor"

    put(admin_client, group, T1, [])
    assert role_of(bob_user, plan) == "editor"
    assert not ManagedAccess.objects.exists()


def test_a_grant_stronger_than_the_direct_access_raises_it_and_gives_it_back(
    admin_client, plan, drive, bob_user
):
    """Bob reads by hand and the drive makes him editor: the strongest role
    applies while he is a member, his own role comes back after."""
    models.DocumentAccess.objects.create(document=plan, user=bob_user, role="reader")

    put(admin_client, drive, T0, [BOB])
    assert role_of(bob_user, plan) == "editor"

    put(admin_client, drive, T1, [])
    assert role_of(bob_user, plan) == "reader"
    assert not ManagedAccess.objects.exists()


def test_the_strongest_role_of_two_grants_wins(
    admin_client, plan, group, drive, bob_user
):
    put(admin_client, group, T0, [BOB])
    response = put(admin_client, drive, T0, [BOB])

    # Only the role changed: bob is still reported
    assert [(p["sub"], p["role"]) for p in response.json()["changed"]] == [
        ("bob", "editor")
    ]
    assert role_of(bob_user, plan) == "editor"

    put(admin_client, drive, T1, [])
    assert role_of(bob_user, plan) == "reader"


def test_a_read_only_member_of_a_drive_is_a_reader(
    admin_client, plan, drive, bob_user, erin_user
):
    response = put(admin_client, drive, T0, [{**BOB, "read_only": True}, ERIN])
    assert {p["sub"]: p["role"] for p in response.json()["changed"]} == {
        "bob": "reader",
        "erin": "editor",
    }
    assert role_of(bob_user, plan) == "reader"


def test_the_owner_is_left_out(admin_client, plan, group, alice):
    alice_member = {"email": alice.email, "sub": "alice", "read_only": False}
    response = put(admin_client, group, T0, [alice_member])
    assert response.json()["changed"] == []
    assert not ManagedAccess.objects.exists()
    assert role_of(alice, plan) == "owner"


def test_a_person_unknown_to_docs_is_invited(admin_client, plan, group):
    response = put(admin_client, group, T0, [BOB])
    assert response.json()["unknown"] == [BOB["email"]]
    assert models.Invitation.objects.get().email == BOB["email"]
    assert [m.to for m in mail.outbox] == [[BOB["email"]]]


def test_changing_the_role_of_a_grant_changes_the_accesses(
    session_client, admin_client, plan, group, bob_user
):
    put(admin_client, group, T0, [BOB])
    response = session_client.patch(
        f"/api/v1.0/twake/documents/{PLAN}/grants/{group.pk}/",
        {"role": "editor"},
        format="json",
    )
    assert response.status_code == 200
    assert role_of(bob_user, plan) == "editor"


def test_removing_a_grant_removes_its_members_and_takes_back_the_accesses(
    admin_client, group, drive, bob_user, erin_user
):
    plan = group.document
    put(admin_client, group, T0, [BOB, ERIN])
    put(admin_client, drive, T0, [BOB])

    response = admin_client.delete(f"/twake/documents/{PLAN}/grants/{drive.pk}/")
    assert response.status_code == 204
    assert role_of(bob_user, plan) == "reader"

    response = admin_client.delete(f"/twake/documents/{PLAN}/grants/{group.pk}/")
    assert response.status_code == 204
    assert role_of(bob_user, plan) is None
    assert role_of(erin_user, plan) is None
    assert not GrantMember.objects.exists()


def test_grant_deleted_carries_the_members_read_before_the_deletion(
    admin_client, plan, group, bob_user, erin_user
):
    put(admin_client, group, T0, [BOB, ERIN])
    put(admin_client, group, T1, [ERIN])
    admin_client.delete(f"/twake/documents/{PLAN}/grants/{group.pk}/")

    data = outbox(events.GRANT_DELETED)[-1].data
    assert data["members"] == [
        {
            "sub": "erin",
            "email": "erin@docs-drive.test",
            "workplace_fqdn": "erin.example.net",
        }
    ]


def test_moving_a_document_gives_back_the_accesses_of_its_grants(
    session_client, admin_client, alice, group, bob_user
):
    """M4: Docs wipes the direct accesses of a document that moves."""
    plan = group.document
    put(admin_client, group, T0, [BOB])
    target = factories.DocumentFactory(
        title="Target", link_reach="restricted", users=[(alice, "owner")]
    )

    response = session_client.post(
        f"/api/v1.0/documents/{PLAN}/move/",
        {"target_document_id": str(target.pk), "position": "last-child"},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert role_of(bob_user, plan) == "reader"
    assert ManagedAccess.objects.filter(access__user=bob_user).exists()
    # No second sharing email: only the one of the first list
    assert len(mail.outbox) == 1


def test_an_access_a_grant_takes_back_says_so(admin_client, plan, drive, bob_user):
    """The grant brings its people in step in one batch: the access.deleted of
    each person it took back is marked, so that the side service skips it
    (review of the second QA lot, MBR-11)."""
    put(admin_client, drive, T0, [BOB])
    put(admin_client, drive, T1, [])
    deleted = outbox(events.ACCESS_DELETED)
    assert [row.data["by_grant"] for row in deleted] == [True]


def test_an_access_removed_by_hand_is_not_marked(admin_client, plan, bob_user):
    access = models.DocumentAccess.objects.create(document=plan, user=bob_user, role="reader")
    access.delete()
    assert [row.data["by_grant"] for row in outbox(events.ACCESS_DELETED)] == [False]


def test_a_weaker_role_given_by_hand_keeps_the_role_of_the_drive(
    admin_client, session_client, plan, drive, bob_user
):
    """Editor through the drive, then shared « Lecteur » by hand: the strongest
    of the two stays, and the hand-given role comes back when the drive goes
    (SHR-03)."""
    put(admin_client, drive, T0, [BOB])
    assert role_of(bob_user, plan) == "editor"

    response = session_client.post(
        f"/api/v1.0/twake/documents/{PLAN}/accesses/",
        {"email": BOB["email"], "role": "reader"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["role"] == "editor"
    assert role_of(bob_user, plan) == "editor"

    put(admin_client, drive, T1, [])
    assert role_of(bob_user, plan) == "reader"


@pytest.mark.parametrize("by", ["share", "patch"])
def test_the_role_of_the_grant_given_by_hand_is_said_direct(
    admin_client, session_client, plan, drive, bob_user, by
):
    """The role does not change: the last event of the access says that it no
    longer goes with the grant."""
    put(admin_client, drive, T0, [BOB])
    access = models.DocumentAccess.objects.get(document=plan, user=bob_user)

    if by == "share":
        response = session_client.post(
            f"/api/v1.0/twake/documents/{PLAN}/accesses/",
            {"email": BOB["email"], "role": "editor"},
            format="json",
        )
    else:
        response = session_client.patch(
            f"/api/v1.0/documents/{PLAN}/accesses/{access.pk}/",
            {"role": "editor"},
            format="json",
        )

    assert response.status_code == 200, response.content
    assert outbox(events.ACCESS_UPDATED)[-1].data["managed"] is False


# astra 6.2, B1: the e-mail of an instance may differ from the one of the
# account; the instance, or the sub, still names the person


def test_a_member_named_by_another_email_gets_the_access_of_her_instance(
    admin_client, plan, drive, bob_user
):
    WorkplaceUser.objects.create(user=bob_user, workplace_fqdn=BOB["workplace_fqdn"])
    other_email = {**BOB, "email": "bob.martin@instance-mail.test", "sub": ""}

    put(admin_client, drive, T0, [other_email])

    assert role_of(bob_user, plan) == "editor"
    assert not models.Invitation.objects.filter(document=plan).exists()
    # The next list, the same, keeps the access
    put(admin_client, drive, T1, [other_email])
    assert role_of(bob_user, plan) == "editor"


def test_a_member_named_by_another_email_gets_the_access_of_her_sub(
    admin_client, plan, group, bob_user
):
    WorkplaceUser.objects.create(user=bob_user, organization_id="acme")
    put(
        admin_client,
        group,
        T0,
        [{**BOB, "email": "bob.martin@instance-mail.test", "workplace_fqdn": ""}],
    )

    assert role_of(bob_user, plan) == "reader"
    assert not models.Invitation.objects.filter(document=plan).exists()


def test_an_instance_of_several_accounts_names_nobody(
    admin_client, plan, drive, bob_user
):
    other = factories.UserFactory(email="other@docs-drive.test")
    for user in (bob_user, other):
        WorkplaceUser.objects.create(user=user, workplace_fqdn=BOB["workplace_fqdn"])

    put(
        admin_client,
        drive,
        T0,
        [{**BOB, "email": "stranger@instance-mail.test", "sub": ""}],
    )

    assert role_of(bob_user, plan) is None
    assert role_of(other, plan) is None
    assert models.Invitation.objects.filter(
        document=plan, email="stranger@instance-mail.test"
    ).exists()


def test_an_account_created_after_the_list_gets_the_access_of_her_instance(
    admin_client, plan, drive
):
    """Invited by the e-mail of her instance, she arrives with the e-mail of the
    SSO: Docs does not convert that invitation, the grants give her the access."""
    put(admin_client, drive, T0, [{**BOB, "email": "bob.martin@instance-mail.test"}])
    assert models.Invitation.objects.filter(document=plan).exists()

    response = admin_client.post(
        "/twake/users/",
        {"sub": "bob", "email": BOB["email"], "workplace_fqdn": BOB["workplace_fqdn"]},
        format="json",
    )

    assert response.status_code == 201, response.content
    bob = models.User.objects.get(sub="bob")
    assert role_of(bob, plan) == "editor"
    assert not models.Invitation.objects.filter(document=plan).exists()


def test_a_group_member_is_never_the_account_of_another_organisation(
    admin_client, plan, group, bob_user
):
    """The sub of a group member is her LDAP uid: the same uid in another
    organisation is another person (review of cb9d329, C1)."""
    WorkplaceUser.objects.create(
        user=bob_user, workplace_fqdn=BOB["workplace_fqdn"], organization_id="beta"
    )

    put(admin_client, group, T0, [{**BOB, "email": "bob.martin@acme-mail.test"}])

    assert role_of(bob_user, plan) is None
    assert models.Invitation.objects.filter(
        document=plan, email="bob.martin@acme-mail.test"
    ).exists()


def test_a_deactivated_account_takes_no_access_and_is_not_counted(
    admin_client, plan, drive, bob_user
):
    gone = factories.UserFactory(email="gone@docs-drive.test", is_active=False)
    for user in (bob_user, gone):
        WorkplaceUser.objects.create(user=user, workplace_fqdn=BOB["workplace_fqdn"])

    put(admin_client, drive, T0, [{**BOB, "email": "x@instance-mail.test", "sub": ""}])

    assert role_of(bob_user, plan) == "editor"
    assert role_of(gone, plan) is None


def test_the_instance_of_a_member_is_compared_without_case(
    admin_client, plan, drive, bob_user
):
    WorkplaceUser.objects.create(user=bob_user, workplace_fqdn="Bob.Example.NET")

    put(
        admin_client,
        drive,
        T0,
        [{**BOB, "email": "x@instance-mail.test", "sub": "", "workplace_fqdn": "bob.example.net"}],
    )

    assert role_of(bob_user, plan) == "editor"


def test_a_list_older_than_the_one_of_the_grant_changes_nothing(plan, drive, bob_user):
    from twake import views

    views.write_members(drive, [BOB], datetime.datetime(2026, 11, 27, 10, 0, 5, tzinfo=datetime.UTC))
    views.write_members(drive, [], datetime.datetime(2026, 11, 27, 10, 0, 1, tzinfo=datetime.UTC))

    drive.refresh_from_db()
    assert drive.members_as_of.second == 5
    assert drive.members.filter(email=BOB["email"], removed=False).exists()


def test_a_group_grant_without_organisation_links_nobody(admin_client, plan, bob_user):
    """A group grant posed before the organisation was kept: its members are
    named by e-mail only, never by an instance of any organisation."""
    old = Grant.objects.create(
        document=plan, source_kind="group", source_id=GROUP, role="reader"
    )
    WorkplaceUser.objects.create(
        user=bob_user, workplace_fqdn=BOB["workplace_fqdn"], organization_id="acme"
    )

    put(admin_client, old, T0, [{**BOB, "email": "bob.martin@acme-mail.test"}])

    assert role_of(bob_user, plan) is None


def test_the_instance_of_a_member_is_compared_without_case_on_her_side(
    admin_client, plan, drive, bob_user
):
    WorkplaceUser.objects.create(user=bob_user, workplace_fqdn="bob.example.net")

    put(
        admin_client,
        drive,
        T0,
        [{**BOB, "email": "x@instance-mail.test", "sub": "", "workplace_fqdn": "BOB.Example.NET"}],
    )

    assert role_of(bob_user, plan) == "editor"


def test_a_deactivated_account_is_not_linked_by_its_sub(
    admin_client, plan, group, bob_user
):
    WorkplaceUser.objects.create(user=bob_user, organization_id="acme")
    models.User.objects.filter(pk=bob_user.pk).update(is_active=False)

    put(admin_client, group, T0, [{**BOB, "email": "bob.martin@acme-mail.test", "workplace_fqdn": ""}])

    assert role_of(bob_user, plan) is None


def test_a_group_member_is_the_account_of_her_instance_in_the_organisation(
    admin_client, plan, group, bob_user
):
    WorkplaceUser.objects.create(
        user=bob_user, workplace_fqdn=BOB["workplace_fqdn"], organization_id="acme"
    )
    other = factories.UserFactory(email="other@docs-drive.test")
    WorkplaceUser.objects.create(
        user=other, workplace_fqdn=BOB["workplace_fqdn"], organization_id="beta"
    )

    put(admin_client, group, T0, [{**BOB, "email": "bob.martin@acme-mail.test", "sub": ""}])

    assert role_of(bob_user, plan) == "reader"
    assert role_of(other, plan) is None


def end_drive(client, as_of, owner=None, source_kind="shared_drive"):
    """The list of an ended drive of a person: nobody, its owner named apart."""
    return client.put(
        "/twake/grants/members/",
        {
            "source_kind": source_kind,
            "source_id": DRIVE if source_kind == "shared_drive" else GROUP,
            "as_of": as_of,
            "members": [],
            "owner": owner or BOB,
        },
        format="json",
    )


def test_the_owner_of_an_ended_drive_keeps_her_access_as_her_own(
    admin_client, drive, bob_user, erin_user
):
    put_source(admin_client, T0, [BOB, ERIN])

    [report] = end_drive(admin_client, T1).json()["documents"]

    assert role_of(bob_user, drive.document) == "editor"
    assert role_of(erin_user, drive.document) is None
    assert not ManagedAccess.objects.exists()
    assert GrantMember.objects.get(email=BOB["email"]).removed
    assert [p["sub"] for p in report["removed"]] == ["erin"]


def test_a_replayed_or_late_end_gives_the_owner_nothing_back(
    admin_client, drive, bob_user
):
    put_source(admin_client, T0, [BOB])
    end_drive(admin_client, T1)
    models.DocumentAccess.objects.filter(user=bob_user).delete()

    end_drive(admin_client, T1)
    end_drive(admin_client, T2)
    end_drive(admin_client, T0)
    recompute(admin_client)

    assert role_of(bob_user, drive.document) is None


def test_the_owner_keeps_the_role_of_the_drive_not_the_one_of_another_grant(
    admin_client, plan, group, bob_user
):
    drive = Grant.objects.create(
        document=plan,
        source_kind="shared_drive",
        source_id=DRIVE,
        owner_instance="acme.example.net",
        role="reader",
    )
    put(admin_client, group, T0, [BOB])
    group.role = "editor"
    group.save()
    put_source(admin_client, T0, [BOB])
    assert role_of(bob_user, drive.document) == "editor"

    end_drive(admin_client, T1)
    put(admin_client, group, T2, [])

    assert role_of(bob_user, plan) == "reader"


def test_the_invitation_of_the_owner_of_an_ended_drive_stays(admin_client, drive):
    put_source(admin_client, T0, [BOB])

    end_drive(admin_client, T1)

    invitation = models.Invitation.objects.get()
    assert (invitation.email, invitation.role) == (BOB["email"], "editor")
    assert not ManagedInvitation.objects.exists()


def test_an_owner_whose_account_has_another_email_keeps_the_role_of_the_drive(
    admin_client, drive
):
    account = factories.UserFactory(sub="bob", email="robert@example.com")
    settle(account, BOB["workplace_fqdn"])
    put_source(admin_client, T0, [BOB])
    assert role_of(account, drive.document) == "editor"

    end_drive(admin_client, T1)

    assert role_of(account, drive.document) == "editor"


def test_an_owner_named_without_an_email_keeps_the_role_of_the_drive(
    admin_client, drive, bob_user
):
    settle(bob_user, BOB["workplace_fqdn"])
    put_source(admin_client, T0, [AT_BOB])

    response = end_drive(admin_client, T1, owner=AT_BOB)

    assert response.status_code == 200
    assert role_of(bob_user, drive.document) == "editor"


def test_without_an_email_nothing_is_kept_as_her_own(admin_client, drive):
    other = factories.UserFactory(email="")
    access = factories.UserDocumentAccessFactory(
        document=drive.document, user=other, role="reader"
    )
    put_source(admin_client, T0, [AT_BOB])
    ManagedAccess.objects.create(access=access, previous_role="reader")

    end_drive(admin_client, T1, owner=AT_BOB)

    assert role_of(other, drive.document) == "reader"


@pytest.fixture
def two_grants(plan, group):
    """A drive grant that reads and a group grant that edits, on one document."""
    group.role = "editor"
    group.save()
    return Grant.objects.create(
        document=plan,
        source_kind="shared_drive",
        source_id=DRIVE,
        owner_instance="acme.example.net",
        role="reader",
    )


def test_the_invitation_of_the_owner_keeps_the_stronger_role_of_another_grant(
    admin_client, plan, group, two_grants
):
    put(admin_client, group, T0, [BOB])
    put_source(admin_client, T0, [BOB])

    end_drive(admin_client, T1)

    assert models.Invitation.objects.get().role == "editor"

    put(admin_client, group, T2, [])

    assert models.Invitation.objects.get().role == "reader"
    assert not ManagedInvitation.objects.exists()


def test_the_account_of_an_invited_owner_keeps_the_role_of_the_drive(
    admin_client, plan, group, two_grants
):
    put(admin_client, group, T0, [BOB])
    put_source(admin_client, T0, [BOB])
    end_drive(admin_client, T1)

    bob_user = factories.UserFactory(sub="bob", email=BOB["email"])

    assert role_of(bob_user, plan) == "editor"

    put(admin_client, group, T2, [])

    assert role_of(bob_user, plan) == "reader"


def test_a_weaker_group_leaves_the_invitation_of_the_owner_at_the_role_of_the_drive(
    admin_client, group, drive
):
    put_source(admin_client, T0, [BOB])
    put(admin_client, group, T0, [BOB])
    end_drive(admin_client, T1)

    put(admin_client, group, T2, [BOB, ERIN])

    assert models.Invitation.objects.get(email=BOB["email"]).role == "editor"


@pytest.mark.parametrize("account", [True, False])
def test_an_owner_who_only_read_in_her_drive_keeps_reading(
    admin_client, drive, account
):
    if account:
        factories.UserFactory(sub="bob", email=BOB["email"])
    put_source(admin_client, T0, [{**BOB, "read_only": True}])

    end_drive(admin_client, T1)

    kept = models.DocumentAccess if account else models.Invitation
    assert kept.objects.exclude(role="owner").get().role == "reader"


def test_an_owner_named_with_a_group_is_ignored(admin_client, group, bob_user):
    put(admin_client, group, T0, [BOB])

    end_drive(admin_client, T1, source_kind="group")

    assert role_of(bob_user, group.document) is None


# A member of a drive invited by their Twake address alone, or whose e-mail changed
# (a member is recognised by their instance, then by their e-mail).
AT_BOB = {"workplace_fqdn": "bob.example.net"}
AT_ERIN = {"workplace_fqdn": "erin.example.net"}


def settle(user, fqdn):
    WorkplaceUser.objects.create(user=user, workplace_fqdn=fqdn)


def test_a_member_named_by_their_instance_gets_the_access_then_loses_it(
    admin_client, drive, bob_user
):
    settle(bob_user, "bob.example.net")

    added = post_drive(admin_client, T1, add=[AT_BOB])
    assert added.status_code == 200
    assert role_of(bob_user, drive.document) == "editor"

    post_drive(admin_client, T2, remove=[AT_BOB])
    assert role_of(bob_user, drive.document) is None


def test_the_instance_of_a_member_of_a_drive_wins_over_their_email(
    admin_client, drive, bob_user, erin_user
):
    """The drive holds for bob an e-mail that is now that of another account."""
    settle(bob_user, "bob.example.net")

    post_drive(admin_client, T1, add=[{"email": ERIN["email"], **AT_BOB}])

    assert role_of(bob_user, drive.document) == "editor"
    assert role_of(erin_user, drive.document) is None


def test_a_member_removed_under_another_email_loses_the_access(
    admin_client, drive, bob_user
):
    settle(bob_user, "bob.example.net")
    post_drive(admin_client, T1, add=[{**BOB, **AT_BOB}])

    post_drive(admin_client, T2, remove=[{"email": "robert@example.com", **AT_BOB}])

    assert role_of(bob_user, drive.document) is None


def test_two_members_named_by_their_instances_stay_apart(
    admin_client, drive, bob_user, erin_user
):
    settle(bob_user, "bob.example.net")
    settle(erin_user, "erin.example.net")
    put_source(admin_client, T1, [AT_BOB, AT_ERIN])

    post_drive(admin_client, T2, remove=[AT_BOB])

    assert role_of(bob_user, drive.document) is None
    assert role_of(erin_user, drive.document) == "editor"


def test_a_full_list_without_a_member_named_by_their_instance_takes_the_access(
    admin_client, drive, bob_user, erin_user
):
    settle(bob_user, "bob.example.net")
    settle(erin_user, "erin.example.net")
    put_source(admin_client, T1, [AT_BOB, AT_ERIN])

    put_source(admin_client, T2, [AT_ERIN])

    assert role_of(bob_user, drive.document) is None
    assert role_of(erin_user, drive.document) == "editor"


def test_an_old_row_without_instance_is_still_found_by_email(
    admin_client, drive, bob_user
):
    post_drive(admin_client, T1, add=[{"email": BOB["email"]}])

    post_drive(admin_client, T2, remove=[{**BOB, **AT_BOB}])

    assert role_of(bob_user, drive.document) is None


def test_a_member_who_signs_up_after_the_grant_of_their_instance_gets_the_access(
    admin_client, drive
):
    post_drive(admin_client, T1, add=[AT_BOB])

    created = admin_client.post(
        "/twake/users/",
        {"sub": "bob", "email": BOB["email"], **AT_BOB},
        format="json",
    )

    assert created.status_code == 201
    user = models.User.objects.get(sub="bob")
    assert role_of(user, drive.document) == "editor"


def test_a_member_with_neither_email_nor_instance_is_refused(admin_client, drive):
    assert post_drive(admin_client, T1, add=[{}]).status_code == 400


def test_a_removal_takes_the_row_of_its_email_alone(admin_client, drive, bob_user):
    """Stack tells the removal of each revoked e-mail at once: the row left
    under another e-mail of the instance keeps the person in the drive
    (cozy-stack #5768)."""
    settle(bob_user, "bob.example.net")
    robert = {"email": "robert@example.com", **AT_BOB}
    bob = {**AT_BOB, "email": BOB["email"]}
    put_source(admin_client, T0, [bob, robert])

    post_drive(admin_client, T1, remove=[robert])
    assert role_of(bob_user, drive.document) == "editor"

    post_drive(admin_client, T2, remove=[bob])
    assert role_of(bob_user, drive.document) is None


def test_a_list_read_before_the_removal_of_one_email_keeps_the_other(
    admin_client, drive, bob_user
):
    settle(bob_user, "bob.example.net")
    robert = {"email": "robert@example.com", **AT_BOB}
    both = [{**AT_BOB, "email": BOB["email"]}, robert]
    put_source(admin_client, T0, both)
    post_drive(admin_client, T2, remove=[robert])

    put_source(admin_client, T1, both)

    assert role_of(bob_user, drive.document) == "editor"


def test_an_email_told_on_another_instance_leaves_the_former_one(
    admin_client, drive, bob_user
):
    """Stack keeps one row per e-mail: when the entry left is on another
    instance, it tells an update of the row and no removal (cozy-stack #5768)."""
    settle(bob_user, "bob.example.net")
    post_drive(admin_client, T1, add=[BOB])
    assert role_of(bob_user, drive.document) == "editor"

    post_drive(admin_client, T2, add=[{**BOB, "workplace_fqdn": "bob2.example.net"}])

    assert role_of(bob_user, drive.document) is None


def test_a_removal_leaves_the_instance_the_email_was_given_to_before(
    admin_client, drive, bob_user
):
    """A removal told late for an instance whose e-mail is now that of bob."""
    settle(bob_user, "bob.example.net")
    post_drive(admin_client, T0, add=[BOB])

    post_drive(
        admin_client,
        T1,
        remove=[{"email": BOB["email"], "workplace_fqdn": "former.example.net"}],
    )

    assert role_of(bob_user, drive.document) == "editor"


def test_a_list_read_before_a_removal_does_not_give_the_instance_back(
    admin_client, drive, bob_user
):
    """The removal is told under one e-mail; a list read before it, with both
    e-mails of the instance, arrives after."""
    settle(bob_user, "bob.example.net")
    robert = {"email": "robert@example.com", **AT_BOB}
    both = [{**AT_BOB, "email": BOB["email"]}, robert]
    post_drive(admin_client, T2, remove=[robert])

    put_source(admin_client, T1, both)
    assert role_of(bob_user, drive.document) is None

    put_source(admin_client, T3, both)
    assert role_of(bob_user, drive.document) == "editor"


@pytest.mark.parametrize("revoked", [0, 1])
def test_two_entries_of_an_instance_told_one_by_one_stay_apart(
    admin_client, drive, bob_user, revoked
):
    """Stack tells `member.added` for each e-mail, then the removal of the
    revoked one alone: the entry left keeps the person in the drive."""
    settle(bob_user, "bob.example.net")
    entries = [AT_BOB, {"email": "robert@example.com", **AT_BOB}]
    post_drive(admin_client, T1, add=entries[:1])
    post_drive(admin_client, T2, add=entries[1:])

    post_drive(admin_client, T3, remove=[entries[revoked]])

    assert role_of(bob_user, drive.document) == "editor"


def test_a_removal_told_before_its_addition_takes_the_row_of_the_instance(
    admin_client, drive, bob_user
):
    """Known limit: the addition of the second e-mail is received after its
    removal. The access comes back with the next full list."""
    settle(bob_user, "bob.example.net")
    bob = {**AT_BOB, "email": BOB["email"]}
    robert = {"email": "robert@example.com", **AT_BOB}
    post_drive(admin_client, T1, add=[bob])

    post_drive(admin_client, T3, remove=[robert])
    post_drive(admin_client, T2, add=[robert])
    assert role_of(bob_user, drive.document) is None

    put_source(admin_client, T4, [bob])
    assert role_of(bob_user, drive.document) == "editor"


@pytest.mark.parametrize(
    "rights_before,address",
    [
        ([], "bob.example.net"),
        ([True], "bob.example.net"),
        ([True], "https://bob.example.net/"),
    ],
    ids=["by_address", "right_changed_before", "address_with_a_slash"],
)
def test_a_member_invited_back_under_another_name_is_removed(
    admin_client, drive, bob_user, rights_before, address
):
    settle(bob_user, "bob.example.net")
    again = {"workplace_fqdn": address}
    post_drive(admin_client, T0, add=[BOB])
    for read_only in rights_before:
        post_drive(admin_client, T0, add=[{**BOB, "read_only": read_only}])
    post_drive(admin_client, T1, remove=[BOB])

    post_drive(admin_client, T2, add=[again])
    assert role_of(bob_user, drive.document) == "editor"
    post_drive(admin_client, T3, add=[{**again, "read_only": True}])
    assert role_of(bob_user, drive.document) == "reader"

    post_drive(admin_client, T4, remove=[again])
    assert role_of(bob_user, drive.document) is None
