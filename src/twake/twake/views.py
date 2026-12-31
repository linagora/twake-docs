"""Routes of the twake app.

Two families: the routes of the Docs front, with the session of the user, and
the admin routes of the side service, with the server-to-server token.
"""

import base64
import hashlib
import json
import secrets
import time
from collections import defaultdict
from functools import partial
from urllib.parse import urlencode

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.dateparse import parse_datetime

from rest_framework import exceptions, status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core import models
from core.api.serializers import DocumentDuplicationSerializer
from core.api.viewsets import DocumentViewSet
from core.choices import PRIVILEGED_ROLES, RoleChoices
from core.services import mime_types
from core.services.converter_services import (
    ConversionError,
    Converter,
    ServiceUnavailableError,
)
from core.services.yhub_services import YHubError, YHubService
from core.tasks.access import reset_service_connections_on_commit
from core.tasks.documents import sync_service_restorations_in_cascade
from core.utils.treebeard import create_tree_node_with_retry

from . import email_changes, events, serializers, side_service
from .authentication import TwakeServerToServerAuthentication, find_author
from .entry_points import drive_members_of, drives_of, find_by_instances, find_people
from .entry_points import entry_points as compute_entry_points
from .models import (
    DocumentGestures,
    Grant,
    GrantMember,
    ManagedAccess,
    ManagedInvitation,
    SourceKind,
    WorkplaceUser,
    normalize_instance,
    workplace_fqdn_of,
)
from .oidc import WORKPLACE_FQDN_SESSION_KEY
from .rules import by_the_app


def document_or_404(document_id):
    """A document that is not in the trash."""
    return get_object_or_404(
        models.Document, pk=document_id, ancestors_deleted_at__isnull=True
    )


def can_manage(document, user):
    """Who may share: administrators and owners, ancestors included."""
    return document.get_role(user) in PRIVILEGED_ROLES


# Front routes, session of the user


ID_TOKEN_MARGIN_SECONDS = 5 * 60


def id_token_expiry(id_token):
    """The `exp` claim of a JWT, read without checking the signature: the
    token is the one the backend itself got from the SSO. None if unreadable."""
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
        return int(claims["exp"])
    except AttributeError, IndexError, KeyError, TypeError, ValueError:
        return None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def session(request):
    """What the Twake bar and SDK of the front need: the SSO id token and the
    Workplace address of the user.

    The SSO gives id tokens of one hour and nobody renews them, while the
    session of Docs lasts 12 hours. Like Mail and Calendar, which go through
    the SSO again at each load, an id token about to expire is not given: the
    answer is a 401 with the URL of a silent login (`prompt=none`) that comes
    back to the page, `next`, with a new id token.
    """
    id_token = request.session.get("oidc_id_token")
    workplace_fqdn = request.session.get(WORKPLACE_FQDN_SESSION_KEY)
    expiry = id_token_expiry(id_token)
    if workplace_fqdn and (
        expiry is None or expiry - time.time() < ID_TOKEN_MARGIN_SECONDS
    ):
        query = urlencode(
            {"silent": "true", "next": request.query_params.get("next") or "/"}
        )
        return Response(
            {
                "detail": "The id token of the session has expired.",
                "refresh_url": f"{reverse('oidc_authentication_init')}?{query}",
            },
            status=status.HTTP_401_UNAUTHORIZED,
        )
    return Response(
        {
            "sub": request.user.sub,
            "id_token": id_token,
            "workplace_fqdn": workplace_fqdn,
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def create_document(request):
    """Create a root document, with the placement of its pointer when Drive asks
    for it and a markdown content when another app gives one. The side service
    writes the pointer from the event."""
    serializer = serializers.CreateDocumentSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    content = serializer.validated_data.get("content")
    update = None
    if content is not None:
        try:
            update = Converter().convert(content, mime_types.MARKDOWN, mime_types.YJS)
        except ServiceUnavailableError:
            return Response(
                {"content": ["Could not reach the converter"]},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except ConversionError:
            return Response(
                {"content": ["Could not convert content"]},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
    placement = serializer.validated_data.get("placement")
    if placement:
        placement = {**placement, "proof": secrets.token_urlsafe(32)}
    try:
        with transaction.atomic():
            events.set_next_placement(placement)
            try:
                document = create_tree_node_with_retry(
                    lambda: models.Document.add_root(
                        creator=request.user,
                        title=serializer.validated_data.get("title") or None,
                    )
                )
            finally:
                events.set_next_placement(None)
            access = models.DocumentAccess.objects.create(
                document=document, user=request.user, role=RoleChoices.OWNER
            )
            if placement:
                events.mark_access_placed(access)
                DocumentGestures.objects.update_or_create(
                    document=document, defaults={"creation_proof": placement["proof"]}
                )
            # After the access: the owner reads the first version yhub saves
            if update is not None:
                YHubService(user=request.user).create_ydoc(document, update)
    except YHubError:
        return Response(
            {"content": ["Could not save the document content"]},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    return Response({"id": str(document.pk)}, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def share_by_email(request, document_id):
    """Share a document with a person named by email, as the suggestions of the
    Workplace give them: an access when Docs knows the person, an invitation
    otherwise, with the sharing email of Docs in both cases."""
    document = document_or_404(document_id)
    if not can_manage(document, request.user):
        raise exceptions.PermissionDenied()
    serializer = serializers.ShareByEmailSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    email = serializer.validated_data["email"]
    role = serializer.validated_data["role"]
    # Compared by the database, as the account of the e-mail is found below
    if models.User.objects.filter(
        pk=request.user.pk, email__iexact=email
    ).exists() and own_role_from_grant(request.user, document):
        return Response(
            {"code": "own_role_from_grant"}, status=status.HTTP_403_FORBIDDEN
        )
    if (
        role == RoleChoices.OWNER
        and document.get_role(request.user) != RoleChoices.OWNER
    ):
        raise exceptions.PermissionDenied("Only owners can assign owners.")
    user = models.User.objects.filter(email__iexact=email).first()
    if user is not None:
        access = models.DocumentAccess.objects.filter(
            document=document, user=user
        ).first()
        if access is None:
            access = models.DocumentAccess.objects.create(
                document=document, user=user, role=role
            )
            document.send_invitation_email(
                user.email,
                role,
                request.user,
                user.language or request.user.language or settings.LANGUAGE_CODE,
            )
            created = True
        else:
            # The rules of the access route of Docs: an owner is changed by an
            # owner only, and never the last owner of a root
            if access.role != role and role not in access.get_abilities(
                request.user
            )["set_role_to"]:
                raise exceptions.PermissionDenied("This role cannot be set.")
            # The same person again: one line, the new role (story P13). While
            # a grant still gives her the document, the role given by hand is
            # her direct one and the strongest of the two wins, as give() does
            # (SHR-03); without a grant, the access is direct (stories G4, S7):
            # rules.direct_role_saved holds it, with the same role too.
            managed = ManagedAccess.objects.filter(access=access).exists()
            if managed or access.role != role:
                with transaction.atomic():
                    access.role = role
                    access.save(update_fields=["role", "updated_at"])
                access.refresh_from_db(fields=["role"])
            created = False
        return Response(
            {"kind": "access", "id": str(access.pk), "role": access.role},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
    invitation, created = fresh_invitation(
        email, document, {"role": role, "issuer": request.user}
    )
    # Given by hand, the invitation is direct from now on, as an access is
    ManagedInvitation.objects.filter(invitation=invitation).delete()
    if created:
        document.send_invitation_email(
            email, role, request.user, request.user.language or settings.LANGUAGE_CODE
        )
    elif invitation.role != role:
        invitation.role = role
        invitation.save(update_fields=["role", "updated_at"])
    return Response(
        {"kind": "invitation", "id": str(invitation.pk), "role": invitation.role},
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def no_user_search(request):
    """The user search of Docs, empty: one Docs serves every organisation, and
    its search finds anyone whose e-mail is close to the one typed. The share
    dialog of the platform suggests people from the contacts of the Workplace."""
    return Response([])


def own_role_from_grant(user, document):
    """Whether the rights of a person on a document come from a grant, on it or
    on one of its parents, with no direct role of administrator or owner at any
    level: her access follows the grant, she does not give herself a direct
    role, there nor on a subpage (Crash--, 01/12)."""
    held = False
    for access in models.DocumentAccess.objects.filter(
        document__path__in=document.get_self_and_ancestors_paths(), user=user
    ).select_related("twake_managed"):
        managed = getattr(access, "twake_managed", None)
        direct = access.role if managed is None else managed.previous_role
        if direct in PRIVILEGED_ROLES:
            return False
        held = held or managed is not None
    return held


def id_of(value):
    """An id of a request, in any form Docs takes (case, braces, no dashes, urn,
    integer), or None when it is none."""
    try:
        return models.User._meta.pk.to_python(value)
    except ValidationError:
        return None


def stays_under_grant(user, page, target_id, position):
    """Whether a page moved next to or under a target stays under a document
    whose grant gives the person her rights: still governed by the drive or
    the group, it is tidied, not taken (Crash--, 01/12)."""
    target = models.Document.objects.filter(pk=id_of(target_id)).first()
    if target is None:
        return False
    parent = target if position in ("first-child", "last-child") else target.get_parent()
    if parent is None:
        return False
    # Only a grant that makes her administrator of the page: a weaker one
    # higher up would widen the tree she may move it in (review v12)
    email = (user.email or "").lower()
    for grant in Grant.objects.filter(
        document__path__in=page.get_self_and_ancestors_paths(),
        role__in=PRIVILEGED_ROLES,
    ).select_related("document"):
        members = list(grant.members.filter(removed=False, read_only=False))
        for member in members:
            member.grant = grant
        accounts = account_emails(members)
        if email and any(accounts.get(m.pk, m.email) == email for m in members) and (
            parent.path.startswith(grant.document.path)
        ):
            return True
    return False


def fresh_invitation(email, document, defaults):
    """The invitation of an email to a document, created when there is none or
    when it expired: Docs no longer converts an expired one."""
    invitation = models.Invitation.objects.filter(email=email, document=document).first()
    if invitation is not None and not invitation.is_expired:
        return invitation, False
    if invitation is not None:
        invitation.delete()
    return (
        models.Invitation.objects.create(email=email, document=document, **defaults),
        True,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def managed_access_ids(request, document_id):
    """The accesses the grants of a document posed, without a direct role: the
    share dialog shows the group or the drive, not one line per member."""
    document = document_or_404(document_id)
    if document.get_role(request.user) is None and document.link_reach == "restricted":
        raise exceptions.PermissionDenied()
    ids = ManagedAccess.objects.filter(
        access__document=document, previous_role=""
    ).values_list("access_id", flat=True)
    return Response({"access_ids": [str(i) for i in ids]})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def grants(request, document_id):
    """List the grants of a document, or share it with a group."""
    document = document_or_404(document_id)
    role = document.get_role(request.user)
    if request.method == "GET":
        if role is None and document.link_reach == "restricted":
            raise exceptions.PermissionDenied()
        queryset = Grant.objects.filter(document=document).order_by("created_at")
        # A reader by link sees the lines, not the ids of the directory
        shown = serializers.GrantSerializer if role else serializers.GrantDisplaySerializer
        return Response(shown(queryset, many=True).data)
    if role not in PRIVILEGED_ROLES:
        raise exceptions.PermissionDenied()
    serializer = serializers.GroupGrantSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    organization = (
        WorkplaceUser.objects.filter(user=request.user)
        .values_list("organization_id", flat=True)
        .first()
    )
    if not organization or data["organization_id"] != organization:
        raise exceptions.PermissionDenied(
            "A group of another organization cannot be shared with."
        )
    try:
        known = side_service.group_exists(
            data["organization_id"], data["external_id"]
        )
    except side_service.DirectoryUnavailable:
        return Response(
            {"code": "directory_unavailable"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if not known:
        return Response({"code": "unknown_group"}, status=status.HTTP_400_BAD_REQUEST)
    source_id = group_doc_id(data["organization_id"], data["external_id"])
    existing = Grant.objects.filter(
        document=document, source_kind=SourceKind.GROUP, source_id=source_id
    ).first()
    if existing:
        change = serializers.GrantChangeSerializer(existing, data=data, partial=True)
        change.is_valid(raise_exception=True)
        save_changed_grant(change)
        return Response(serializers.GrantSerializer(change.instance).data)
    created = Grant.objects.create(
        document=document,
        source_kind=SourceKind.GROUP,
        source_id=source_id,
        organization_id=data["organization_id"],
        external_id=data["external_id"],
        name=data.get("name", ""),
        role=data["role"],
        created_by=request.user,
    )
    return Response(
        serializers.GrantSerializer(created).data, status=status.HTTP_201_CREATED
    )


def group_doc_id(organization_id, external_id):
    """The source of a group, as the side service computes it (`groupDocId`)."""
    key = f"{organization_id.strip()}\0{external_id.strip()}".encode()
    return "b2b-group-" + hashlib.sha256(key).hexdigest()[:32]


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def grant(request, document_id, grant_id):
    """Change the role of a grant, or remove it."""
    document = document_or_404(document_id)
    if not can_manage(document, request.user):
        raise exceptions.PermissionDenied()
    instance = get_object_or_404(Grant, pk=grant_id, document=document)
    # The grant of a drive follows the pointer: only the members of the drive
    # change it, in Drive (story S8)
    if instance.source_kind != SourceKind.GROUP:
        raise exceptions.PermissionDenied("The grant of a drive is changed in Drive.")
    if request.method == "DELETE":
        delete_grant(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)
    serializer = serializers.GrantChangeSerializer(
        instance, data=request.data, partial=True
    )
    serializer.is_valid(raise_exception=True)
    save_changed_grant(serializer)
    return Response(serializers.GrantSerializer(serializer.instance).data)


# Admin routes, server-to-server token


def admin_route(methods):
    """The decorators of an admin route."""

    def decorate(view):
        view = permission_classes([])(view)
        view = authentication_classes([TwakeServerToServerAuthentication])(view)
        return api_view(methods)(view)

    return decorate


class AdminPagination(PageNumberPagination):
    """Pages of at most 200, the size of a batch of the side service."""

    page_size = 200
    page_size_query_param = "page_size"
    max_page_size = 200


def person_of(user):
    """A person as the side service reads them, from a user loaded with
    `select_related("twake_workplace")`."""
    workplace = getattr(user, "twake_workplace", None)
    return {
        "sub": user.sub,
        "email": user.email,
        "workplace_fqdn": workplace.workplace_fqdn if workplace else "",
    }


def list_users(request):
    """Every person Docs knows with an instance, for the nightly pass."""
    users = (
        models.User.objects.filter(is_active=True, sub__isnull=False)
        .select_related("twake_workplace")
        .order_by("created_at", "id")
    )
    paginator = AdminPagination()
    page = paginator.paginate_queryset(users, request)
    return paginator.get_paginated_response([person_of(user) for user in page])


@admin_route(["GET", "POST"])
def ensure_user(request):
    """Create a user ahead of their first login, and convert their invitations
    into accesses, as Docs does at the first login (`User.save`). A GET lists
    the users."""
    if request.method == "GET":
        return list_users(request)
    serializer = serializers.EnsureUserSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = email_changes.follow([serializer.validated_data])[0]
    user = models.User.objects.filter(sub=data["sub"]).first()
    created = False
    if user is None:
        user = models.User.objects.filter(email__iexact=data["email"]).first()
        if user is not None and user.sub and user.sub != data["sub"]:
            return Response(
                {"email": ["This email belongs to another user."]},
                status=status.HTTP_409_CONFLICT,
            )
    if user is None:
        user = models.User(
            sub=data["sub"],
            email=data["email"],
            full_name=data.get("full_name") or None,
            language=data.get("language") or settings.LANGUAGE_CODE,
        )
        user.set_unusable_password()
        user.save()
        created = True
        # The conversion of the invitations is a bulk_create: no signal
        for access in models.DocumentAccess.objects.filter(user=user):
            events.emit(events.ACCESS_CREATED, events.access_data(access))
    workplace = {
        field: data[field]
        for field in ("workplace_fqdn", "organization_id")
        if field in data
    }
    before = workplace_fqdn_of(user.pk)
    if workplace:
        WorkplaceUser.objects.update_or_create(user=user, defaults=workplace)
    # The grants are read again only for a new account or a new instance
    if created or workplace_fqdn_of(user.pk) != before:
        named_otherwise(user)
    return Response(
        {"id": str(user.pk), "sub": user.sub, "created": created},
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@admin_route(["POST"])
def email_change(request):
    """
    A person's e-mail changed in the directory. Their account, the rows of the
    grants and the direct invitations follow them to the e-mail they have now;
    the change is kept, so that a list still naming a former e-mail is read at
    the new one. A change older than the one known is ignored. Two accounts,
    one on each e-mail, are never merged (409), and nothing is written then.
    """
    serializer = serializers.EmailChangeSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    previous, email = data["previous_email"].lower(), data["email"].lower()
    with transaction.atomic():
        before = email_changes.known()
        after = email_changes.told(before, previous, email, data["as_of"])
        if after is None:
            return Response({"changed": False, "documents": []})
        now = email_changes.current(after, email)
        # Every e-mail of the person, the former ones and the one they have now
        emails = {now} | {e for e in after if email_changes.current(after, e) == now}
        accounts = list(
            models.User.objects.select_for_update()
            .annotate(lowered=Lower("email"))
            .filter(lowered__in=emails)
        )
        if len(accounts) > 1:
            return Response(
                {"email": ["Two accounts hold the e-mails of this person."]},
                status=status.HTTP_409_CONFLICT,
            )
        email_changes.save(before, after)
        user = accounts[0] if accounts else None
        if user is not None and user.email.lower() != now:
            user.email = now
            user.save(update_fields=["email", "updated_at"])
        grants = {grant.pk: grant for grant in rename_members(emails - {now}, now)}
        release_direct_roles(emails)
        if user is not None:
            convert_invitations(user, emails)
        else:
            for grant in Grant.objects.select_related("document").filter(
                document_id__in=merge_invitations(emails, now)
            ):
                grants.setdefault(grant.pk, grant)
        documents = []
        for grant in grants.values():
            count_members(grant)
            report = recompute_accesses(grant.document, notify=False)
            documents.append(describe_changes(grant.document, report, grant))
    return Response({"changed": True, "documents": documents})


def rename_members(former, now):
    """The rows of former e-mails take the one the person has now; a row of the
    same grant and instance already under it keeps the access of either."""
    grants = {}
    for row in GrantMember.objects.select_for_update().select_related(
        "grant__document"
    ).filter(email__in=former):
        grants[row.grant_id] = row.grant
        twin = GrantMember.objects.filter(
            grant=row.grant, email=now, workplace_fqdn=row.workplace_fqdn
        ).first()
        if twin is None:
            row.email = now
            row.save(update_fields=["email"])
            continue
        newer = row if row.at > twin.at else twin
        twin.read_only = newer.read_only
        twin.removed = twin.removed and row.removed
        twin.at = max(row.at, twin.at)
        twin.save(update_fields=["read_only", "removed", "at"])
        row.delete()
    return list(grants.values())


def release_direct_roles(emails):
    """An invitation of a grant that holds a direct role becomes a direct one at
    that role, to follow the person as the direct invitations do."""
    for entry in (
        ManagedInvitation.objects.annotate(lowered=Lower("invitation__email"))
        .filter(lowered__in=emails)
        .exclude(previous_role="")
        .select_related("invitation")
    ):
        entry.invitation.role = entry.previous_role
        entry.invitation.save(update_fields=["role", "updated_at"])
        entry.delete()


def convert_invitations(user, emails):
    """The direct invitations of the person's e-mails become their accesses,
    as Docs does for its own e-mail at the creation of an account. Those of a
    grant follow its rows instead, so that the grant can take them back."""
    for invitation in direct_invitations(emails).select_related("document"):
        if invitation.is_expired:
            continue
        access = models.DocumentAccess.objects.filter(
            document=invitation.document, user=user
        ).first()
        if access is None:
            models.DocumentAccess.objects.create(
                document=invitation.document, user=user, role=invitation.role
            )
        elif RoleChoices.max(access.role, invitation.role) != access.role:
            access.role = invitation.role
            access.save(update_fields=["role", "updated_at"])
        invitation.delete()


def merge_invitations(emails, now):
    """Without an account, the direct invitations of the person's e-mails take
    the one they have now. Docs holds one per e-mail and document: the newest
    is kept, at the strongest role of those still valid. One a grant made to the
    new e-mail gives way: the documents returned are to be recomputed."""
    by_document = defaultdict(list)
    for invitation in direct_invitations(emails).order_by("-created_at"):
        by_document[invitation.document_id].append(invitation)
    of_grants = models.Invitation.objects.filter(
        email__iexact=now, document_id__in=by_document, twake_managed__isnull=False
    )
    given_way = set(of_grants.values_list("document_id", flat=True))
    models.Invitation.objects.filter(pk__in=of_grants.values("pk")).delete()
    for kept, *others in by_document.values():
        role = RoleChoices.max(
            *(i.role for i in (kept, *others) if not i.is_expired)
        )
        for other in others:
            other.delete()
        if kept.email != now or (role and role != kept.role):
            kept.email = now
            kept.role = role or kept.role
            kept.save(update_fields=["email", "role", "updated_at"])
    return given_way


def direct_invitations(emails):
    """The invitations to these e-mails a person made, not a grant."""
    return models.Invitation.objects.annotate(lowered=Lower("email")).filter(
        lowered__in=emails, twake_managed__isnull=True
    )


@admin_route(["POST"])
def entry_points(request):
    """The entry points of a batch of people, what `GET /documents/` of Docs
    gives each of them, in a few queries instead of one request per person."""
    serializer = serializers.EntryPointsSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    within = None
    if "within" in serializer.validated_data:
        within = get_object_or_404(
            models.Document, pk=serializer.validated_data["within"]
        )
    people = {
        **find_people(serializer.validated_data.get("people", [])),
        **find_by_instances(serializer.validated_data.get("instances", [])),
    }
    users = list({user.pk: user for user in people.values()}.values())
    found = compute_entry_points(users, within)
    document_ids = {doc.pk for entries, _ in found.values() for doc, *_ in entries}
    drives = drives_of(document_ids)
    member_emails, member_instances = drive_members_of(document_ids)
    workplace = dict(
        WorkplaceUser.objects.filter(user__in=users).values_list(
            "user_id", "workplace_fqdn"
        )
    )
    results = {}
    for identifier, user in people.items():
        entries, others = found[user.pk]
        email = (user.email or "").lower()
        fqdn = workplace.get(user.pk, "")
        results[identifier] = {
            "workplace_fqdn": fqdn,
            "entry_points": [
                {
                    "id": str(document.pk),
                    "title": document.title or "",
                    "role": role,
                    "deleted": deleted,
                    "drives": drives.get(document.pk, []),
                    "in_drive": email in member_emails[document.pk]
                    or bool(fqdn and fqdn in member_instances[document.pk]),
                }
                for document, role, deleted in entries
            ],
            "others": others,
        }
    return Response({"results": results})


GESTURE_DATES = {
    "trash": "trash_at",
    "restore": "trash_at",
    "title": "title_at",
    "move": "moved_at",
}


def not_applied(status_code, reason=None):
    body = {"applied": False}
    if reason:
        body["reason"] = reason
    return Response(body, status=status_code)


def created_by_owner(document):
    """Whether the creator of a document is still its owner."""
    return models.DocumentAccess.objects.filter(
        document=document, user_id=document.creator_id, role=RoleChoices.OWNER
    ).exists()


def has_drive_grant(document, source_id):
    return bool(source_id) and document.twake_grants.filter(
        source_kind=SourceKind.SHARED_DRIVE, source_id=source_id
    ).exists()


def find_owner(data):
    """The owner of the instance a gesture was done on, as find_author answers.
    The stack names her by an id of the instance that Docs does not know: her
    instance names her, the `sub` only when the instance is not given."""
    if data.get("owner_instance"):
        return find_author(None, data["owner_instance"], check_email=False)
    user = models.User.objects.filter(sub=data["sub"], is_active=True).first()
    return user, None if user else (status.HTTP_404_NOT_FOUND, "no_user")


def do_gesture(
    field,
    document,
    user,
    title=None,
    left=None,
    arrived=None,
    by_author=False,
    touches=lambda drive: True,
    left_held=False,
):
    """Do a gesture as the API of Docs does it for this user. Returns the
    response that refuses it, None when done or when there is nothing to do.
    A move has no person when it happens in the drive of an organization. An
    author that Docs cannot identify can do nothing."""
    forbidden = not_applied(status.HTTP_403_FORBIDDEN, "forbidden")
    if by_author and user is None:
        return forbidden
    if field == "trash" and document.deleted_at is None:
        if not document.get_abilities(user)["destroy"]:
            return forbidden
        document.soft_delete()
        reset_service_connections_on_commit(document.pk)
    elif field == "restore" and document.deleted_at is not None:
        if not document.get_abilities(user)["restore"]:
            return forbidden
        try:
            document.restore()
        except RuntimeError:
            return not_applied(status.HTTP_409_CONFLICT, "cannot_restore")
        transaction.on_commit(
            partial(sync_service_restorations_in_cascade.delay, str(document.pk))
        )
    elif field == "title":
        if not document.get_abilities(user)["partial_update"]:
            return forbidden
        document.title = title
        document.save(update_fields=["title", "updated_at"])
    elif field == "move":
        if user is not None and not can_manage(document, user):
            return forbidden
        if user is None and arrived and not (
            left_held or has_drive_grant(document, arrived["source_id"])
        ):
            # Nobody acts in the drive of an organization: only a document that
            # is in the drive it leaves, or already in the one it enters (a
            # replay), may enter another. When it names a drive it left, an
            # older move that brought it there may still be on its way: the
            # service tries this one again
            return not_applied(status.HTTP_403_FORBIDDEN, "unproven") if left else forbidden
        # The drive entered first, with the members Docs knows of it, then the
        # one left, in one recompute: a member of both keeps her access (MOV-22)
        if arrived and touches(arrived["source_id"]):
            arrived = dict(arrived)
            members = arrived.pop("members", None)
            members_as_of = arrived.pop("members_as_of", None)
            serializer, created = ensure_drive_grant(
                document, {**arrived, "role": RoleChoices.EDITOR}
            )
            # The members the stack read with the move, else the last list known
            if members_as_of is not None:
                members = email_changes.follow(members)
                write_members(serializer.instance, members, members_as_of)
            elif created:
                copy_known_members(serializer.instance)
        if left and touches(left) and not (arrived and arrived["source_id"] == left):
            document.twake_grants.filter(
                source_kind=SourceKind.SHARED_DRIVE, source_id=left
            ).delete()
        if (arrived and touches(arrived["source_id"])) or (left and touches(left)):
            recompute_accesses(document)
    return None


def copy_known_members(grant):
    """Give a drive grant new on a document the members of the last full list
    another document of that drive got. Their dates are kept: the list the
    stack sends for this grant is newer, and settles it."""
    known = (
        Grant.objects.filter(
            source_kind=SourceKind.SHARED_DRIVE,
            source_id=grant.source_id,
            members_as_of__isnull=False,
        )
        .exclude(pk=grant.pk)
        .order_by("-members_as_of")
        .first()
    )
    if known is None:
        return
    GrantMember.objects.bulk_create(
        GrantMember(
            grant=grant,
            email=member.email,
            sub=member.sub,
            workplace_fqdn=member.workplace_fqdn,
            read_only=member.read_only,
            at=member.at,
            removed=member.removed,
        )
        for member in known.members.all()
    )
    Grant.objects.filter(pk=grant.pk).update(members_as_of=known.members_as_of)
    count_members(grant)


@admin_route(["POST"])
def apply_gesture(request, document_id):
    """A gesture done in Drive, applied to the document and dated in one
    transaction, under the lock of the dates of the document: two gestures
    delivered at once or in the wrong order cannot leave the older one last."""
    serializer = serializers.ApplyGestureSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    if not models.Document.objects.filter(pk=document_id).exists():
        return not_applied(status.HTTP_404_NOT_FOUND, "no_document")
    user = None
    if data.get("author_email") or data.get("author_instance"):
        # The person who did the gesture in Drive acts, not the owner of the
        # instance it was done on. A gesture refuses them all the same way.
        user, refusal = find_author(data.get("author_email"), data.get("author_instance"))
        if refusal and refusal[0] == status.HTTP_400_BAD_REQUEST:
            return not_applied(*refusal)
    elif data.get("owner_instance") or data.get("sub"):
        user, refusal = find_owner(data)
        if refusal:
            return not_applied(*refusal)
    column = GESTURE_DATES[data["field"]]
    with transaction.atomic():
        # A move into a drive writes members: held before any row lock
        if data.get("arrived"):
            email_changes.hold()
        kept, _ = DocumentGestures.objects.select_for_update().get_or_create(
            document_id=document_id
        )
        as_of = data["as_of"]
        date = getattr(kept, column)
        stale = bool(date and as_of < date)
        # A move older than the last one still applies to the drives no newer
        # move touched: delivered in any order, the moves end in the same drives
        drives_at = dict(kept.drives_at or {})
        moved = [
            drive
            for drive in (
                data.get("left"),
                (data.get("arrived") or {}).get("source_id"),
            )
            if drive
        ]

        # A date alone, or with `proven` false when nothing proves that the
        # document was in the drive it left: it orders the moves, no more
        def seen(drive):
            entry = drives_at.get(drive)
            if isinstance(entry, dict):
                return parse_datetime(entry["at"]), entry["proven"]
            return (parse_datetime(entry), True) if entry else (None, False)

        def touches(drive):
            date = seen(drive)[0]
            return date is None or date <= as_of

        if stale and not (data["field"] == "move" and any(map(touches, moved))):
            return not_applied(status.HTTP_409_CONFLICT)
        document = models.Document.objects.get(pk=document_id)
        left = data.get("left")
        # A drive a newer move took the document out of held it: its grant is
        # gone with that move, not because it never had it
        left_held = has_drive_grant(document, left) or bool(
            left and not touches(left) and seen(left)[1]
        )
        refused = do_gesture(
            data["field"],
            document,
            user,
            data.get("title"),
            data.get("left"),
            data.get("arrived"),
            bool(data.get("author_email") or data.get("author_instance")),
            touches,
            left_held,
        )
        if refused:
            return refused
        dates = {} if stale else {column: as_of}
        if data["field"] == "move":
            unproven_left = user is None and not left_held
            for drive in list(filter(touches, moved)):
                if drive == left and unproven_left and not seen(drive)[1]:
                    drives_at[drive] = {"at": as_of.isoformat(), "proven": False}
                else:
                    drives_at[drive] = as_of.isoformat()
            dates["drives_at"] = drives_at
            # From now on the moves say where it is
            dates["creation_proof"] = None
        DocumentGestures.objects.filter(pk=kept.pk).update(**dates)
    return Response({"applied": True})


@admin_route(["POST"])
def copy_document(request, document_id):
    """Copy a document for a file copied in Drive, once per key: the copy and its
    key are written in one transaction, so a replay finds the copy."""
    serializer = serializers.CopyDocumentSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    def known(user):
        """The copy of the key, only when it is the copy of this document by
        this person: a file whose document changed is refused (409)."""
        gestures = (
            DocumentGestures.objects.filter(copied_from=data["key"])
            .select_related("document")
            .first()
        )
        if gestures is None:
            return None
        copy = gestures.document
        if (
            str(copy.duplicated_from_id) != str(document_id)
            or copy.creator_id != user.pk
        ):
            return not_applied(status.HTTP_409_CONFLICT, "key_mismatch")
        return Response({"id": str(copy.pk), "created": False})

    if data.get("author_email") or data.get("author_instance"):
        user, refusal = find_author(data.get("author_email"), data.get("author_instance"))
        if refusal:
            return not_applied(*refusal)
    else:
        user, refusal = find_owner(data)
        if refusal:
            return not_applied(*refusal)
    if (response := known(user)) is not None:
        return response
    source = models.Document.objects.filter(pk=document_id).first()
    # A document in the trash is no source: its copy would open it (MOV-21)
    if source is None or source.deleted_at or source.ancestors_deleted_at:
        return not_applied(status.HTTP_404_NOT_FOUND, "no_document")
    if not source.get_abilities(user)["duplicate"]:
        return not_applied(status.HTTP_403_FORBIDDEN, "forbidden")
    options = DocumentDuplicationSerializer(data={}, partial=True)
    options.is_valid(raise_exception=True)
    docs = DocumentViewSet()
    try:
        with transaction.atomic():
            # pylint: disable-next=protected-access
            copy, duplicates = docs._duplicate_document_structure(
                document_to_duplicate=source, serializer=options, user=user
            )
            if data.get("title"):
                copy.title = data["title"]
                copy.save(update_fields=["title", "updated_at"])
            DocumentGestures.objects.update_or_create(
                document=copy, defaults={"copied_from": data["key"]}
            )
    except IntegrityError:
        # Another delivery of the same copy won the key
        if (response := known(user)) is not None:
            return response
        raise
    # Outside the transaction, as Docs does: it calls the collaboration server
    # and deletes the copy if that fails
    # pylint: disable-next=protected-access
    docs._duplicate_documents_content(duplicates, user)
    return Response(
        {"id": str(copy.pk), "created": True}, status=status.HTTP_201_CREATED
    )


@admin_route(["PUT"])
def user_settings(request):
    """Apply the language and timezone of the Workplace settings to a user."""
    serializer = serializers.UserSettingsSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = email_changes.follow([serializer.validated_data])[0]
    user = models.User.objects.filter(email__iexact=data["email"]).first()
    if user is None:
        return Response({"applied": False}, status=status.HTTP_404_NOT_FOUND)
    updated_at = data.get("updated_at")
    # The date and the settings it guards are written together
    with transaction.atomic():
        workplace, _ = WorkplaceUser.objects.select_for_update().get_or_create(
            user=user
        )
        if updated_at and workplace.settings_at and updated_at < workplace.settings_at:
            return Response({"applied": False})
        if updated_at:
            workplace.settings_at = updated_at
            workplace.save(update_fields=["settings_at"])
        fields = []
        if data.get("language"):
            user.language = data["language"]
            fields.append("language")
        if data.get("timezone"):
            user.timezone = data["timezone"]
            fields.append("timezone")
        if fields:
            user.save(update_fields=fields)
    return Response({"applied": bool(fields), "fields": fields})


@admin_route(["GET"])
def admin_document(request, document_id):
    """A document with its owners, the people who reach it and its grants, in
    the trash too: the side service reads it to know who to write pointers to."""
    document = get_object_or_404(models.Document, pk=document_id)
    rows = models.DocumentAccess.objects.filter(
        document__path__in=document.get_self_and_ancestors_paths(),
        user__isnull=False,
    ).select_related("user", "user__twake_workplace")
    # A direct access that a grant also covers is not managed: it is a gesture
    managed_ids = set(
        ManagedAccess.objects.filter(access__in=rows, previous_role="").values_list(
            "access_id", flat=True
        )
    )
    owners, accessors = {}, {}
    for row in rows:
        if row.role == RoleChoices.OWNER:
            owners[row.user_id] = person_of(row.user)
        else:
            entry = accessors.setdefault(
                row.user_id, {**person_of(row.user), "managed": True}
            )
            # A person with a direct access on any level is not managed
            entry["managed"] = entry["managed"] and row.pk in managed_ids
    for user_id in owners:
        accessors.pop(user_id, None)
    tree = models.DocumentAccess.objects.filter(
        document__path__startswith=document.path, user__isnull=False
    ).select_related("user", "user__twake_workplace")
    parent = document.get_parent() if document.depth > 1 else None
    return Response(
        {
            "id": str(document.pk),
            "title": document.title or "",
            "parent_id": str(parent.pk) if parent else None,
            "root_id": str(document.get_root().pk),
            "deleted": document.ancestors_deleted_at is not None,
            "owners": list(owners.values()),
            "accessors": list(accessors.values()),
            "tree_accessors": list(
                {row.user_id: person_of(row.user) for row in tree}.values()
            ),
            "grants": serializers.GrantSerializer(
                Grant.objects.filter(document=document).order_by("created_at"),
                many=True,
            ).data,
        }
    )


@admin_route(["GET"])
def admin_grants(request):
    """The grants of a source, or all of them for the nightly pass."""
    queryset = Grant.objects.order_by("created_at", "id")
    for field in ("source_kind", "source_id"):
        if field in request.query_params:
            queryset = queryset.filter(**{field: request.query_params[field]})
    paginator = AdminPagination()
    page = paginator.paginate_queryset(queryset, request)
    return paginator.get_paginated_response(
        serializers.GrantSerializer(page, many=True).data
    )


@admin_route(["GET", "PATCH"])
def admin_grant(request, grant_id):
    """Read a grant, or update what the side service knows about it: the number
    of members."""
    instance = get_object_or_404(Grant, pk=grant_id)
    if request.method == "PATCH":
        if "member_count" in request.data:
            instance.member_count = request.data["member_count"]
            instance.save(update_fields=["member_count", "updated_at"])
    return Response(serializers.GrantSerializer(instance).data)


@admin_route(["POST"])
def admin_create_grant(request, document_id):
    """A shared drive grant, posed by the side service when the pointer of a
    document created there, or of a copy made there, enters a shared drive: with
    the proof of that creation, used up here, or the key of that copy. Without a
    drive, the proof is only used up: the pointer was created out of any."""
    document = document_or_404(document_id)
    stamp = serializers.GrantAsOfSerializer(data=request.data)
    stamp.is_valid(raise_exception=True)
    as_of = stamp.validated_data.get("as_of")
    # The proof, the move date and the grant are read and written under the
    # same lock
    with transaction.atomic():
        kept, _ = DocumentGestures.objects.select_for_update().get_or_create(
            document=document
        )
        if as_of and kept.moved_at and kept.moved_at >= as_of:
            return not_applied(status.HTTP_409_CONFLICT)
        proof, key = (stamp.validated_data.get(n) for n in ("creation_proof", "copy_key"))
        if proof and proof == kept.creation_proof:
            DocumentGestures.objects.filter(pk=kept.pk).update(creation_proof=None)
            if not created_by_owner(document):
                return not_applied(status.HTTP_403_FORBIDDEN, "no_proof")
            if not request.data.get("source_id"):
                return Response({"applied": True})
        elif not key or key != kept.copied_from:
            return not_applied(status.HTTP_403_FORBIDDEN, "no_proof")
        serializer, created = ensure_drive_grant(document, request.data)
    return Response(
        serializer.data,
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


def ensure_drive_grant(document, data):
    """Pose the grant of a shared drive on a document, or update it. Returns the
    serializer and whether the grant is new."""
    data = {**data, "source_kind": SourceKind.SHARED_DRIVE}
    existing = Grant.objects.filter(
        document=document,
        source_kind=SourceKind.SHARED_DRIVE,
        source_id=data.get("source_id"),
    ).first()
    serializer = serializers.GrantSerializer(
        existing, data=data, partial=bool(existing), context={"admin": True}
    )
    serializer.is_valid(raise_exception=True)
    if existing:
        save_changed_grant(serializer)
        return serializer, False
    serializer.save(document=document)
    return serializer, True


@admin_route(["DELETE"])
def admin_delete_grant(request, document_id, grant_id):
    """Remove a shared drive grant."""
    instance = get_object_or_404(Grant, pk=grant_id, document_id=document_id)
    delete_grant(instance)
    return Response(status=status.HTTP_204_NO_CONTENT)


def managed_invitation(invitation):
    """What the grants remember of an invitation they posed, None for another."""
    return ManagedInvitation.objects.filter(invitation=invitation).first()


class ManagedAccessesSync:
    """One pass of `managed_accesses`, see the view."""

    def __init__(self, document, wanted, notify=True):
        self.document = document
        self.wanted = wanted
        self.notify = notify
        self.sender = (
            document.creator
            or models.User.objects.filter(
                accesses__document=document, accesses__role=RoleChoices.OWNER
            ).first()
        )
        self.report = {
            "created": [],
            "updated": [],
            "removed": [],
            "invited": [],
            "unknown": [],
        }
        self.managed = {
            m.access.user.email.lower(): m
            for m in ManagedAccess.objects.filter(
                access__document=document, access__user__isnull=False
            ).select_related("access__user")
        }

    def run(self):
        """Apply the wanted roles, then take back what no grant wants anymore."""
        with by_the_app():
            return self.apply()

    def apply(self):
        for email, role in self.wanted.items():
            user = models.User.objects.filter(email__iexact=email).first()
            if user is None:
                self.invite(email, role)
            else:
                self.give(user, role)
        for email, entry in self.managed.items():
            if email not in self.wanted:
                self.take_back(email, entry)
        for entry in ManagedInvitation.objects.filter(
            invitation__document=self.document
        ).select_related("invitation"):
            if entry.invitation.email.lower() not in self.wanted:
                self.take_back_invitation(entry)
        return self.report

    def email_sharing(self, email, role, language):
        if self.sender and self.notify:
            self.document.send_invitation_email(email, role, self.sender, language)

    def invite(self, email, role):
        """No Docs account yet: an invitation, converted at the account creation."""
        self.report["unknown"].append(email)
        invitation, was_created = fresh_invitation(
            email, self.document, {"role": role}
        )
        if was_created:
            ManagedInvitation.objects.create(invitation=invitation)
            self.report["invited"].append(email)
            self.email_sharing(email, role, self.sender and self.sender.language)
        elif managed := managed_invitation(invitation):
            strongest = RoleChoices.max(role, managed.previous_role or role)
            if invitation.role != strongest:
                invitation.role = strongest
                invitation.save(update_fields=["role", "updated_at"])

    def give(self, user, role):
        """An access, or the strongest of the grant role and the direct one."""
        email = user.email.lower()
        access = models.DocumentAccess.objects.filter(
            document=self.document, user=user
        ).first()
        if access is None:
            # The invitation of the member becomes their access: a direct one
            # is the direct role to give back, one of a grant is no role at all
            invitation = models.Invitation.objects.filter(
                document=self.document, email__iexact=user.email
            ).first()
            previous = ""
            if invitation and not invitation.is_expired:
                managed = managed_invitation(invitation)
                previous = managed.previous_role if managed else invitation.role
            if invitation:
                invitation.delete()
            access = models.DocumentAccess.objects.create(
                document=self.document,
                user=user,
                role=RoleChoices.max(role, previous or role),
            )
            ManagedAccess.objects.create(access=access, previous_role=previous)
            if not previous:
                events.mark_access_managed(access)
            self.report["created"].append(email)
            if invitation is None:
                language = user.language or (self.sender and self.sender.language)
                self.email_sharing(
                    user.email, role, language or settings.LANGUAGE_CODE
                )
            return
        entry = self.managed.get(email)
        if entry is None:
            # A direct access: keep the strongest, remember the direct one
            entry = ManagedAccess.objects.create(
                access=access, previous_role=access.role
            )
        strongest = RoleChoices.max(role, entry.previous_role or role)
        if access.role != strongest:
            access.role = strongest
            access.save(update_fields=["role", "updated_at"])
            self.report["updated"].append(email)

    def take_back_invitation(self, entry):
        """No grant anymore: the direct role comes back, or the invitation goes."""
        invitation = entry.invitation
        if entry.previous_role:
            invitation.role = entry.previous_role
            invitation.save(update_fields=["role", "updated_at"])
            entry.delete()
        else:
            invitation.delete()

    def take_back(self, email, entry):
        """No grant anymore: the direct role comes back, or the access goes."""
        access = entry.access
        if entry.previous_role:
            if access.role != entry.previous_role:
                access.role = entry.previous_role
                access.save(update_fields=["role", "updated_at"])
                self.report["updated"].append(email)
            entry.delete()
        else:
            # The grant brings its people in step in one batch: the event says
            # so, and the side service does not do it again person by person
            access.by_grant = True
            access.delete()
            self.report["removed"].append(email)


@admin_route(["PUT"])
def managed_accesses(request, document_id):
    """
    Make the accesses of a document match what its grants give, person by person:
    the wanted role of each member, computed by the side service from every grant.

    - a member without access gets one, and the sharing email of Docs;
    - a member with a direct access keeps the strongest role, their direct role
      is kept aside and given back when the grants stop concerning them;
    - a managed access that no grant wants anymore goes back to the direct
      role, or is removed.
    """
    document = document_or_404(document_id)
    serializer = serializers.ManagedAccessesSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    wanted = {}
    for item in email_changes.follow(serializer.validated_data["accesses"]):
        email = item["email"].lower()
        wanted[email] = RoleChoices.max(wanted.get(email), item["role"])
    with transaction.atomic():
        report = ManagedAccessesSync(document, wanted).run()
    return Response(report)


def wanted_accesses(document):
    """The role each person gets from the grants of a document: the strongest
    of their grants, `reader` when they are read-only members of a drive. The
    owners are left out, they have the document anyway."""
    owners = {
        email.lower()
        for email in models.DocumentAccess.objects.filter(
            document__path__in=document.get_self_and_ancestors_paths(),
            role=RoleChoices.OWNER,
            user__isnull=False,
        ).values_list("user__email", flat=True)
    }
    members = list(
        GrantMember.objects.filter(
            grant__document=document, removed=False
        ).select_related("grant")
    )
    accounts = account_emails(members)
    wanted = {}
    for member in members:
        email = accounts.get(member.pk, member.email)
        # No account to give it to and no e-mail that may be invited
        if not email or email in owners:
            continue
        role = RoleChoices.READER if member.read_only else member.grant.role
        wanted[email] = RoleChoices.max(wanted.get(email), role)
    return wanted


def named_otherwise(user):
    """Give a person the accesses of the grants that name her by her sub or her
    instance under another e-mail: Docs converts only the invitations of her
    own e-mail."""
    fqdn = (
        WorkplaceUser.objects.filter(user=user)
        .values_list("workplace_fqdn", flat=True)
        .first()
    )
    match = Q(sub=user.sub) if user.sub else Q(pk__in=[])
    if fqdn:
        match |= Q(workplace_fqdn=fqdn)
    for document_id in (
        GrantMember.objects.filter(match, removed=False)
        .exclude(email=(user.email or "").lower())
        .values_list("grant__document_id", flat=True)
        .distinct()
    ):
        recompute_accesses(models.Document.objects.get(pk=document_id))


def account_emails(members):
    """The e-mail of the Docs account each member stands for, by member id, when
    it may not be their own. A member of a drive is recognised by their instance
    first: the one account on it, whatever e-mail the drive holds for them. Else,
    and for a member of a group no account has the e-mail of: the account of
    their sub, else the one account of their instance (astra B1). The sub of a
    group member is their LDAP uid, unique within their organisation only: a
    group names an account of its organisation, by sub or instance. Several
    active accounts name nobody: the member is invited. An empty e-mail names
    nobody to invite: the e-mail of the member of a drive is that of an account
    on another instance, and an e-mail never joins two instances."""
    emails = {member.email for member in members if member.email}
    known = set(
        models.User.objects.annotate(lowered=Lower("email"))
        .filter(lowered__in=emails)
        .values_list("lowered", flat=True)
    )
    others = [
        member
        for member in members
        if member.grant.source_kind == SourceKind.SHARED_DRIVE or member.email not in known
    ]
    if not others:
        return {}
    by_sub = defaultdict(list)
    for sub, email, org in models.User.objects.filter(
        is_active=True, sub__in={member.sub for member in others if member.sub}
    ).values_list("sub", "email", "twake_workplace__organization_id"):
        by_sub[sub].append((email, org))
    by_instance = defaultdict(list)
    # Hosts on both sides, written by normalize_instance
    for fqdn, email, org in WorkplaceUser.objects.filter(
        user__is_active=True,
        workplace_fqdn__in={m.workplace_fqdn for m in others if m.workplace_fqdn},
    ).values_list("workplace_fqdn", "user__email", "organization_id"):
        by_instance[fqdn].append((email, org))
    instances_of = defaultdict(set)
    for email, fqdn in (
        WorkplaceUser.objects.annotate(lowered=Lower("user__email"))
        .filter(lowered__in=emails)
        .exclude(workplace_fqdn="")
        .values_list("lowered", "workplace_fqdn")
    ):
        instances_of[email].add(fqdn)

    def one(candidates, org):
        found = [email for email, its_org in candidates if org is None or its_org == org]
        return found[0] if len(found) == 1 else None

    accounts = {}
    for member in others:
        grant = member.grant
        org = grant.organization_id if grant.source_kind == SourceKind.GROUP else None
        # A group grant posed before its organisation was kept names nobody
        if grant.source_kind == SourceKind.GROUP and not org:
            continue
        email = None
        if member.sub and org:
            email = one(by_sub.get(member.sub, []), org)
        if not email and member.workplace_fqdn:
            email = one(by_instance.get(member.workplace_fqdn, []), org)
        if email:
            accounts[member.pk] = email.lower()
        elif (
            grant.source_kind == SourceKind.SHARED_DRIVE
            and member.workplace_fqdn
            and instances_of.get(member.email, set()) - {member.workplace_fqdn}
        ):
            accounts[member.pk] = ""
    return accounts


def recompute_accesses(document, notify=True):
    """Bring the managed accesses of a document to what its grants give, and
    report what changed. `notify=False` poses them without the sharing email."""
    with transaction.atomic():
        # Two grants of a document are written by two requests: one at a time
        document = models.Document.objects.select_for_update().get(pk=document.pk)
        return ManagedAccessesSync(
            document, wanted_accesses(document), notify=notify
        ).run()


def count_members(grant):
    """Keep the count the modal shows on the line of the grant. A queryset
    update, so no `grant.updated` event comes back to the side service."""
    count = grant.members.filter(removed=False).count()
    Grant.objects.filter(pk=grant.pk).update(member_count=count)
    return count


def describe_changes(document, report, grant):
    """What a recompute did, in the form of the contract: the people whose access
    was posed or whose role changed, with their role, and the ones who lost it."""
    emails = {*report["created"], *report["updated"], *report["removed"]}
    users = {
        user.email.lower(): user
        for user in models.User.objects.annotate(lowered=Lower("email"))
        .filter(lowered__in=emails)
        .select_related("twake_workplace")
    }
    roles = dict(
        models.DocumentAccess.objects.filter(
            document=document, user__in=users.values()
        ).values_list("user_id", "role")
    )
    # The instance Docs knows, else the one the member came with
    fqdns = dict(
        grant.members.filter(email__in=emails).values_list("email", "workplace_fqdn")
    )

    def known(email):
        person = person_of(users[email])
        return {
            **person,
            "workplace_fqdn": person["workplace_fqdn"] or fqdns.get(email, ""),
        }

    return {
        "document_id": str(document.pk),
        "member_count": count_members(grant),
        "changed": [
            {**known(email), "role": roles.get(users[email].pk)}
            for email in dict.fromkeys([*report["created"], *report["updated"]])
            if email in users
        ],
        "removed": [known(email) for email in report["removed"] if email in users],
    }


def member_rows(grant, rows, item, adding=False):
    """The rows of a grant that stand for the member an item names. A member of a
    drive is recognised by their instance first, then by their e-mail: the drive
    holds the e-mail of the invitation, which may change. An e-mail never
    joins two instances: it is unique, so told on another instance it is the
    same person, who changed instance. A group names its members by e-mail."""
    email = (item.get("email") or "").lower()
    by_email = [row for row in rows if email and row.email == email]
    if grant.source_kind != SourceKind.SHARED_DRIVE:
        return by_email
    fqdn = normalize_instance(item.get("workplace_fqdn"))
    on_instance = [row for row in rows if fqdn and row.workplace_fqdn == fqdn]
    exact = [row for row in on_instance if row.email == email]
    if exact:
        return exact
    live = [row for row in on_instance if not row.removed]
    # Stack keeps one row per e-mail: an addition under another one is a second
    # row, so that the removal of either leaves the other
    if on_instance and not (adding and live):
        return live or on_instance
    without = [row for row in by_email if not row.workplace_fqdn]
    return without if fqdn else without or by_email


def exact_first(grant, rows, items):
    """The items of a full list, once each, those a row names exactly first: a
    member named otherwise must not take the row of another listed as before."""
    unique = {
        (
            (item.get("email") or "").lower(),
            normalize_instance(item.get("workplace_fqdn")),
        ): item
        for item in items
    }
    known = {(row.email, row.workplace_fqdn) for row in rows}
    return [item for key, item in sorted(unique.items(), key=lambda e: e[0] not in known)]


def write_member(grant, rows, item, at, removed):
    """Write one member of a grant, unless a later change or a later full list
    already decided about them. Returns the rows that stand for them."""
    email = (item.get("email") or "").lower()
    found = member_rows(grant, rows, item, adding=not removed)
    if removed and grant.source_kind == SourceKind.SHARED_DRIVE:
        # Stack tells the removal of each revoked e-mail: the row left under
        # another e-mail of the instance stays. An old row of that e-mail
        # without an instance goes too
        found += [
            row
            for row in rows
            if email and row.email == email and not row.workplace_fqdn and row not in found
        ]
    elif grant.source_kind == SourceKind.SHARED_DRIVE and all(
        row.removed and row.email != email and row.at <= at for row in found
    ):
        # Invited back under another name: a row of its own, that its removal finds
        found = []
    elif len(found) > 1:
        found = [max(found, key=lambda row: row.at)]
    values = {"at": at, "removed": removed}
    for field in ("sub", "workplace_fqdn"):
        # Given to several rows, an instance could make two of them the same
        if item.get(field) and (field == "sub" or len(found) < 2):
            values[field] = item[field]
    if not removed:
        values["read_only"] = item["read_only"]
    if email and len(found) == 1:
        values["email"] = email
    # The full list the grant last had knows every person: a change older than
    # it is stale, whether the person has a row or not; a row newer than the
    # list (a change made while the list was read) wins
    if not found:
        if grant.members_as_of and grant.members_as_of > at:
            return []
        values["email"] = email
        rows.append(GrantMember.objects.create(grant=grant, **values))
        return rows[-1:]
    for row in found:
        if max(row.at, grant.members_as_of or row.at) > at:
            continue
        for field, value in values.items():
            setattr(row, field, value)
        row.save(update_fields=list(values))
    return found


def leave_former_instances(grant, rows, written, at):
    """Stack keeps one row per e-mail of a drive: when it tells an e-mail on
    another instance, it tells no removal for the former one."""
    if grant.source_kind != SourceKind.SHARED_DRIVE:
        return
    for new in written:
        for row in rows:
            if (
                row.email == new.email != ""
                and row.pk != new.pk
                and not row.removed
                and max(row.at, grant.members_as_of or row.at) < at
            ):
                row.removed = True
                row.at = at
                row.save(update_fields=["removed", "at"])


@admin_route(["PUT"])
def grant_members(request, grant_id):
    """
    The complete list of the members of a grant, read at `as_of`.

    The members of the list are written. A member who is not in it and whose row
    is older than `as_of` is marked removed: a row newer than `as_of` is a change
    that happened while the list was being read, and it stays. A list older than
    the last one given is refused (409).
    """
    serializer = serializers.GrantMembersSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    as_of = serializer.validated_data["as_of"]
    with transaction.atomic():
        email_changes.hold()
        grant = get_object_or_404(
            Grant.objects.select_for_update().select_related("document"), pk=grant_id
        )
        if grant.members_as_of and as_of < grant.members_as_of:
            return Response(
                {"as_of": ["A more recent list of members was already given."]},
                status=status.HTTP_409_CONFLICT,
            )
        members = email_changes.follow(serializer.validated_data["members"])
        write_members(grant, members, as_of)
        report = recompute_accesses(grant.document)
        body = describe_changes(grant.document, report, grant)
    return Response({**body, "unknown": report["unknown"]})


def write_members(grant, members, as_of):
    """Write the complete list of the members of a grant, read at `as_of`. A
    member who is not in it and whose row is older is marked removed; a list
    older than the last one given changes nothing."""
    grant = Grant.objects.select_for_update().get(pk=grant.pk)
    if grant.members_as_of and as_of < grant.members_as_of:
        return
    rows = list(grant.members.all())
    listed = set()
    if grant.source_kind == SourceKind.SHARED_DRIVE:
        # A list read before the removal of an instance must not give it back
        # under an e-mail that removal left without a row of its own. A row left
        # under another e-mail keeps the instance
        gone = {row.workplace_fqdn for row in rows if row.removed and row.at > as_of}
        gone -= {row.workplace_fqdn for row in rows if not row.removed}
        members = [
            item
            for item in members
            if normalize_instance(item.get("workplace_fqdn")) not in gone - {""}
        ]
    for item in exact_first(grant, rows, members):
        others = [row for row in rows if row.pk not in listed]
        listed.update(
            row.pk for row in write_member(grant, others, item, as_of, removed=False)
        )
    for row in rows:
        if row.pk not in listed and not row.removed and row.at < as_of:
            row.removed = True
            row.at = as_of
            row.save(update_fields=["removed", "at"])
    Grant.objects.filter(pk=grant.pk).update(members_as_of=as_of)
    count_members(grant)


def lists_the_same(grant, members):
    """Whether writing this list would leave the members of the grant as they
    are: the same people, with the same read-only flag, e-mail, sub and instance."""
    rows = [row for row in grant.members.all() if not row.removed]
    items = exact_first(grant, rows, members)
    if len(rows) != len(items):
        return False
    for item in items:
        found = member_rows(grant, rows, item)
        if len(found) != 1:
            return False
        row = found[0]
        rows.remove(row)
        email = (item.get("email") or "").lower()
        fqdn = normalize_instance(item.get("workplace_fqdn"))
        if row.read_only != item["read_only"]:
            return False
        if (
            (email and row.email != email)
            or (item.get("sub") and row.sub != item["sub"])
            or (fqdn and row.workplace_fqdn != fqdn)
        ):
            return False
    return True


def put_source_members(request):
    """
    The complete list of the members of a group or a drive, read at `as_of`,
    for every grant of that source.

    A grant that already has a newer list is left. A grant whose members the
    list does not change only takes its date: no access to recompute and
    nothing to report, so that a drive of many documents costs one write per
    grant. The others are written as by `PUT /twake/grants/{id}/members/`.

    The grants are written by batches of `SOURCE_BATCH`, one transaction each:
    a changed list held the 146 documents of a drive for 3 s in one. A batch
    that fails leaves the ones before written; the list given again redoes the
    rest, the written ones only take the same date.

    An `owner` named apart from the members of a drive keeps, as her own, the
    access the list takes her off.
    """
    serializer = serializers.SourceMemberListSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    grant_ids = list(
        Grant.objects.filter(source_kind=data["source_kind"], source_id=data["source_id"])
        .order_by("document_id", "pk")
        .values_list("pk", flat=True)
    )
    owner = None
    if data["source_kind"] == SourceKind.SHARED_DRIVE and "owner" in data:
        owner = data["owner"]
    documents = []
    for start in range(0, len(grant_ids), SOURCE_BATCH):
        documents += write_source_batch(
            grant_ids[start : start + SOURCE_BATCH],
            data["members"],
            data["as_of"],
            owner,
        )
    return Response({"documents": documents})


SOURCE_BATCH = 50


def keep_as_her_own(member):
    """Make the access a drive gives its owner a direct one, before the list
    that took her off is applied to the accesses."""
    email = account_emails([member]).get(member.pk, member.email)
    if not email:
        return
    role = RoleChoices.READER if member.read_only else member.grant.role
    document_id = member.grant.document_id
    for entry in [
        *ManagedAccess.objects.filter(
            access__document_id=document_id, access__user__email__iexact=email
        ),
        *ManagedInvitation.objects.filter(
            invitation__document_id=document_id, invitation__email__iexact=email
        ),
    ]:
        entry.previous_role = RoleChoices.max(role, entry.previous_role)
        entry.save(update_fields=["previous_role"])


def write_source_batch(grant_ids, members, as_of, owner=None):
    """Give the complete list to a batch of grants, in one transaction."""
    documents = []
    with transaction.atomic():
        # Read by each batch: a change may be told between two of them
        email_changes.hold()
        members = email_changes.follow(members)
        owner = owner and email_changes.follow([owner])[0]
        for grant in (
            Grant.objects.select_for_update()
            .select_related("document")
            .filter(pk__in=grant_ids)
            # The documents are locked with their grants: in the same order by
            # every call, so two sources changed at once do not deadlock
            .order_by("document_id", "pk")
        ):
            if grant.members_as_of and as_of < grant.members_as_of:
                continue
            if grant.members_as_of and lists_the_same(grant, members):
                if as_of == grant.members_as_of:
                    # The same list again: a batch after this one failed. Its
                    # report went nowhere, so the people it touched are given
                    # again for their pointers
                    documents.append(report_again(grant, members, as_of))
                    continue
                Grant.objects.filter(pk=grant.pk).update(members_as_of=as_of)
                continue
            leaving = []
            if owner:
                # Named as a member is: by her instance, then by her e-mail
                found = member_rows(grant, list(grant.members.all()), owner)
                leaving = [row.pk for row in found if not row.removed]
            write_members(grant, members, as_of)
            for row in grant.members.filter(pk__in=leaving, removed=True):
                keep_as_her_own(row)
            report = recompute_accesses(grant.document)
            body = describe_changes(grant.document, report, grant)
            documents.append({**body, "unknown": report["unknown"]})
    return documents


def report_again(grant, members, as_of):
    """The report of a list already written at `as_of`: its members, and the
    rows it marked removed."""
    listed = {(item.get("email") or "").lower() for item in members} - {""}
    instances = {normalize_instance(item.get("workplace_fqdn")) for item in members} - {""}
    rows = list(
        grant.members.filter(
            Q(email__in=listed)
            | Q(workplace_fqdn__in=instances, removed=False)
            | Q(removed=True, at=as_of)
        ).select_related("grant")
    )
    # A member named by their instance or their sub has an account of another e-mail
    accounts = account_emails(rows)
    named = {row.pk: accounts.get(row.pk, row.email) for row in rows}
    created = [named[row.pk] for row in rows if not row.removed and named[row.pk]]
    gone = [named[row.pk] for row in rows if row.removed and named[row.pk]]
    report = {
        "created": created,
        "updated": [],
        # A row of a person the list still names may have gone, their instance changed
        "removed": [email for email in gone if email not in created],
    }
    return {**describe_changes(grant.document, report, grant), "unknown": []}


@admin_route(["POST"])
def recompute_grants(request):
    """
    The night pass: bring the managed accesses of a batch of documents with
    grants back to what their grants give, without the sharing e-mail. An
    unchanged list of members does not recompute, so an access removed outside
    the grants comes back here. Each document is its own transaction; `next`
    is the id to start the next batch after, null at the end.
    """
    serializer = serializers.RecomputeSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    after, limit = serializer.validated_data.get("after"), serializer.validated_data["limit"]
    documents = Grant.objects.order_by("document_id").values_list("document_id", flat=True).distinct()
    if after:
        documents = documents.filter(document_id__gt=after)
    batch = list(documents[:limit])
    restored = removed = 0
    for document in models.Document.objects.filter(pk__in=batch):
        report = recompute_accesses(document, notify=False)
        restored += len(report["created"]) + len(report["updated"])
        removed += len(report["removed"])
    return Response(
        {
            "documents": len(batch),
            "restored": restored,
            "removed": removed,
            "next": str(batch[-1]) if len(batch) == limit else None,
        }
    )


@admin_route(["POST", "PUT"])
def source_members(request):
    """People added to or removed from a group or a drive, on every grant of
    that source at once. Each row keeps its date, so that a change older than
    the one already applied does nothing. PUT gives the complete list instead."""
    if request.method == "PUT":
        return put_source_members(request)
    serializer = serializers.SourceMembersSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    documents = []
    with transaction.atomic():
        email_changes.hold()
        additions = email_changes.follow(data.get("add", []))
        added = {(item.get("email") or "").lower() for item in additions}
        # The former e-mail taken in the change that adds the new one is the row
        # the person is moving from, not the one they have now
        removals = [
            followed
            for item, followed in zip(
                data.get("remove", []), email_changes.follow(data.get("remove", []))
            )
            if followed.get("email") == (item.get("email") or "").lower()
            or followed.get("email") not in added
        ]
        for grant in (
            Grant.objects.select_for_update()
            .select_related("document")
            .filter(source_kind=data["source_kind"], source_id=data["source_id"])
            # The documents are locked with their grants: in the same order by
            # every call, so two sources changed at once do not deadlock
            .order_by("document_id", "pk")
        ):
            rows = list(grant.members.all())
            for item in additions:
                written = write_member(grant, rows, item, data["at"], removed=False)
                leave_former_instances(grant, rows, written, data["at"])
            for item in removals:
                write_member(grant, rows, item, data["at"], removed=True)
            report = recompute_accesses(grant.document)
            documents.append(describe_changes(grant.document, report, grant))
    return Response({"documents": documents})


def save_changed_grant(serializer):
    """Save a grant; when its role changed, so do the accesses it gives."""
    old_role = serializer.instance.role
    grant = serializer.save()
    if grant.role != old_role:
        recompute_accesses(grant.document)


def delete_grant(grant):
    """Remove a grant and its members, and take back the accesses it gave."""
    document = grant.document
    with transaction.atomic():
        grant.delete()
        recompute_accesses(document)
