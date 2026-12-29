"""The grant of a drive on a document created in it: posed once, against the
proof of the creation, and no other way."""

import threading

from django.db import connection

import pytest
from rest_framework.test import APIClient

from core import factories, models

from twake import events
from twake.models import DocumentGestures, Grant, Outbox

from .conftest import S2S_TOKEN, outbox

pytestmark = pytest.mark.django_db
API = "/api/v1.0/"
T1 = "2126-01-01T10:00:00Z"


def created(client, placement=True):
    body = {"title": "Plan"}
    if placement:
        body["placement"] = {"instance": "acme.example.net", "dir_id": "d1"}
    response = client.post(f"{API}twake/documents/", body, format="json")
    assert response.status_code == 201, response.content
    return models.Document.objects.get(pk=response.json()["id"])


def proof_of(document):
    return DocumentGestures.objects.get(document=document).creation_proof


def pose(client, document, drive="drive-x", **extra):
    body = {"as_of": T1, **extra}
    if drive:
        body |= {
            "source_kind": "shared_drive",
            "source_id": drive,
            "owner_instance": "acme.example.net",
            "name": "X",
            "role": "editor",
        }
    return client.post(f"/twake/documents/{document.pk}/grants/", body, format="json")


def refused(response):
    return (response.status_code, response.json()) == (
        403,
        {"applied": False, "reason": "no_proof"},
    )


def test_the_proof_goes_with_the_event_of_the_creation(session_client):
    document = created(session_client)
    placement = outbox(events.DOCUMENT_CREATED)[-1].data["placement"]
    assert placement["proof"] == proof_of(document)
    assert len(placement["proof"]) >= 32


@pytest.mark.parametrize("placement", [True, False])
def test_the_access_of_the_creator_says_the_document_was_placed(
    session_client, placement
):
    created(session_client, placement=placement)
    assert list(Outbox.objects.order_by("time", "id").values_list("type", flat=True)) == [
        events.DOCUMENT_CREATED,
        events.ACCESS_CREATED,
    ]
    access = outbox(events.ACCESS_CREATED)[0].data
    assert access.get("placed") is (True if placement else None)
    assert ("placed" in access) is placement


@pytest.mark.parametrize(
    "instance",
    [
        "acme.example.net",
        "Acme.Example.NET",
        "alice",
        "alice.localhost:8080",
        "alice.127.0.0.1.nip.io:4810",
        "xn--quipe-9ua.example.net",
        "équipe.example.net",
    ],
)
def test_a_placement_takes_an_instance_that_is_a_host(session_client, instance):
    body = {"placement": {"instance": instance, "dir_id": "d1"}}
    response = session_client.post(f"{API}twake/documents/", body, format="json")
    assert response.status_code == 201, response.content
    published = outbox(events.DOCUMENT_CREATED)[-1].data["placement"]["instance"]
    assert published == instance.lower()


@pytest.mark.parametrize(
    "instance",
    [
        "https://acme.example.net",
        "acme.example.net/",
        "acme example.net",
        "alice@acme.example.net",
        "acme.example.net?a=1",
        "acme_1.example.net",
        "-acme.example.net",
        "acme..example.net",
        "acme.example.net.",
        "acme.example.net:",
        "acme.example.net:123456",
        ":8080",
    ],
)
def test_a_placement_refuses_an_instance_that_is_no_host(session_client, instance):
    body = {"placement": {"instance": instance, "dir_id": "d1"}}
    response = session_client.post(f"{API}twake/documents/", body, format="json")
    assert response.status_code == 400, response.content
    assert "instance" in response.json()["placement"]
    assert not models.Document.objects.exists()


def test_a_document_created_without_a_placement_has_none(session_client, admin_client):
    document = created(session_client, placement=False)
    assert not DocumentGestures.objects.filter(document=document).exists()
    for proof in ("", None, "None"):
        assert pose(admin_client, document, creation_proof=proof).status_code in (400, 403)
    assert not Grant.objects.exists()


def test_the_proof_poses_the_grant_once(session_client, admin_client):
    document = created(session_client)
    proof = proof_of(document)

    assert pose(admin_client, document, creation_proof=proof).status_code == 201
    assert proof_of(document) is None
    assert refused(pose(admin_client, document, creation_proof=proof))
    assert Grant.objects.count() == 1

    # Taken back, it does not come back with the same event
    Grant.objects.all().delete()
    assert refused(pose(admin_client, document, creation_proof=proof))
    assert not Grant.objects.exists()


def test_no_proof_poses_nothing(session_client, admin_client):
    document, other = created(session_client), created(session_client)
    for extra in ({}, {"creation_proof": "wrong"}, {"creation_proof": proof_of(other)}):
        assert refused(pose(admin_client, document, **extra))
    assert not Grant.objects.exists()
    assert proof_of(document) and proof_of(other)


def test_the_key_of_its_copy_poses_the_grant_of_a_copy(session_client, admin_client):
    document, other = created(session_client), created(session_client)
    DocumentGestures.objects.filter(document=other).update(copied_from="alice.example.net:f1")

    assert refused(pose(admin_client, document, copy_key="alice.example.net:f1"))
    assert refused(pose(admin_client, other, copy_key="alice.example.net:f2"))
    assert pose(admin_client, other, copy_key="alice.example.net:f1").status_code == 201
    # A document without a key is the copy of nothing
    assert pose(admin_client, document, copy_key="").status_code in (400, 403)
    assert Grant.objects.count() == 1


def test_a_creation_out_of_a_drive_uses_the_proof_up(session_client, admin_client):
    document = created(session_client)
    proof = proof_of(document)
    response = pose(admin_client, document, drive=None, creation_proof=proof)
    assert (response.status_code, response.json()) == (200, {"applied": True})
    assert refused(pose(admin_client, document, creation_proof=proof))
    assert not Grant.objects.exists()


@pytest.mark.parametrize("by", ["alice", None])
def test_a_move_uses_the_proof_up(session_client, admin_client, by):
    document = created(session_client)
    proof = proof_of(document)
    move = {"field": "move", "as_of": "2026-11-28T10:00:00Z", "left": "drive-x"}
    response = admin_client.post(
        f"/twake/documents/{document.pk}/gestures/apply/", move | ({"sub": by} if by else {}), format="json"
    )
    assert response.status_code == 200, response.content
    assert refused(pose(admin_client, document, creation_proof=proof))


def test_a_refused_move_leaves_the_proof(session_client, admin_client, bob):
    document = created(session_client)
    response = admin_client.post(
        f"/twake/documents/{document.pk}/gestures/apply/",
        {"field": "move", "as_of": T1, "left": "drive-x", "sub": bob.sub},
        format="json",
    )
    assert response.status_code == 403
    assert pose(admin_client, document, creation_proof=proof_of(document)).status_code == 201


def test_a_move_under_another_document_uses_the_proof_up(session_client, admin_client, alice):
    document = created(session_client)
    proof = proof_of(document)
    target = factories.DocumentFactory(users=[(alice, "owner")])
    response = session_client.post(
        f"{API}documents/{document.pk}/move/",
        {"target_document_id": str(target.pk), "position": "last-child"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert refused(pose(admin_client, document, creation_proof=proof))


@pytest.mark.parametrize("signal", [True, False])
def test_the_creator_is_still_the_owner(session_client, admin_client, alice, bob, signal):
    """Created in the drive, given to bob, left: a late event poses nothing."""
    document = created(session_client)
    proof = proof_of(document)
    models.DocumentAccess.objects.create(document=document, user=bob, role="owner")
    accesses = models.DocumentAccess.objects.filter(document=document, user=alice)
    if signal:
        accesses.get().delete()
        assert proof_of(document) is None
    else:
        accesses._raw_delete(accesses.db)
    assert refused(pose(admin_client, document, creation_proof=proof))
    # Back as the owner, it is too late
    models.DocumentAccess.objects.create(document=document, user=alice, role="owner")
    assert refused(pose(admin_client, document, creation_proof=proof))
    assert not Grant.objects.exists()


def test_a_weaker_role_of_the_creator_uses_the_proof_up(session_client, alice, bob):
    document = created(session_client)
    models.DocumentAccess.objects.create(document=document, user=bob, role="owner")
    access = models.DocumentAccess.objects.get(document=document, user=alice)
    access.role = "administrator"
    access.save()
    assert proof_of(document) is None


def test_another_person_leaving_keeps_the_proof(session_client, admin_client, bob):
    document = created(session_client)
    models.DocumentAccess.objects.create(document=document, user=bob, role="reader").delete()
    assert pose(admin_client, document, creation_proof=proof_of(document)).status_code == 201


def test_a_document_in_the_trash_takes_no_grant(session_client, admin_client):
    document = created(session_client)
    proof = proof_of(document)
    document.soft_delete()
    assert pose(admin_client, document, creation_proof=proof).status_code == 404
    assert not Grant.objects.exists()


def test_two_unproven_moves_do_not_pose_it_either(session_client, admin_client):
    """Delivered in any order, with a proof waiting."""
    document = created(session_client)
    for move in (
        {"as_of": "2026-11-27T10:00:05Z", "left": "drive-a"},
        {
            "as_of": "2026-11-27T10:00:02Z",
            "left": "drive-a",
            "arrived": {"source_id": "drive-b", "owner_instance": "acme.example.net"},
        },
    ):
        admin_client.post(
            f"/twake/documents/{document.pk}/gestures/apply/", {"field": "move", **move}, format="json"
        )
    assert not Grant.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_one_of_two_events_at_once_poses_it(session_client):
    document = created(session_client)
    proof = proof_of(document)
    barrier, statuses = threading.Barrier(2), []

    def event(drive):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {S2S_TOKEN}")
        barrier.wait()
        statuses.append(pose(client, document, drive=drive, creation_proof=proof).status_code)
        connection.close()

    threads = [threading.Thread(target=event, args=(d,)) for d in ("drive-x", "drive-y")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(statuses) == [201, 403]
    assert Grant.objects.count() == 1
