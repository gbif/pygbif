.. _taxon-modules:

Taxon module
============

The `GBIF Taxon API <https://techdocs.gbif.org/en/openapi/v2/taxon>`_
identifies each taxon by a checklist UUID and a taxon ID within that
checklist. Keep both values from the search result. In particular, the
Catalogue of Life Extended Release uses alphanumeric IDs.

.. code-block:: python

    from pygbif import taxon

    col = "7ddf754f-d193-4cc9-b351-99906754a03b"
    page = taxon.search(col, q="Branta canadensis", taxonRank="SPECIES", limit=1)
    bird = page["results"][0]
    key = bird["datasetKey"], bird["taxonID"]
    taxon.info(*key)
    taxon.classification(*key)
    taxon.related(*key, strict=True)

All functions return the GBIF JSON response and accept request options
such as ``timeout``. For paged endpoints, use ``limit`` and ``offset``.

Checklists
----------

.. automodule:: pygbif.taxon
    :members: checklists, checklist, metrics

Finding names
-------------

Both ``search`` and ``suggest`` support ``taxonID``, ``taxonRank``,
``taxonomicStatus``, ``extinct``, ``environment``, ``taxonomicGroup``,
``nomenclaturalCode``, ``nameType``, ``author``, ``year``, ``origin`` and
``issue``. Use lists for repeatable filters.

.. code-block:: python

    taxon.suggest(col, q="Branta", taxonRank=["GENUS", "SPECIES"])
    taxon.search(col, q="Branta", facet=["taxonRank", "taxonomicStatus"])

Search also accepts ``searchType``, ``searchContent``, ``sortBy``, ``reverse``,
``facet``, ``facetMinCount``, ``facetMultiselect``, ``facetLimit`` and
``facetOffset``.

.. autofunction:: pygbif.taxon.search
.. autofunction:: pygbif.taxon.suggest

Name usages
-----------

.. autofunction:: pygbif.taxon.get
.. autofunction:: pygbif.taxon.info
.. autofunction:: pygbif.taxon.related
.. autofunction:: pygbif.taxon.breakdown

Classification
--------------

.. autofunction:: pygbif.taxon.roots
.. autofunction:: pygbif.taxon.classification
.. autofunction:: pygbif.taxon.children
