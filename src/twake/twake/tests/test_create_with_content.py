"""A document created with a markdown content, as the CREATE intent of Chat
asks for it."""

from unittest import mock

import pytest

from core import models
from core.choices import RoleChoices
from core.services import mime_types
from core.services.converter_services import (
    ConversionError,
    ServiceUnavailableError,
)
from core.services.yhub_services import YHubError

pytestmark = pytest.mark.django_db
URL = "/api/v1.0/twake/documents/"
UPDATE = b"yjs update"


@pytest.fixture(name="converter")
def converter_fixture():
    with mock.patch("twake.views.Converter") as converter:
        converter.return_value.convert.return_value = UPDATE
        yield converter.return_value


@pytest.fixture(name="yhub")
def yhub_fixture():
    with mock.patch("twake.views.YHubService") as yhub:
        yield yhub


def test_the_content_is_converted_and_seeds_the_document(
    session_client, alice, converter, yhub
):
    response = session_client.post(
        URL, {"title": "Notes", "content": "# Notes\n\nHello"}, format="json"
    )

    assert response.status_code == 201, response.content
    document = models.Document.objects.get(pk=response.json()["id"])
    assert document.title == "Notes"
    assert document.accesses.get(user=alice).role == RoleChoices.OWNER
    converter.convert.assert_called_once_with(
        "# Notes\n\nHello", mime_types.MARKDOWN, mime_types.YJS
    )
    yhub.assert_called_once_with(user=alice)
    yhub.return_value.create_ydoc.assert_called_once_with(document, UPDATE)


def test_without_content_nothing_is_converted(session_client, converter, yhub):
    response = session_client.post(URL, {"title": "Empty"}, format="json")

    assert response.status_code == 201
    converter.convert.assert_not_called()
    yhub.assert_not_called()


def test_a_content_that_does_not_convert_creates_nothing(
    session_client, converter, yhub
):
    converter.convert.side_effect = ConversionError("bad")

    response = session_client.post(
        URL, {"title": "Bad", "content": "x"}, format="json"
    )

    assert response.status_code == 422
    assert response.json() == {"content": ["Could not convert content"]}
    assert not models.Document.objects.filter(title="Bad").exists()
    yhub.assert_not_called()


def test_a_converter_out_of_reach_is_a_bad_gateway(session_client, converter, yhub):
    converter.convert.side_effect = ServiceUnavailableError("down")

    response = session_client.post(
        URL, {"title": "Later", "content": "x"}, format="json"
    )

    assert response.status_code == 502
    assert not models.Document.objects.filter(title="Later").exists()


def test_a_content_the_collaboration_server_refuses_creates_nothing(
    session_client, converter, yhub
):
    yhub.return_value.create_ydoc.side_effect = YHubError("down")

    response = session_client.post(
        URL, {"title": "Lost", "content": "x"}, format="json"
    )

    assert response.status_code == 502
    assert not models.Document.objects.filter(title="Lost").exists()


def test_a_content_too_long_is_refused(session_client, converter):
    response = session_client.post(
        URL, {"title": "Long", "content": "x" * 100_001}, format="json"
    )

    assert response.status_code == 400
    assert "content" in response.json()
    converter.convert.assert_not_called()
