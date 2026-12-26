"""Requests to the GBIF v2 taxon API, with no live service dependency."""

from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from pygbif import taxon

COL = "7ddf754f-d193-4cc9-b351-99906754a03b"
GBIF = "d7dddbf4-2cf0-4f39-9b2a-bb099caae36c"


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def send(self, request, **kwargs):
        url = urlsplit(request.url)
        assert request.method == "GET"
        assert url.netloc == "api.gbif.org"
        assert "pygbif/" in request.headers["user-agent"]
        seen.append((url.path, parse_qs(url.query), kwargs.get("timeout")))
        response = requests.Response()
        response.status_code = 200
        response.headers["content-type"] = "application/json"
        response._content = b'{"taxonID": "5WRC3"}'
        return response

    monkeypatch.setattr(requests.Session, "send", send)
    return seen


@pytest.mark.parametrize(
    "method,args,path",
    [
        (taxon.checklists, (), "checklist"),
        (taxon.checklist, (COL,), "checklist/" + COL),
        (taxon.metrics, (COL,), "checklist/" + COL + "/metrics"),
        (taxon.get, (COL, "5WRC3"), COL + "/5WRC3"),
        (taxon.get, (GBIF, 5232437), GBIF + "/5232437"),
        (taxon.info, (COL, "5WRC3"), COL + "/5WRC3/info"),
        (taxon.breakdown, (COL, "9H6K5"), COL + "/9H6K5/breakdown"),
        (taxon.classification, (COL, "5WRC3"), "tree/" + COL + "/5WRC3"),
    ],
)
def test_taxon_endpoints(calls, method, args, path):
    assert method(*args, timeout=8) == {"taxonID": "5WRC3"}
    assert calls == [("/v2/taxon/" + path, {}, 8)]


def test_tree_paging(calls):
    taxon.roots(COL, limit=3, offset=0)
    taxon.children(COL, "5WRC3", limit=3, offset=0)
    query = {"limit": ["3"], "offset": ["0"]}
    assert calls == [
        ("/v2/taxon/tree/" + COL, query, None),
        ("/v2/taxon/tree/" + COL + "/5WRC3/children", query, None),
    ]


def test_related_keeps_source_and_filter_separate(calls):
    taxon.related(COL, "5WRC3", relatedDatasetKey=[GBIF], strict=False)
    assert calls == [
        (
            "/v2/taxon/" + COL + "/5WRC3/related",
            {"datasetKey": [GBIF], "strict": ["false"]},
            None,
        )
    ]


@pytest.mark.parametrize("method", [taxon.search, taxon.suggest])
def test_name_filters(calls, method):
    method(
        COL,
        q="Branta canadensis",
        taxonRank=["SPECIES", "GENUS"],
        extinct=False,
        limit=1,
        timeout=7,
    )
    path, query, timeout = calls[0]
    assert path == "/v2/taxon/" + method.__name__ + "/" + COL
    assert query == {
        "q": ["Branta canadensis"],
        "taxonRank": ["SPECIES", "GENUS"],
        "extinct": ["false"],
        "limit": ["1"],
    }
    assert timeout == 7


def test_search_facets(calls):
    taxon.search(
        COL,
        facet=["taxonRank", "extinct"],
        facetMultiselect=True,
        reverse=False,
        offset=0,
    )
    assert calls[0][1] == {
        "facet": ["taxonRank", "extinct"],
        "facetMultiselect": ["true"],
        "reverse": ["false"],
        "offset": ["0"],
    }


def test_taxon_key_stays_in_one_path_segment(calls):
    taxon.get(COL, "a/b ?#")
    assert calls[0][0] == "/v2/taxon/" + COL + "/a%2Fb%20%3F%23"


def test_empty_keys_do_not_change_the_endpoint(calls):
    with pytest.raises(ValueError):
        taxon.get(None, "5WRC3")
    with pytest.raises(ValueError):
        taxon.get(COL, "")
    assert calls == []
