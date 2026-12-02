"""Request-scoped pieces the signal receivers cannot see."""

import codecs
import io
import json
import uuid

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse, QueryDict
from django.http.multipartparser import MultiPartParser, MultiPartParserError

from rest_framework import exceptions
from rest_framework.authentication import SessionAuthentication

from core import models
from core.choices import RoleChoices

from . import events, views
from .models import Grant


class ActorMiddleware:
    """Remembers the request, so the receivers know who acts."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        events.set_request(request)
        try:
            return self.get_response(request)
        finally:
            events.set_request(None)


def moved_document_id(request):
    """The id of the document `POST /documents/{id}/move/` moved, as the route
    resolved it: every form of id it takes (case, braces, no dashes, urn)."""
    match = request.resolver_match
    if match is None or match.url_name != "documents-move":
        return None
    try:
        return uuid.UUID(str(match.kwargs["pk"]))
    except KeyError, ValueError:
        return None


class DocumentMovedMiddleware:
    """
    A move rewrites the paths in SQL and emits no signal: the event is written
    when `POST /documents/{id}/move/` has answered 200.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        document_id = moved_document_id(request)
        if request.method == "POST" and document_id and response.status_code == 200:
            document = models.Document.objects.filter(pk=document_id).first()
            if document is not None:
                events.emit_document(events.DOCUMENT_MOVED, document)
                # The move wiped the direct accesses of the document, the ones
                # the grants posed with them: given back, without a second email
                if Grant.objects.filter(document=document).exists():
                    views.recompute_accesses(document, notify=False)
        return response


class LeaveHeldByGrantMiddleware:
    """
    Leaving a document a grant gives, or deleting an access to it, is refused:
    the next recompute of the grant would give it back (MBR-11, MBR-12). When
    the person also has a direct role, only that role goes (RV-01).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        user = getattr(request, "user", None)
        if match is None or user is None or not user.is_authenticated:
            return None
        if names_no_id(view_kwargs):
            return None
        if request.method == "POST" and match.url_name == "documents-leave":
            accesses = models.DocumentAccess.objects.filter(
                document_id=view_kwargs.get("pk"), user=user
            ).select_related("document", "twake_managed", "user")
        elif request.method == "DELETE" and match.url_name == "document_accesses-detail":
            # Removing the line of another, held by a grant too, is the same
            # (RV-01): her direct role goes, the grant's stays
            accesses = [
                access
                for access in models.DocumentAccess.objects.filter(
                    pk=view_kwargs.get("pk"),
                    document_id=view_kwargs.get("resource_id"),
                    user__isnull=False,
                ).select_related("document", "twake_managed", "user")
                if access.user_id == user.id or access.get_abilities(user)["destroy"]
            ]
        else:
            return None
        held = []
        for access in accesses:
            managed = getattr(access, "twake_managed", None)
            from_grants = views.wanted_accesses(access.document).get(
                access.user.email.lower()
            )
            if managed is not None and from_grants is not None:
                held.append((access, managed, from_grants))
        if not held:
            return None
        # Answered before the view: the CSRF check of DRF is done here
        try:
            SessionAuthentication().enforce_csrf(request)
        except exceptions.PermissionDenied as error:
            return JsonResponse({"detail": str(error.detail)}, status=403)
        if any(not managed.previous_role for _, managed, _ in held):
            names = sorted(
                {
                    grant.name or grant.source_id
                    for grant in Grant.objects.filter(
                        document__in=[access.document for access, _, _ in held],
                        members__email__in=[
                            access.user.email.lower() for access, _, _ in held
                        ],
                        members__removed=False,
                    )
                }
            )
            return JsonResponse(
                {"code": "held_by_grant", "grants": names}, status=403
            )
        with transaction.atomic():
            for access, managed, from_grants in held:
                managed.previous_role = ""
                managed.save(update_fields=["previous_role"])
                access.role = from_grants
                access.save(update_fields=["role", "updated_at"])
        return HttpResponse(status=204)


class RoleHeldByGrantMiddleware:
    """
    A role set by hand on an access a grant also gives is the direct role: the
    access keeps the strongest of it and the grant's, and the direct role alone
    comes back when the grant goes (INH-01), as for a person shared again. The
    route of Docs checks the rights and writes the role first.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def process_view(self, request, view_func, view_args, view_kwargs):
        """Her own role, an access of her own or the move of a page, when her
        rights come from a grant: refused, her access follows the grant
        (Crash--, 01/12)."""
        match = request.resolver_match
        user = getattr(request, "user", None)
        if match is None or user is None or not user.is_authenticated:
            return None
        if names_no_id(view_kwargs):
            return None
        if request.method == "PATCH" and match.url_name == "document_accesses-detail":
            own = models.DocumentAccess.objects.filter(
                pk=view_kwargs.get("pk"),
                document_id=view_kwargs.get("resource_id"),
                user=user,
            ).exists()
        elif request.method == "POST" and match.url_name == "document_accesses-list":
            own = views.id_of(body_field(request, "user_id")) == user.pk
        elif request.method == "POST" and match.url_name == "documents-move":
            # Out of the tree the grant holds, the page would stay hers without
            # the grant (review v11); within it, she tidies the drive
            own = True
        else:
            return None
        document = models.Document.objects.filter(
            pk=view_kwargs.get("resource_id") or view_kwargs.get("pk")
        ).first()
        if not own or document is None or not views.own_role_from_grant(user, document):
            return None
        if match.url_name == "documents-move" and views.stays_under_grant(
            user,
            document,
            body_field(request, "target_document_id"),
            body_field(request, "position") or "last-child",
        ):
            return None
        return JsonResponse({"code": "own_role_from_grant"}, status=403)

    def __call__(self, request):
        # The role asked, read before Docs writes it: a recompute in between
        # would put the role of the grant in its place
        asked = None
        if request.method == "PATCH" and "/accesses/" in request.path:
            asked = body_field(request, "role")
        response = self.get_response(request)
        match = request.resolver_match
        if (
            asked in RoleChoices.values
            and match is not None
            and match.url_name == "document_accesses-detail"
            and response.status_code == 200
        ):
            hold_direct_role(
                match.kwargs.get("pk"), match.kwargs.get("resource_id"), asked
            )
        return response


def names_no_id(view_kwargs):
    """Whether an id of the route is none: the view answers it."""
    return any(
        views.id_of(view_kwargs[name]) is None
        for name in ("pk", "resource_id")
        if name in view_kwargs
    )


def body_field(request, name):
    """A field of the body, in JSON or as a form, read before the view: Django
    keeps the body, which the view reads again. In the charset of the request,
    as the parsers of DRF read it."""
    raw = request.body
    try:
        if request.content_type == "application/json":
            # The reader of DRF: it takes charsets bytes.decode() refuses
            reader = codecs.getreader(request.encoding or settings.DEFAULT_CHARSET)
            data = json.load(reader(io.BytesIO(raw)))
        elif request.content_type == "multipart/form-data":
            data, _ = MultiPartParser(
                request.META, io.BytesIO(raw), request.upload_handlers, request.encoding
            ).parse()
        elif request.content_type == "application/x-www-form-urlencoded":
            data = QueryDict(raw, encoding=request.encoding)
        else:
            return None
        return data.get(name) if hasattr(data, "get") else None
    except (ValueError, TypeError, LookupError, AttributeError, MultiPartParserError):
        return None


def hold_direct_role(access_id, document_id, role):
    with transaction.atomic():
        access = (
            models.DocumentAccess.objects.select_for_update(of=("self",))
            .filter(pk=access_id, document_id=document_id, user__isnull=False)
            .select_related("document", "twake_managed", "user")
            .first()
        )
        managed = getattr(access, "twake_managed", None) if access else None
        if managed is None:
            return
        from_grants = views.wanted_accesses(access.document).get(
            access.user.email.lower()
        )
        # An owner, or a person no grant gives the document anymore: the access
        # is direct from now on, as share_by_email makes it (review A1)
        if role == RoleChoices.OWNER or from_grants is None:
            managed.delete()
            access.role = role
        else:
            managed.previous_role = role
            managed.save(update_fields=["previous_role"])
            access.role = RoleChoices.max(from_grants, role)
        # Saved with the same role too: its event says it is direct now
        access.save(update_fields=["role", "updated_at"])
