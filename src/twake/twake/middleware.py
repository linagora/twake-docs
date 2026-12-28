"""Request-scoped pieces the signal receivers cannot see."""

import uuid

from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse

from rest_framework import exceptions
from rest_framework.authentication import SessionAuthentication

from core import models
from core.choices import RoleChoices

from . import events, views
from .models import DocumentGestures, Grant, workplace_fqdn_of
from .rules import OwnRoleFromGrant, by_the_app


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
                DocumentGestures.objects.filter(document=document).update(creation_proof=None)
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
                        Q(
                            members__email__in=[
                                access.user.email.lower() for access, _, _ in held
                            ]
                        )
                        | Q(
                            members__workplace_fqdn__in=list(
                                filter(
                                    None,
                                    (
                                        workplace_fqdn_of(access.user_id)
                                        for access, _, _ in held
                                    ),
                                )
                            )
                        ),
                        document__in=[access.document for access, _, _ in held],
                        members__removed=False,
                    )
                }
            )
            return JsonResponse(
                {"code": "held_by_grant", "grants": names}, status=403
            )
        with transaction.atomic(), by_the_app():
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
        """Reads the role asked for an access before Docs writes it: a recompute
        in between would put the role of the grant in its place. And refuses the
        move of a page by a person whose rights come from a grant, out of the
        tree the grant holds: the page would stay hers without the grant (review
        v11); within it, she tidies the drive. Her own accesses are refused as
        they are saved (rules.own_access_saving)."""
        match = request.resolver_match
        user = getattr(request, "user", None)
        if match is None or user is None or not user.is_authenticated:
            return None
        if names_no_id(view_kwargs):
            return None
        if match.url_name == "document_accesses-detail" and request.method in ("PUT", "PATCH"):
            # Her own line is named by the route: refused before Docs answers
            # otherwise for the role she asks
            access = models.DocumentAccess.objects.filter(
                pk=view_kwargs.get("pk"), document_id=view_kwargs.get("resource_id"), user=user
            ).select_related("document").first()
            if access is not None and views.own_role_from_grant(user, access.document):
                return JsonResponse({"code": "own_role_from_grant"}, status=403)
            request.twake_role_asked = data_of(request, view_func).get("role")
            return None
        if match.url_name != "documents-move" or request.method != "POST":
            return None
        document = models.Document.objects.filter(pk=view_kwargs.get("pk")).first()
        if document is None or not views.own_role_from_grant(user, document):
            return None
        data = data_of(request, view_func)
        if views.stays_under_grant(
            user,
            document,
            data.get("target_document_id"),
            data.get("position") or "last-child",
        ):
            return None
        return JsonResponse({"code": "own_role_from_grant"}, status=403)

    def process_exception(self, request, exception):
        """A view of DRF answers it itself; the admin of Django does not."""
        if isinstance(exception, OwnRoleFromGrant):
            return JsonResponse({"code": "own_role_from_grant"}, status=403)
        return None

    def __call__(self, request):
        response = self.get_response(request)
        asked =getattr(request, "twake_role_asked", None)
        if asked in RoleChoices.values and response.status_code == 200:
            kwargs = request.resolver_match.kwargs
            hold_direct_role(kwargs.get("pk"), kwargs.get("resource_id"), asked)
        return response


def names_no_id(view_kwargs):
    """Whether an id of the route is none: the view answers it."""
    return any(
        views.id_of(view_kwargs[name]) is None
        for name in ("pk", "resource_id")
        if name in view_kwargs
    )


def data_of(request, view_func):
    """The body as the view of Docs reads it, by its own parsers; empty when it
    cannot read it. The body is loaded first: Django keeps it for the view."""
    request.body  # noqa: B018  # pylint: disable=pointless-statement
    view = view_func.cls(**view_func.initkwargs)
    view.action_map = view_func.actions
    view.request, view.args, view.kwargs = request, (), request.resolver_match.kwargs
    try:
        data = view.initialize_request(request).data
    except Exception:  # noqa: BLE001  # pylint: disable=broad-except
        # The view fails on it the same way, and answers
        return {}
    return data if hasattr(data, "get") else {}


def hold_direct_role(access_id, document_id, role):
    with transaction.atomic(), by_the_app():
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
            strongest = RoleChoices.max(from_grants, role)
            if managed.previous_role == role and access.role == strongest:
                # Held already, when the role was saved
                return
            managed.previous_role = role
            managed.save(update_fields=["previous_role"])
            access.role = strongest
        # Saved with the same role too: its event says it is direct now
        access.save(update_fields=["role", "updated_at"])
