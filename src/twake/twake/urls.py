"""URLs of the Twake image: the upstream ones plus the twake routes."""

import re

from django.conf import settings
from django.urls import path, re_path

from impress.urls import urlpatterns as impress_urlpatterns

from . import oidc, views

API = f"api/{settings.API_VERSION}/twake/"

urlpatterns = [
    # Front of Docs, session of the user
    path(f"{API}session/", views.session, name="twake-session"),
    path(f"{API}documents/", views.create_document, name="twake-create-document"),
    path(
        f"{API}documents/<uuid:document_id>/accesses/",
        views.share_by_email,
        name="twake-share-by-email",
    ),
    path(
        f"{API}documents/<uuid:document_id>/accesses/managed/",
        views.managed_access_ids,
        name="twake-managed-access-ids",
    ),
    path(
        f"{API}documents/<uuid:document_id>/grants/",
        views.grants,
        name="twake-grants",
    ),
    path(
        f"{API}documents/<uuid:document_id>/grants/<uuid:grant_id>/",
        views.grant,
        name="twake-grant",
    ),
    # Side service, server-to-server token, not exposed by the front proxy
    path("twake/users/", views.ensure_user, name="twake-admin-users"),
    path("twake/users/settings/", views.user_settings, name="twake-admin-settings"),
    path("twake/users/email/", views.email_change, name="twake-admin-email"),
    path("twake/entry-points/", views.entry_points, name="twake-admin-entry-points"),
    path(
        "twake/documents/<uuid:document_id>/",
        views.admin_document,
        name="twake-admin-document",
    ),
    path(
        "twake/documents/<uuid:document_id>/gestures/apply/",
        views.apply_gesture,
        name="twake-admin-apply-gesture",
    ),
    path(
        "twake/documents/<uuid:document_id>/copies/",
        views.copy_document,
        name="twake-admin-copy-document",
    ),
    path(
        "twake/documents/<uuid:document_id>/managed-accesses/",
        views.managed_accesses,
        name="twake-admin-managed-accesses",
    ),
    path(
        "twake/documents/<uuid:document_id>/grants/",
        views.admin_create_grant,
        name="twake-admin-create-grant",
    ),
    path(
        "twake/documents/<uuid:document_id>/grants/<uuid:grant_id>/",
        views.admin_delete_grant,
        name="twake-admin-delete-grant",
    ),
    path("twake/grants/", views.admin_grants, name="twake-admin-grants"),
    path("twake/grants/members/", views.source_members, name="twake-admin-members"),
    path("twake/grants/recompute/", views.recompute_grants, name="twake-admin-recompute"),
    path(
        "twake/grants/<uuid:grant_id>/members/",
        views.grant_members,
        name="twake-admin-grant-members",
    ),
    path("twake/grants/<uuid:grant_id>/", views.admin_grant, name="twake-admin-grant"),
    # Before the routes of Docs: its user search reaches every organisation.
    # Every form its router takes: with or without the slash, with a format
    re_path(
        rf"^api/{re.escape(settings.API_VERSION)}/users(?:\.[a-z0-9]+)?/?$",
        views.no_user_search,
        name="twake-no-user-search",
    ),
    # Before the logout of Docs, which keeps the session until a callback the
    # SSO never sends
    path(f"api/{settings.API_VERSION}/logout/", oidc.logout, name="oidc_logout_custom"),
    *impress_urlpatterns,
]
