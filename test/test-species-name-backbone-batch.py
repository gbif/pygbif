"""Tests for matching lists of names and taxon identifiers."""

from unittest.mock import patch

import pytest
import requests

from pygbif import species
from pygbif.gbifutils import NoResultException


@pytest.fixture
def post():
    with patch("requests.post") as post:
        post.return_value.headers = {"content-type": "application/json"}
        yield post


def test_name_backbone_batch(post):
    query = {"scientificNameID": "ipni:2006-1", "strict": True}
    names = ["Helianthus annuus", query, "Helianthus annuus"]
    sunflower = {"usage": {"key": "3K5TS"}}
    matches = [sunflower, {"usage": {"key": "C6YH2"}}, sunflower]
    post.return_value.json.return_value = matches

    assert species.name_backbone_batch(names, timeout=15) == matches
    post.assert_called_once()
    args, kwargs = post.call_args
    assert args == ("https://api.gbif.org/v2/species/match",)
    assert kwargs["json"] == [
        {"scientificName": "Helianthus annuus"},
        {"scientificNameID": "ipni:2006-1", "strict": True},
        {"scientificName": "Helianthus annuus"},
    ]
    assert kwargs["params"] == {"checklistKey": "7ddf754f-d193-4cc9-b351-99906754a03b"}
    assert kwargs["timeout"] == 15
    assert names == ["Helianthus annuus", query, "Helianthus annuus"]


def test_name_backbone_batch_multiple_requests(post):
    queries = ({"usageKey": str(i)} for i in range(1001))
    matches = [{"usage": {"key": str(i)}} for i in range(1000)]
    unmatched = {"diagnostics": {"matchType": "NONE"}}
    post.return_value.json.side_effect = [matches, [unmatched]]

    result = species.name_backbone_batch(queries, checklistKey=None)
    assert result == matches + [unmatched]
    assert [len(call.kwargs["json"]) for call in post.call_args_list] == [1000, 1]
    assert post.call_args_list[1].kwargs["json"] == [{"usageKey": "1000"}]
    assert all(not call.kwargs["params"] for call in post.call_args_list)


def test_name_backbone_batch_single_name(post):
    post.return_value.json.return_value = [{"usage": {"key": "1427067"}}]
    key = "d7dddbf4-2cf0-4f39-9b2a-bb099caae36c"
    matches = species.name_backbone_batch("Calopteryx splendens", checklistKey=key)
    assert matches == [{"usage": {"key": "1427067"}}]
    assert post.call_args.kwargs["params"] == {"checklistKey": key}
    assert post.call_args.kwargs["json"] == [{"scientificName": "Calopteryx splendens"}]


def test_name_backbone_batch_empty_or_invalid(post):
    assert species.name_backbone_batch([]) == []
    with pytest.raises(TypeError, match="string or dictionary"):
        species.name_backbone_batch(["Junco hyemalis", None])
    post.assert_not_called()


def test_name_backbone_batch_incomplete_response(post):
    post.return_value.json.return_value = [{"usage": {"key": "3K5TS"}}]
    with pytest.raises(NoResultException, match="expected 2"):
        species.name_backbone_batch(["Helianthus annuus", "Junco hyemalis"])


def test_name_backbone_batch_http_error(post):
    post.return_value.raise_for_status.side_effect = requests.HTTPError("unavailable")
    with pytest.raises(requests.HTTPError, match="unavailable"):
        species.name_backbone_batch({"scientificNameID": "ipni:2006-1"})
