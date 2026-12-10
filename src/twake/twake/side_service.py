"""The groups of an organization, as the side service reads them in ldap-rest."""

from urllib.parse import quote

from django.conf import settings

import requests


class DirectoryUnavailable(Exception):
    """The side service gave no answer: neither yes nor no."""


def group_exists(organization_id, external_id):
    """Whether the group lies in the organization. Only the side service holds
    the key of ldap-rest; any answer but its yes or no is no answer."""
    base = settings.TWAKE_SIDE_SERVICE_URL.rstrip("/")
    if not base:
        raise DirectoryUnavailable("TWAKE_SIDE_SERVICE_URL is not set")
    # requests drops a "." or ".." segment: the URL would name another route
    if {organization_id, external_id} & {"", ".", ".."}:
        return False
    url = (
        f"{base}/v1/organizations/{quote(organization_id, safe='')}"
        f"/groups/{quote(external_id, safe='')}/exists"
    )
    try:
        response = requests.get(
            url,
            headers={"Authorization": f"Bearer {settings.TWAKE_SIDE_SERVICE_TOKEN}"},
            timeout=10,
        )
        exists = response.json().get("exists") if response.status_code == 200 else None
    except (requests.RequestException, ValueError, AttributeError) as error:
        raise DirectoryUnavailable(str(error)) from error
    if not isinstance(exists, bool):
        raise DirectoryUnavailable(f"GET {url}: {response.status_code}")
    return exists
