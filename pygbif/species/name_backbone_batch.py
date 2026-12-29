from itertools import islice

from pygbif.gbifutils import NoResultException, gbif_baseurl, gbif_POST


def name_backbone_batch(
    queries, checklistKey="7ddf754f-d193-4cc9-b351-99906754a03b", **kwargs
):
    """
    Match scientific names and taxon identifiers in batches of up to 1,000.

    :param queries: An iterable of scientific name strings or dictionaries in
        the GBIF batch API's ``NameUsageQuery`` format. Each dictionary is sent
        as supplied, so options such as ``strict`` can differ between queries.
        A single string or dictionary is also accepted.
    :param checklistKey: Checklist UUID. Defaults to the Catalogue of Life
        Extended Release, as in ``name_backbone()``. Pass ``None`` for the
        GBIF Backbone.
    :param kwargs: Additional arguments for ``requests.post``, such as ``timeout``.
    :return: A list of match results in input order, including duplicates and
        unmatched queries. An unmatched result may have no ``usage`` key.

    See the `GBIF batch matching API
    <https://techdocs.gbif.org/en/openapi/v1/species#/Searching%20names/matchNamesBatch>`_.

    Usage::

        from pygbif import species

        matches = species.name_backbone_batch([
            "Helianthus annuus",
            {"scientificNameID": "ipni:2006-1"},
            {"scientificName": "Junco hyemalis", "strict": True},
        ])
        keys = [match.get("usage", {}).get("key") for match in matches]
    """
    url = gbif_baseurl.replace("/v1/", "/v2/") + "species/match"
    params = {"checklistKey": checklistKey} if checklistKey is not None else {}
    if isinstance(queries, (str, dict)):
        queries = [queries]
    queries = iter(queries)
    matches = []
    while True:
        batch = []
        for query in islice(queries, 1000):
            if isinstance(query, str):
                query = {"scientificName": query}
            elif not isinstance(query, dict):
                raise TypeError("Each query must be a string or dictionary")
            batch.append(query)
        if not batch:
            return matches

        results = gbif_POST(url, batch, params=params, **kwargs)
        if not isinstance(results, list) or len(results) != len(batch):
            raise NoResultException(
                "Unexpected GBIF response, expected %d match results" % len(batch)
            )
        matches.extend(results)
