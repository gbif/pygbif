"""Error reporting for publisher-supplied name usage records."""

from http import HTTPStatus
from unittest.mock import patch

import pytest
from requests import HTTPError, Response, Session

from pygbif import species


def reply(status):
    def send(request, **kwargs):
        response = Response()
        response.status_code = status
        response.reason = HTTPStatus(status).phrase
        response.request = request
        response.url = request.url
        response.headers["Content-Type"] = "application/json"
        response._content = b'{"scientificName": "Example species"}'
        return response

    return send


def test_missing_verbatim_record_explains_source_and_preserves_http_error():
    with patch.object(Session, "send", side_effect=reply(404)) as send:
        with pytest.raises(HTTPError, match="source checklist") as error:
            species.name_usage(key=123, data="verbatim")

    assert isinstance(error.value, species.VerbatimNotFoundError)
    assert "123" in str(error.value)
    assert error.value.response.status_code == 404
    assert error.value.request is error.value.response.request
    assert error.value.request.path_url.startswith("/v1/species/123/verbatim?")
    assert error.value.__cause__.response is error.value.response
    send.assert_called_once()


@pytest.mark.parametrize(
    ("data", "status"), [("name", 404), ("verbatim", 429), ("verbatim", 500)]
)
def test_other_http_errors_are_not_reclassified(data, status):
    with patch.object(Session, "send", side_effect=reply(status)):
        with pytest.raises(HTTPError) as error:
            species.name_usage(key=123, data=data)

    assert type(error.value) is HTTPError
    assert error.value.response.status_code == status


def test_available_verbatim_record_is_returned_unchanged():
    with patch.object(Session, "send", side_effect=reply(200)) as send:
        assert species.name_usage(key=123, data="verbatim") == {
            "scientificName": "Example species"
        }
    send.assert_called_once()
