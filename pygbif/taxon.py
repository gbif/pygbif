"""Look up taxa within GBIF checklists using the v2 Taxon API."""

from urllib.parse import quote

from .gbifutils import bool2str, gbif_GET


def _url(*parts):
    if any(part is None or part == "" for part in parts):
        raise ValueError("Dataset and taxon keys cannot be empty")
    path = "/".join(quote(str(part), safe="") for part in parts)
    return "https://api.gbif.org/v2/taxon/" + path


def checklists(**kwargs):
    """List the checklists available through the Taxon API, including their keys."""
    return gbif_GET(_url("checklist"), {}, **kwargs)


def checklist(datasetKey, **kwargs):
    """Get a checklist by its dataset UUID."""
    return gbif_GET(_url("checklist", datasetKey), {}, **kwargs)


def metrics(datasetKey, **kwargs):
    """Get import statistics for a checklist."""
    return gbif_GET(_url("checklist", datasetKey, "metrics"), {}, **kwargs)


def get(datasetKey, taxonKey, **kwargs):
    """Get a name usage by its checklist UUID and taxon ID."""
    return gbif_GET(_url(datasetKey, taxonKey), {}, **kwargs)


def info(datasetKey, taxonKey, **kwargs):
    """Get full taxon details, including synonyms and vernacular names."""
    return gbif_GET(_url(datasetKey, taxonKey, "info"), {}, **kwargs)


def breakdown(datasetKey, taxonKey, **kwargs):
    """Get descendant species counts for a taxon above the genus level."""
    return gbif_GET(_url(datasetKey, taxonKey, "breakdown"), {}, **kwargs)


def related(
    datasetKey,
    taxonKey,
    datasetType=None,
    relatedDatasetKey=None,
    publisherKey=None,
    strict=None,
    **kwargs
):
    """Find corresponding name usages in other checklists.

    :param datasetKey: UUID of the source checklist.
    :param taxonKey: Taxon ID in the source checklist.
    :param datasetType: Filter by dataset type.
    :param relatedDatasetKey: Restrict results to one or more other dataset UUIDs.
    :param publisherKey: Filter by publisher UUID.
    :param strict: Return only the best match.
    """
    args = {
        "datasetType": datasetType,
        "datasetKey": relatedDatasetKey,
        "publisherKey": publisherKey,
        "strict": bool2str(strict),
    }
    return gbif_GET(_url(datasetKey, taxonKey, "related"), args, **kwargs)


def roots(datasetKey, limit=None, offset=None, **kwargs):
    """Get a page of root taxa for a checklist."""
    args = {"limit": limit, "offset": offset}
    return gbif_GET(_url("tree", datasetKey), args, **kwargs)


def classification(datasetKey, taxonKey, **kwargs):
    """Get the classification of a taxon within a checklist."""
    return gbif_GET(_url("tree", datasetKey, taxonKey), {}, **kwargs)


def children(datasetKey, taxonKey, limit=None, offset=None, **kwargs):
    """Get a page of the direct children of a taxon."""
    args = {"limit": limit, "offset": offset}
    return gbif_GET(_url("tree", datasetKey, taxonKey, "children"), args, **kwargs)


_NAME_FILTERS = (
    "taxonID",
    "taxonRank",
    "taxonomicStatus",
    "extinct",
    "environment",
    "taxonomicGroup",
    "nomenclaturalCode",
    "nameType",
    "author",
    "year",
    "origin",
    "issue",
)
_SEARCH_OPTIONS = (
    "searchType",
    "searchContent",
    "sortBy",
    "reverse",
    "facet",
    "facetMinCount",
    "facetMultiselect",
    "facetLimit",
    "facetOffset",
)


def _names(endpoint, datasetKey, q, limit, offset, kwargs):
    args = {"q": q, "limit": limit, "offset": offset}
    options = _NAME_FILTERS
    if endpoint == "search":
        options += _SEARCH_OPTIONS
    for name in options:
        if name in kwargs:
            value = kwargs.pop(name)
            args[name] = bool2str(value) if isinstance(value, bool) else value
    return gbif_GET(_url(endpoint, datasetKey), args, **kwargs)


def search(datasetKey, q=None, limit=None, offset=None, **kwargs):
    """Search scientific and vernacular names in one checklist.

    :param datasetKey: Checklist UUID from ``checklists()``.
    :param q: Text to search for.
    :param limit: Maximum number of results in the page.
    :param offset: Number of results to skip.
    :param kwargs: Name filters and search options such as ``taxonRank``,
        ``taxonomicStatus``, ``searchType`` and ``facet``. Pass a list for
        repeatable filters. Other arguments are forwarded to requests.get.
    :return: A page with results, counts and any requested facets.
    """
    return _names("search", datasetKey, q, limit, offset, kwargs)


def suggest(datasetKey, q, limit=None, offset=None, **kwargs):
    """Get autocomplete suggestions for a name within a checklist.

    Accepts the same name filters as ``search()``, without facets or sorting.
    Returns a list of suggestions.
    """
    return _names("suggest", datasetKey, q, limit, offset, kwargs)
