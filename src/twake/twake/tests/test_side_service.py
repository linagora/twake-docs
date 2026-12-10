"""Whether the side service knows a group in an organization (RV-07)."""

import pytest
import requests
import responses

from twake import side_service

URL = "http://side-service.test"


@pytest.fixture(autouse=True)
def directory(settings):
    """The real lookup here, not the stand-in of the other tests."""
    settings.TWAKE_SIDE_SERVICE_URL = URL + "/"
    settings.TWAKE_SIDE_SERVICE_TOKEN = "side-token"


@responses.activate
@pytest.mark.parametrize("exists", [True, False])
def test_the_side_service_says_whether_the_group_lies_in_the_organization(exists):
    responses.get(
        f"{URL}/v1/organizations/acme/groups/rh/exists",
        json={"exists": exists},
        match=[
            responses.matchers.header_matcher({"Authorization": "Bearer side-token"})
        ],
    )
    assert side_service.group_exists("acme", "rh") is exists


@responses.activate
@pytest.mark.parametrize("ids", [("acme", "."), ("acme", ".."), ("..", "rh"), ("acme", "")])
def test_a_dot_segment_is_no_group_and_calls_nothing(ids):
    assert side_service.group_exists(*ids) is False
    assert len(responses.calls) == 0


@responses.activate
def test_an_id_cannot_leave_the_path_of_the_organization():
    responses.get(
        f"{URL}/v1/organizations/acme/groups/..%2F..%2Fbeta/exists",
        json={"exists": False},
    )
    assert side_service.group_exists("acme", "../../beta") is False


@responses.activate
@pytest.mark.parametrize(
    "answer",
    [
        {"status": 503, "json": {"code": "directory_unavailable"}},
        {"status": 401, "json": {"code": "unauthorized"}},
        # A route the side service does not have is no "no"
        {"status": 404, "json": {"exists": False}},
        {"status": 200, "body": "<html>ok</html>"},
        {"status": 200, "json": ["exists"]},
        {"status": 200, "json": {"exists": "yes"}},
        {"body": requests.ConnectionError("down")},
    ],
)
def test_anything_but_a_yes_or_a_no_is_no_answer(answer):
    responses.get(f"{URL}/v1/organizations/acme/groups/rh/exists", **answer)
    with pytest.raises(side_service.DirectoryUnavailable):
        side_service.group_exists("acme", "rh")


def test_no_side_service_configured_is_no_answer(settings):
    settings.TWAKE_SIDE_SERVICE_URL = ""
    with pytest.raises(side_service.DirectoryUnavailable):
        side_service.group_exists("acme", "rh")
