"""Authentication of the side service: the server-to-server token, alone or
acting on behalf of a user."""

import hmac
from urllib.parse import urlparse

from django.conf import settings
from django.db.models import Q

from rest_framework import status
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from core import models
from core.authentication import ServerToServerAuthentication

from . import email_changes

# The only route the side service calls on behalf of a person: it reads a
# document with the rights of that person
ON_BEHALF_ROUTES = {("GET", "documents-detail")}


def is_service_token(token):
    """Whether a token is one of the server-to-server tokens, compared in
    constant time."""
    given = token.encode()
    return any(
        hmac.compare_digest(given, known.encode())
        for known in settings.SERVER_TO_SERVER_API_TOKENS
    )


def instance_names(instance):
    """The lowercase names an instance (an URL or a host) is stored under, or
    the status and the reason of the refusal of an instance that is none."""
    host = urlparse(instance if "//" in (instance or "") else f"//{instance or ''}")
    if not instance or not host.hostname:
        return None, (status.HTTP_403_FORBIDDEN, "forbidden")
    # An instance with a port is kept with its port: "alice.example.net:4660"
    try:
        port = host.port
    except ValueError:
        # No retry would read it better: a bad request, not a 500
        return None, (status.HTTP_400_BAD_REQUEST, "invalid_instance")
    names = {host.hostname}
    if port:
        names.add(f"{host.hostname}:{port}")
    return names, None


def find_author(email, instance, check_email=True):
    """The active account of the person who did a gesture in Drive, found by
    their instance (an URL or a host) and confirmed by their email, which is not
    unique in Docs; a former email is read at the one they have now. The owner of the instance is not confirmed by her email: the
    instance names her, and the email of the instance may differ from the one of
    the SSO. Returns the account, or the status and the reason of the
    refusal: 404 no_user when no active account is on that instance, 403
    forbidden when the author is ambiguous or not who the email says."""
    names, refusal = instance_names(instance)
    if refusal:
        return None, refusal
    fqdn = Q()
    for name in names:
        fqdn |= Q(twake_workplace__workplace_fqdn=name)
    accounts = list(models.User.objects.filter(fqdn, is_active=True)[:2])
    if not accounts:
        return None, (status.HTTP_404_NOT_FOUND, "no_user")
    if check_email and email:
        email = email_changes.follow([{"email": email}])[0]["email"]
    other = (email or "").lower() != (accounts[0].email or "").lower()
    if len(accounts) > 1 or (check_email and other):
        return None, (status.HTTP_403_FORBIDDEN, "forbidden")
    return accounts[0], None


class TwakeServerToServerAuthentication(ServerToServerAuthentication):
    """The server-to-server authentication of Docs, with a constant-time
    comparison of the token."""

    def authenticate(self, request):
        auth = request.headers.get(self.AUTH_HEADER, "").split(" ")
        if len(auth) != 2 or auth[0] != self.TOKEN_TYPE:
            raise AuthenticationFailed("Invalid authorization header.")
        if not is_service_token(auth[1]):
            raise AuthenticationFailed("Invalid server-to-server token.")


class OnBehalfAuthentication(BaseAuthentication):
    """
    A server-to-server token plus an `X-User-Instance` or `X-User-Sub` header:
    the request runs with the rights of that user, through the permissions Docs
    already has, on the routes of `ON_BEHALF_ROUTES` only. The instance comes
    first: the stack names a person by an id of her instance that Docs does not
    know. `X-User-Email`, the email of that instance, is not compared.

    Without the headers the class steps aside, so the session authentication of
    Docs applies as before.
    """

    def authenticate(self, request):
        sub = request.headers.get("X-User-Sub")
        instance = request.headers.get("X-User-Instance")
        auth = request.headers.get("Authorization", "").split(" ")
        if not (sub or instance) or len(auth) != 2 or auth[0] != "Bearer":
            return None
        if not is_service_token(auth[1]):
            raise AuthenticationFailed("Invalid server-to-server token.")
        match = request.resolver_match
        if (request.method, match and match.url_name) not in ON_BEHALF_ROUTES:
            raise AuthenticationFailed("Not available on behalf of a user.")
        if instance:
            user, refusal = find_author(None, instance, check_email=False)
            if refusal:
                raise AuthenticationFailed("Unknown user.")
            return user, None
        try:
            return models.User.objects.get(sub=sub, is_active=True), None
        except models.User.DoesNotExist as err:
            raise AuthenticationFailed("Unknown user.") from err

    def authenticate_header(self, request):
        return "Bearer realm='twake'"
