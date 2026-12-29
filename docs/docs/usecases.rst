.. _usecases:

Usecases
========

Use case 1: Get occurrence data for a set of taxonomic names
------------------------------------------------------------

Load library

.. code-block:: python

    from pygbif import species as species
    from pygbif import occurrences as occ

First, get the COL Extended Release keys for all six names in one request.
Results follow the input order. When using your own names, check each match
for a ``usage`` key before reading it, since some names may have no match.

.. code-block:: python

    splist = ['Cyanocitta stelleri', 'Junco hyemalis', 'Aix sponsa',
      'Ursus americanus', 'Pinus conorta', 'Poa annuus']
    matches = species.name_backbone_batch(splist)
    keys = [match['usage']['key'] for match in matches]

Then, get a count of occurrence records for each taxon, and pull out
number of records found for each taxon

.. code-block:: python

    out = [ occ.search(taxonKey = x, limit=0)['count'] for x in keys ]

Make a dict of species names and number of records, sorting in
descending order

.. code-block:: python

		x = dict(zip(splist, out))
		sorted(x.items(), key=lambda z:z[1], reverse=True)

