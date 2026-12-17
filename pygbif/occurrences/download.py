# import external libraries
import os
import csv
import json
import re
import datetime
import requests
import logging
import warnings
from warnings import warn

# Sentinel value to detect when checklistKey is not explicitly provided
_DEFAULT_CHECKLIST = object()

# import internal libraries
from .. import package_metadata, occurrences
from ..gbifutils import (
    is_not_none,
    is_none,
    stop,
    gbif_GET,
    gbif_GET_write,
    gbif_DELETE,
    gbif_baseurl,
    gbif_GET_raw
)


# how to parse arguments/predicates
def _parse_args(x):
    x = x.replace("'", '"')
    tmp = re.split(r"\s", x)
    key = key_lkup.get(tmp[0])
    # The operator is the second token. Only look there (and at the key, for geometry),
    # so that a value such as "Nullarbor", "not-recorded" or "inhs" is never mistaken
    # for an operator.
    op = tmp[1] if len(tmp) > 1 else ""
    rest = " ".join(tmp[1:])
    # check special predicates
    if re.fullmatch(r"(is\s+)?((not|!)\s*)?(Null|NULL|null)", rest):
        pred_type = "isNull"
        if re.search(r"not|\!", rest):
            pred_type = "isNotNull"
        return {"type": pred_type, "parameter": key}
    if op == "not" or op.startswith("!"):
        # drop only the negation marker, leave the rest (including the value) untouched
        remaining = tmp[2:] if op == "not" else [op[1:]] + tmp[2:]
        return {"type": "not", "predicate": _parse_args(" ".join([tmp[0]] + remaining))}
    if tmp[0] == "geometry":
        geometry = re.search("(POLY|MULTIPOLY).+", x, re.IGNORECASE).group()
        return {"type": "within", "geometry": geometry}
    if re.match(r"in(\[|$)", op):
        value_list = re.search(r"\[.*\]", x)
        if not value_list:
            raise ValueError(
                "error: in predicate has to be associated with a list in square brackets (for example [1, 2, 3])"
            )
        else:
            return {"type": "in", "key": key, "values": json.loads(value_list.group(0))}
    pred_type = operator_lkup.get(tmp[1])
    value = tmp[2]
    if key in TAXON_KEYS:
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            pass
    return {
        "type": pred_type,
        "key": key,
        "value": value,
    }  # does not work for in, within, geodistance, not, like, isnull and isnotnull predicate values


def _check_environ(variable, value):
    """check if a variable is present in the environmental variables"""
    if is_not_none(value):
        return value
    else:
        value = os.environ.get(variable)
        if is_none(value):
            stop(
                "".join(
                    [
                        variable,
                        """ not supplied and no entry in environmental
                           variables""",
                    ]
                )
            )
        else:
            return value


# Taxonomic key parameters that indicate GBIF Backbone usage when numeric
TAXON_KEYS = {
    "TAXON_KEY", "SPECIES_KEY", "KINGDOM_KEY", "PHYLUM_KEY", 
    "CLASS_KEY", "ORDER_KEY", "FAMILY_KEY", "GENUS_KEY", "SUBGENUS_KEY"
}


def _has_numeric_taxon_keys(queries):
    """
    Check if queries contain numeric values for taxonomic keys.
    
    :param queries: str, list of str, or dict representing query predicates
    :return: True if numeric taxon keys are detected, False otherwise
    """
    def is_numeric(value):
        """Check if a taxon key was supplied as an integer, not a string."""
        return type(value) is int
    
    def check_predicate_dict(pred):
        """Recursively check a predicate dictionary for numeric taxon keys"""
        if not isinstance(pred, dict):
            return False
        
        # Skip checking THIS predicate's value if it already has its own checklistKey specified
        # (user has made an explicit choice about taxonomy for this predicate)
        # But still recursively check nested predicates
        if "checklistKey" not in pred:
            # Check if this predicate has a numeric taxon key
            if "key" in pred and pred["key"] in TAXON_KEYS:
                if "value" in pred and is_numeric(pred["value"]):
                    return True
                if "values" in pred and isinstance(pred["values"], list):
                    # Only warn if ALL values are numeric (not mixed)
                    if pred["values"] and all(is_numeric(v) for v in pred["values"]):
                        return True
        
        # Recursively check nested predicates
        if "predicate" in pred:
            if check_predicate_dict(pred["predicate"]):
                return True
        if "predicates" in pred and isinstance(pred["predicates"], list):
            if any(check_predicate_dict(p) for p in pred["predicates"]):
                return True
                
        return False
    
    # Handle different query formats
    if isinstance(queries, dict):
        return check_predicate_dict(queries)
    elif isinstance(queries, str):
        queries = [queries]
    
    # Handle list of queries (can be strings or dicts)
    if isinstance(queries, list):
        for query_item in queries:
            # Handle dict queries
            if isinstance(query_item, dict):
                if check_predicate_dict(query_item):
                    return True
            # Handle string queries
            elif isinstance(query_item, str):
                # Check for taxon key patterns in string queries
                # Pattern: "taxonKey = 123" or "speciesKey in [123, 456]"
                for key_name in ["taxonKey", "speciesKey", "kingdomKey", "phylumKey", 
                               "classKey", "orderKey", "familyKey", "genusKey", "subgenusKey"]:
                    if key_name in query_item:
                        # Look for pattern like "taxonKey = 123" (single numeric value)
                        single_pattern = rf"{key_name}\s*=\s*(\d+)\b"
                        if re.search(single_pattern, query_item):
                            return True
                        # Look for pattern like "taxonKey in [123, 456]" (list with numeric values)
                        list_pattern = rf"{key_name}\s+in\s*\[([^\]]*)\]"
                        list_match = re.search(list_pattern, query_item)
                        if list_match:
                            # Only warn if ALL values are numeric (not mixed)
                            list_content = list_match.group(1)
                            # Extract individual values (split by comma, strip quotes/spaces)
                            values = [v.strip() for v in list_content.split(',')]
                            # Check if all non-empty values are numeric
                            if values and all(v.isdigit() for v in values if v):
                                return True
    
    return False


def _inject_checklist_into_predicates(predicate, root_checklistKey):
    """
    Recursively inject checklistKey into predicates that use taxon keys.
    
    Each predicate gets the appropriate checklistKey based on its value:
    - Alphanumeric values get COL Extended Release UUID
    - Numeric values get GBIF Backbone UUID
    
    When using COL Extended Release (or other non-GBIF-Backbone taxonomies),
    GBIF requires checklistKey at both the root level (to set the taxonomy backbone)
    and at the predicate level (to tell GBIF which taxonomy the taxon keys belong to).
    
    :param predicate: dict representing a predicate or nested predicate structure
    :param root_checklistKey: UUID string for root-level taxonomy (used for determining defaults)
    :return: Modified predicate dict with checklistKey injected where needed
    """
    if not isinstance(predicate, dict):
        return predicate
    
    # Don't inject if root_checklistKey is None (user explicitly wants no checklistKey)
    if root_checklistKey is None:
        return predicate
    
    # Create a copy to avoid mutating the original
    predicate = predicate.copy()
    
    # If this predicate has a "key" field that's a taxon key, inject appropriate checklistKey
    if "key" in predicate and predicate["key"] in TAXON_KEYS:
        # Only inject if not already present
        if "checklistKey" not in predicate:
            # Determine appropriate checklistKey based on the value(s)
            
            # Handle "in" predicates with multiple values
            if "values" in predicate and isinstance(predicate["values"], list):
                # Check if ALL values are numeric (not just some)
                # Mixed values are ambiguous, so we default to COL XR
                values_list = predicate["values"]
                all_numeric = all(type(v) is int for v in values_list) if values_list else False
                
                if all_numeric and values_list:
                    # ALL values are numeric -> use GBIF Backbone
                    predicate["checklistKey"] = "d7dddbf4-2cf0-4f39-9b2a-bb099caae36c"
                else:
                    # All alphanumeric OR mixed -> use COL Extended Release (default)
                    predicate["checklistKey"] = "7ddf754f-d193-4cc9-b351-99906754a03b"
            # Handle single value predicates (equals, etc.)
            elif "value" in predicate:
                value = predicate.get("value")
                if type(value) is int:
                    # Numeric value -> use GBIF Backbone
                    predicate["checklistKey"] = "d7dddbf4-2cf0-4f39-9b2a-bb099caae36c"
                else:
                    # Alphanumeric value -> use COL Extended Release
                    predicate["checklistKey"] = "7ddf754f-d193-4cc9-b351-99906754a03b"
    
    # Recursively process nested predicates
    if "predicate" in predicate:
        predicate["predicate"] = _inject_checklist_into_predicates(
            predicate["predicate"], root_checklistKey
        )
    
    if "predicates" in predicate and isinstance(predicate["predicates"], list):
        predicate["predicates"] = [
            _inject_checklist_into_predicates(p, root_checklistKey) 
            for p in predicate["predicates"]
        ]
    
    return predicate


# download function
def download(
    queries, format="SIMPLE_CSV", user=None, pwd=None, email=None, pred_type="and", checklistKey=_DEFAULT_CHECKLIST
):
    """
    Spin up a download request for GBIF occurrence data.

    :param queries: One or more of query arguments to kick of a download job.
        See Details.
    :type queries: str, list or dictionary
    :param format: (character) One of the GBIF accepted download formats https://techdocs.gbif.org/en/openapi/v1/occurrence#/Occurrence%20download%20formats
    :param pred_type: (character) One of ``equals`` (``=``), ``and`` (``&``),
        `or`` (``|``), ``lessThan`` (``<``), ``lessThanOrEquals`` (``<=``),
        ``greaterThan`` (``>``), ``greaterThanOrEquals`` (``>=``),
        ``in``, ``within``, ``not`` (``!``), ``like``
    :param user: (character) User name within GBIF's website.
        Required. Set in your env vars with the option ``GBIF_USER``
    :param pwd: (character) User password within GBIF's website. Required.
        Set in your env vars with the option ``GBIF_PWD``
    :param email: (character) Email address to receive download notice done
        email. Required. Set in your env vars with the option ``GBIF_EMAIL``
    :param checklistKey: (character) UUID of a checklist from ChecklistBank to use
        for specifying the taxonomy to be included in occurrence downloads.
        Defaults to the COL (Catalogue of Life) Extended Release taxonomy 
        (UUID: 7ddf754f-d193-4cc9-b351-99906754a03b), which receives regular updates. 
        
        To use the deprecated GBIF Backbone Taxonomy (which will not receive updates), 
        set checklistKey='d7dddbf4-2cf0-4f39-9b2a-bb099caae36c'.
        
        **Important**: When using COL Extended Release (or any non-GBIF-Backbone taxonomy),
        pygbif automatically injects the checklistKey at **both** the root level 
        (to set the taxonomy backbone) **and** at the predicate level (within each
        predicate that uses taxon keys like TAXON_KEY, SPECIES_KEY, etc.). This is
        required by GBIF to correctly interpret alphanumeric taxon keys.
        
        **Automatic Detection**: If numeric taxon keys (e.g., taxonKey=3119195, 
        speciesKey=12345, etc.) are detected in your query and you haven't explicitly 
        set checklistKey, the function will automatically switch to the GBIF Backbone 
        Taxonomy (UUID: d7dddbf4-2cf0-4f39-9b2a-bb099caae36c) and issue a deprecation 
        warning, since numeric keys require the GBIF Backbone but this taxonomy is 
        deprecated and will not receive updates.
        
    Argument passed have to be passed as characters (e.g., ``country = US``),
    with a space between key (``country``), operator (``=``), and value (``US``).
    See the ``type`` parameter for possible options for the operator.
    This character string is parsed internally.

    Acceptable arguments to ``...`` (args) are:

     - taxonKey = ``TAXON_KEY``
     - scientificName = ``SCIENTIFIC_NAME``
     - country = ``COUNTRY``
     - publishingCountry = ``PUBLISHING_COUNTRY``
     - hasCoordinate = ``HAS_COORDINATE``
     - hasGeospatialIssue = ``HAS_GEOSPATIAL_ISSUE``
     - typeStatus = ``TYPE_STATUS``
     - recordNumber = ``RECORD_NUMBER``
     - lastInterpreted = ``LAST_INTERPRETED``
     - continent = ``CONTINENT``
     - geometry = ``GEOMETRY``
     - basisOfRecord = ``BASIS_OF_RECORD``
     - datasetKey = ``DATASET_KEY``
     - eventDate = ``EVENT_DATE``
     - catalogNumber = ``CATALOG_NUMBER``
     - year = ``YEAR``
     - month = ``MONTH``
     - decimalLatitude = ``DECIMAL_LATITUDE``
     - decimalLongitude = ``DECIMAL_LONGITUDE``
     - elevation = ``ELEVATION``
     - depth = ``DEPTH``
     - institutionCode = ``INSTITUTION_CODE``
     - collectionCode = ``COLLECTION_CODE``
     - issue = ``ISSUE``
     - mediatype = ``MEDIA_TYPE``
     - recordedBy = ``RECORDED_BY``
     - repatriated = ``REPATRIATED``
     - classKey = ``CLASS_KEY``
     - coordinateUncertaintyInMeters = ``COORDINATE_UNCERTAINTY_IN_METERS``
     - crawlId = ``CRAWL_ID``
     - datasetId = ``DATASET_ID``
     - datasetName = ``DATASET_NAME``
     - distanceFromCentroidInMeters = ``DISTANCE_FROM_CENTROID_IN_METERS``
     - establishmentMeans = ``ESTABLISHMENT_MEANS``
     - eventId = ``EVENT_ID``
     - familyKey = ``FAMILY_KEY``
     - format = ``FORMAT``
     - fromDate = ``FROM_DATE``
     - genusKey = ``GENUS_KEY``
     - geoDistance = ``GEO_DISTANCE``
     - identifiedBy = ``IDENTIFIED_BY``
     - identifiedByID = ``IDENTIFIED_BY_ID``
     - kingdomKey = ``KINGDOM_KEY``
     - license = ``LICENSE``
     - locality = ``LOCALITY``
     - modified = ``MODIFIED``
     - networkKey = ``NETWORK_KEY``
     - occurrenceId = ``OCCURRENCE_ID``
     - occurrenceStatus = ``OCCURRENCE_STATUS``
     - orderKey = ``ORDER_KEY``
     - organismId = ``ORGANISM_ID``
     - organismQuantity = ``ORGANISM_QUANTITY``
     - organismQuantityType = ``ORGANISM_QUANTITY_TYPE``
     - otherCatalogNumbers = ``OTHER_CATALOG_NUMBERS``
     - phylumKey = ``PHYLUM_KEY``
     - preparations = ``PREPARATIONS``
     - programme = ``PROGRAMME``
     - projectId = ``PROJECT_ID``
     - protocol = ``PROTOCOL``
     - publishingCountry = ``PUBLISHING_COUNTRY``
     - publishingOrg = ``PUBLISHING_ORG``
     - publishingOrgKey = ``PUBLISHING_ORG_KEY``
     - recordedByID = ``RECORDED_BY_ID``
     - recordNumber = ``RECORD_NUMBER``
     - relativeOrganismQuantity = ``RELATIVE_ORGANISM_QUANTITY``
     - sampleSizeUnit = ``SAMPLE_SIZE_UNIT``
     - sampleSizeValue = ``SAMPLE_SIZE_VALUE``
     - samplingProtocol = ``SAMPLING_PROTOCOL``
     - speciesKey = ``SPECIES_KEY``
     - stateProvince = ``STATE_PROVINCE``
     - subgenusKey = ``SUBGENUS_KEY``
     - taxonId = ``TAXON_ID``
     - toDate = ``TO_DATE``
     - userCountry = ``USER_COUNTRY``
     - verbatimScientificName = ``VERBATIM_SCIENTIFIC_NAME``
     - waterBody = ``WATER_BODY``


    See the API docs http://www.gbif.org/developer/occurrence#download and the predicates docs
    http://www.gbif.org/developer/occurrence#predicates for more info.

    GBIF has a limit of 100,000 predicates and 10,000 points (in within
    predicates) for download queries – so if your download request is
    particularly complex, you may need to split it into multiple
    requests by one factor or another.

    :return: A dictionary, of results

    Usage::

        from pygbif import occurrences as occ

        occ.download('basisOfRecord = PRESERVED_SPECIMEN')
        occ.download('taxonKey = 3119195')
        occ.download('decimalLatitude > 50')
        occ.download('elevation >= 9000')
        occ.download('decimalLatitude >= 65')
        occ.download('country = US')
        occ.download('institutionCode = TLMF')
        occ.download('catalogNumber = Bird.27847588')

        res = occ.download(['taxonKey = 7264332', 'hasCoordinate = TRUE'])

        # pass output to download_meta for more information
        occ.download_meta(occ.download('decimalLatitude > 75'))

        # multiple queries
        gg = occ.download(['decimalLatitude >= 65',
                          'decimalLatitude <= -65'], pred_type ='or')
        gg = occ.download(['depth = 80', 'taxonKey = 2343454'],
                          pred_type ='or')

        # repratriated data for Costa Rica
        occ.download(['country = CR', 'repatriated = true'])

        # turn off logging
        import logging
        logger = logging.getLogger()
        logger.disabled = True
        z = occ.download('elevation >= 95000')
        logger.disabled = False
        w = occ.download('elevation >= 10000')

        # nested and complex queries with multiple predicates
        ## For more complex queries, it may be advantagous to format the query in JSON format. It must follow the predicate format described in the API documentation (https://www.gbif.org/developer/occurrence#download):
        query = { "type": "and",
          "predicates": [
            {  "type": "in",
                "key": "TAXON_KEY",
                "values": ["2387246","2399391","2364604"]},
            {   "type": "isNotNull",
                "parameter": "YEAR"},
            {  "type": "not",
               "predicate": {  "type": "in",
                                        "key": "ISSUE",
                                        "values": ["RECORDED_DATE_INVALID",
                                                         "TAXON_MATCH_FUZZY",
                                                         "TAXON_MATCH_HIGHERRANK"] }} ]}
        occ.download(query)

        # The same query can also be applied in the occ.download function (including download format specified):
        occ.download(['taxonKey in ["2387246", "2399391","2364604"]', 'year !Null', "issue !in ['RECORDED_DATE_INVALID', 'TAXON_MATCH_FUZZY', 'TAXON_MATCH_HIGHERRANK']"], "DWCA")

        # Using a custom checklist for taxonomy
        # The COL (Catalogue of Life) Extended Release is used by default.
        # Use COL-style alphanumeric taxon keys with the default:
        occ.download('taxonKey = 5WZLF')  # Uses COL by default
        # Note: checklistKey is automatically injected at both root and predicate levels
        
        # To use the deprecated GBIF Backbone Taxonomy instead:
        occ.download('taxonKey = 3119195', checklistKey='d7dddbf4-2cf0-4f39-9b2a-bb099caae36c')
        
        # If you use numeric keys without specifying checklistKey, it auto-detects and warns:
        occ.download('taxonKey = 3119195')  # Auto-uses GBIF Backbone + deprecation warning
        
        # Or specify a different checklist explicitly:
        occ.download('taxonKey = 5WZLF', checklistKey='7ddf754f-d193-4cc9-b351-99906754a03b')
        
        # checklistKey still selects the taxonomy for a download with no taxon filter
        # Omitting checklistKey uses the default COL Extended Release:
        occ.download(['country = US', 'basisOfRecord = PRESERVED_SPECIMEN'])

        # This is equivalent to setting the COL checklistKey explicitly:
        occ.download(
            ['country = US', 'basisOfRecord = PRESERVED_SPECIMEN'],
            checklistKey='7ddf754f-d193-4cc9-b351-99906754a03b'
        )
        
        # You can also manually specify checklistKey at the predicate level if needed
        # (though this is now done automatically for taxon-related predicates)
        query_with_predicate_checklist = {
            "type": "equals",
            "key": "TAXON_KEY",
            "value": "5WZLF",
            "checklistKey": "7ddf754f-d193-4cc9-b351-99906754a03b"  # Manual override
        }
        occ.download(query_with_predicate_checklist)

    """

    user = _check_environ("GBIF_USER", user)
    pwd = _check_environ("GBIF_PWD", pwd)
    email = _check_environ("GBIF_EMAIL", email)

    # Handle checklistKey default and numeric key detection
    user_provided_checklistkey = checklistKey is not _DEFAULT_CHECKLIST
    
    if not user_provided_checklistkey:
        # User did not explicitly set checklistKey - always default to COL Extended Release
        checklistKey = "7ddf754f-d193-4cc9-b351-99906754a03b"
        
        # Warn if numeric keys are present (they'll get GBIF Backbone at predicate level)
        if _has_numeric_taxon_keys(queries):
            warnings.warn(
                "Numeric taxon keys detected (e.g., taxonKey, speciesKey, kingdomKey). "
                "Using COL Extended Release as the root-level taxonomy (default). "
                "Each numeric taxon key will automatically use the deprecated GBIF Backbone Taxonomy "
                "(UUID: d7dddbf4-2cf0-4f39-9b2a-bb099caae36c) at the predicate level for backward compatibility. "
                "Please migrate to COL alphanumeric keys using species.gbif_to_col(). "
                "To suppress this warning, explicitly set the checklistKey parameter.",
                DeprecationWarning,
                stacklevel=2
            )

    # if it is a dictionary then use directly as a query, otherwise if it is a string turn it into a list
    req = GbifDownload(user, email, checklistKey=checklistKey)
    req.format = format

    if isinstance(queries, dict):
        # Inject checklistKey into predicates that use taxon keys
        queries_with_checklist = _inject_checklist_into_predicates(queries, checklistKey)
        req.predicate = queries_with_checklist

    else:  # retro-compatible
        if isinstance(queries, str):
            queries = [queries]

        keyval = [_parse_args(z) for z in queries]

        # USE GBIFDownload class to set up the predicates
        req.main_pred_type = pred_type
        for predicate in keyval:
            req.add_predicate_dict(predicate)
        
        # Inject checklistKey into the constructed predicate structure
        req.payload["predicate"] = _inject_checklist_into_predicates(
            req.payload["predicate"], checklistKey
        )

    out = req.post_download(user, pwd)
    return out, req.payload


class GbifDownloadError(Exception):
    pass


class GbifDownload(object):
    def __init__(self, creator, email, polygon=None, checklistKey=None):
        """class to setup a JSON doc with the query and POST a request

        All predicates (default key-value or iterative based on a list of
        values) are combined with an AND statement. Iterative predicates are
        creating a subset equal statements combined with OR

        :param creator: user name
        :param email: user email
        :param polygon: Polygon of points to extract data from
        :param checklistKey: UUID of a checklist from ChecklistBank to specify
            the taxonomy to be included in the occurrence download. 
            When called via the download() function, defaults to COL Extended Release
            unless numeric taxon keys are detected. Set to None to explicitly use the
            GBIF Backbone Taxonomy. 
        """
        self._format = "SIMPLE_CSV"
        self.predicates = []
        self._main_pred_type = "and"
        self._predicate = {"type": self._main_pred_type, "predicates": self.predicates}

        self.url = "http://api.gbif.org/v1/occurrence/download/request"
        self.header = {
            "accept": "application/json",
            "content-type": "application/json",
            "user-agent": "".join(
                [
                    "python-requests/",
                    requests.__version__,
                    ",pygbif/",
                    package_metadata.__version__,
                ]
            ),
        }

        self.payload = {
            "creator": creator,
            "notification_address": [email],
            "sendNotification": True,
            "predicate": self._predicate,
            "format": self._format,
        }
        
        if checklistKey:
            self.payload["checklistKey"] = checklistKey
            
        self.request_id = None

        # prepare the geometry polygon constructions
        if polygon:
            self.add_geometry(polygon)

    @property
    def main_pred_type(self):
        """get main predicate combination type"""
        return self._main_pred_type

    @main_pred_type.setter
    def main_pred_type(self, value):
        """set main predicate combination type

        :param value: (character) One of ``equals`` (``=``), ``and`` (``&``), ``or`` (``|``),
        ``lessThan`` (``<``), ``lessThanOrEquals`` (``<=``), ``greaterThan`` (``>``),
        ``greaterThanOrEquals`` (``>=``), ``in``, ``within``, ``not`` (``!``), ``like``
        """
        if value not in operators:
            value = operator_lkup.get(value)
        if value:
            self._main_pred_type = value
            self.payload["predicate"]["type"] = self._main_pred_type
        else:
            raise ValueError("main predicate combiner not a valid operator")

    @property
    def predicate(self):
        """get main predicate combination type"""
        return self._predicate

    @predicate.setter
    def predicate(self, value):
        """set predicate

        :param value: python dictionary formatted as API compatible JSON query (https://www.gbif.org/developer/occurrence#download)
        """
        if isinstance(value, dict):
            self._predicate = value
            self.payload["predicate"] = self._predicate
        else:
            raise ValueError("predicate must be a dictionary")

    @property
    def format(self):
        """get ¨download format"""
        return self._format

    @format.setter
    def format(self, value):
        """set format

        :param value: the format must be one of the accepted download formats of GBIF https://www.gbif.org/faq?question=download-formats
        """
        if value in formats:
            self._format = value
            self.payload["format"] = self._format
        else:
            raise ValueError(
                "format must be one of the accepted download formats of GBIF "
                + ", ".join(formats)
            )

    def add_predicate(self, key, value, predicate_type="equals"):
        """
        this function is deprecated, please use add_predicate_dict instead
        add key, value, type combination of a predicate

        :param key: query KEY parameter
        :param value: the value used in the predicate
        :param predicate_type: the type of predicate (e.g. ``equals``)
        """
        warn(
            "This method is deprecated. Please use add_predicate_dict() instead",
            DeprecationWarning,
            stacklevel=2,
        )

        if predicate_type not in operators:
            predicate_type = operator_lkup.get(predicate_type)
        if predicate_type:
            self.predicates.append({"type": predicate_type, "key": key, "value": value})
        else:
            raise ValueError("predicate type not a valid operator")

    def add_predicate_dict(self, predicate_dictionary):
        """
        allows for nested queries and will take a predicate and add it to a list of predicates

        :param predicate_dictionary: has to be a predicate formatted as a dictionary, for example {"type": "in", "key": "TAXON_KEY", "values": ["2387246","2399391","2364604"]} or {"type": "isNotNull",
        "parameter": "YEAR"} see the API documentation for more information: https://www.gbif.org/developer/occurrence#predicates
        """

        if isinstance(predicate_dictionary, dict):
            self.predicates.append(predicate_dictionary)
        else:
            raise TypeError("argument must be a dictionary")

    @staticmethod
    def _extract_values(values_list):
        """extract values from either file or list

        :param values_list: list or file name (str) with list of values
        """
        values = []
        # check if file or list of values to iterate
        if isinstance(values_list, str):
            with open(values_list) as ff:
                reading = csv.reader(ff)
                for j in reading:
                    values.append(j[0])
        elif isinstance(values_list, list):
            values = values_list
        else:
            raise TypeError("input datatype not supported.")
        return values

    def add_iterative_predicate(self, key, values_list):
        """add an iterative predicate with a key and set of values
        which it can be equal to in and or function.
        The individual predicates are specified with the type ``equals`` and
        combined with a type ``or``.

        The main reason for this addition is the inability of using ``in`` as
        predicate type wfor multiple taxon_key values
        (cfr. http://dev.gbif.org/issues/browse/POR-2753)

        :param key: API key to use for the query.
        :param values_list: Filename or list containing the taxon keys to be s
            searched.

        """
        values = self._extract_values(values_list)

        predicate = {"type": "equals", "key": key, "value": None}
        predicates = []
        while values:
            predicate["value"] = values.pop()
            predicates.append(predicate.copy())
        self.predicates.append({"type": "or", "predicates": predicates})

    def add_geometry(self, polygon, geom_type="within"):
        """add a geometry type of predicate

        :param polygon: In this format ``POLYGON((x1 y1, x2 y2,... xn yn))``
        :param geom_type: type of predicate, e.g. ``within``
        :return:
        """
        self.predicates.append({"type": geom_type, "geometry": polygon})

    def post_download(self, user=None, pwd=None):
        """

        :param user: Username
        :param pwd: Password
        :return:
        """
        user = _check_environ("GBIF_USER", user)
        pwd = _check_environ("GBIF_PWD", pwd)

        # Rebuild payload dict in consistent key order for VCR cassette matching
        # The order must match what VCR recorded
        ordered_payload = {
            "creator": self.payload["creator"],
            "notification_address": self.payload["notification_address"],
            "sendNotification": self.payload["sendNotification"],
            "predicate": self.payload["predicate"],
            "format": self.payload["format"],
        }
        if "checklistKey" in self.payload:
            ordered_payload["checklistKey"] = self.payload["checklistKey"]

        # pprint.pprint(ordered_payload)
        r = requests.post(
            self.url,
            auth=requests.auth.HTTPBasicAuth(user, pwd),
            data=json.dumps(ordered_payload),
            headers=self.header,
        )
        if r.status_code > 203:
            raise GbifDownloadError(
                "error: "
                + r.text
                + ", with error status code "
                + str(r.status_code)
                + "check your number of active downloads."
            )
        else:
            self.request_id = r.text
            logging.info("Your download key is " + self.request_id)
        return self.request_id

    def get_status(self):
        """get the current download status"""
        return get_download_status(self.request_id)


def get_download_status(request_key):
    """get the current download status"""
    return download_meta(request_key).get("status")


def download_meta(key, **kwargs):
    """
    Retrieves the occurrence download metadata by its unique key. Further
    named arguments passed on to ``requests.get`` can be included as additional
    arguments

    :param key: [str] A key generated from a request, like that from ``download``

    Usage::

      from pygbif import occurrences as occ
      occ.download_meta(key = "0003970-140910143529206")
      occ.download_meta(key = "0000099-140929101555934")
    """
    url = "http://api.gbif.org/v1/occurrence/download/" + key
    return gbif_GET(url, {}, **kwargs)


def download_cancel(key, user=None, pwd=None, **kwargs):
    """
    Delete a download request by its unique key. Further
    named arguments passed on to ``requests.get`` can be included as additional
    arguments

    :param key: [str] A key generated from a request, like that from ``download``
    :param user: [str] A user name, look at env var ``GBIF_USER`` first
    :param pwd: [str] Your password, look at env var ``GBIF_PWD`` first

    :return: a bool, `True` if cancel request successful, otherwise `False`

    Usage::

      from pygbif import occurrences as occ
      # first, make a download request
      x = occ.download('taxonKey = 156780401')
      occ.download_meta(x[0])
      # then cancel it - do so before the download is ready, or it will have no effect
      occ.download_cancel(key = x[0])
    """
    user = _check_environ("GBIF_USER", user)
    pwd = _check_environ("GBIF_PWD", pwd)

    url = "http://api.gbif.org/v1/occurrence/download/request/" + key
    return gbif_DELETE(url, {}, auth=(user, pwd), **kwargs)


def download_list(user=None, pwd=None, limit=20, offset=0):
    """
    Lists the downloads created by a user.

    :param user: [str] A user name, look at env var ``GBIF_USER`` first
    :param pwd: [str] Your password, look at env var ``GBIF_PWD`` first
    :param limit: [int] Number of records to return. Default: ``20``
    :param offset: [int] Record number to start at. Default: ``0``

    Usage::

      from pygbif import occurrences as occ
      occ.download_list(user = "sckott")
      occ.download_list(user = "sckott", limit = 5)
      occ.download_list(user = "sckott", offset = 21)
    """

    user = _check_environ("GBIF_USER", user)
    pwd = _check_environ("GBIF_PWD", pwd)

    url = "http://api.gbif.org/v1/occurrence/download/user/" + user
    args = {"limit": limit, "offset": offset}
    res = gbif_GET(url, args, auth=(user, pwd))
    return {
        "meta": {
            "offset": res["offset"],
            "limit": res["limit"],
            "endofrecords": res["endOfRecords"],
            "count": res["count"],
        },
        "results": res["results"],
    }


def download_get(key, path=".", **kwargs):
    """
    Get a download from GBIF.

    :param key: [str] A key generated from a request, like that from ``download``
    :param path: [str] Path to write zip file to. Default: ``"."``, with a ``.zip`` appended to the end.
    :param **kwargs**: Further named arguments passed on to ``requests.get``

    Downloads the zip file to a directory you specify on your machine.
    The speed of this function is of course proportional to the size of the
    file to download, and affected by your internet connection speed.

    This function only downloads the file. To open and read it, see
    https://github.com/BelgianBiodiversityPlatform/python-dwca-reader

    Usage::

      from pygbif import occurrences as occ
      x=occ.download_get("0000066-140928181241064")
      occ.download_get("0003983-140910143529206")

      # turn off logging
      import logging
      logger = logging.getLogger()
      logger.disabled = True
      x = occ.download_get("0000066-140928181241064")

      # turn back on
      logger.disabled = False
      x = occ.download_get("0000066-140928181241064")
    """
    meta = occurrences.download_meta(key)
    if meta["status"] != "SUCCEEDED":
        raise GbifDownloadError('download "%s" not of status SUCCEEDED' % key)
    else:
        logging.info("Download file size: %s bytes" % meta["size"])
        url = "http://api.gbif.org/v1/occurrence/download/request/" + key
        path = "%s/%s.zip" % (path, key)
        gbif_GET_write(url, path, **kwargs)
        logging.info("On disk at " + path)
        return {"path": path, "size": meta["size"], "key": key}

def download_describe(format, **kwargs):
    """
    Get a description the download format. This is useful for understanding 
    what fields are available in a given download format without having to run a download.

    :param format: [str] A format to describe. One of "simpleCsv", "simpleParquet", "dwca", "speciesList", "simpleAvro", "sql"
    :param **kwargs**: Further named arguments passed on to ``requests.get`` 

    :return: A dictionary, of results

    Usage::

        from pygbif import occurrences as occ

        occ.download_describe("dwca")
        occ.download_describe("simpleCsv")
        occ.download_describe("simpleParquet")
        occ.download_describe("speciesList")
        occ.download_describe("simpleAvro")
        occ.download_describe("sql")

    """
    camel_formats = ["simpleCsv", "simpleParquet", "dwca", "speciesList", "simpleAvro","sql"]
    if format in camel_formats: 
        url = gbif_baseurl + "occurrence/download/describe/" + str(format)
        return gbif_GET(url,{}, **kwargs)
    else:
        raise ValueError("format not in list of acceptable formats")

def download_sql(sql, 
                 format="SQL_TSV_ZIP", 
                 user=None, 
                 pwd=None, 
                 email=None
                 ):
    """
    Download data using a SQL query. 

    This is an experimental feature, and the implementation may change throughout 2024. 
    The feature is currently only available for preview by invited users. Contact helpdesk@gbif.org 
    to request access.

    :param sql: [str] A SQL query
    :param format: [str] The format to download the data in. Only ``SQL_TSV_ZIP`` is currently supported.
    :param user: [str] A user name, will look at env var ``GBIF_USER`` first.
    :param pwd: [str] Your password, will look at env var ``GBIF_PWD`` first.
    :param email: [str] Your email, will look at env var ``GBIF_EMAIL`` first.

    :return: A string, the request id

    Usage::
    
            from pygbif import occurrences as occ
    
            occ.download_sql("SELECT gbifid,publishingCountry FROM occurrence WHERE publishingCountry=GB'")

    """
    url = "https://api.gbif.org/v1/occurrence/download/request"
    user = _check_environ("GBIF_USER", user)
    pwd = _check_environ("GBIF_PWD", pwd)

    header = {
        "accept": "application/json",
        "content-type": "application/json",
        "user-agent": "".join(
            [
                "python-requests/",
                requests.__version__,
                ",pygbif/",
                package_metadata.__version__,
            ]
        ),
    }
    payload = {
        "sendNotification": True,
        "notificationAddresses": [email],
        "format": format,
        "sql": sql
    }

    r = requests.post(
        url,
        auth=requests.auth.HTTPBasicAuth(user, pwd),
        data=json.dumps(payload),
        headers=header,
    )
    if r.status_code > 203:
        raise GbifDownloadError(
            "error: "
            + r.text
            + ", with error status code "
            + str(r.status_code)
            + "check your number of active downloads."
        )
    else:
        request_id = r.text
        logging.info("Your sql download key is " + request_id)
    return request_id

def download_citation(key):
    """
    Get citation from a download key

    :param key: [int] A GBIF download key

    :return: A dictionary, of results

    Usage::

        from pygbif import occurrences
        occurrences.download_citation("0235283-220831081235567")

    """
    url = gbif_baseurl + "occurrence/download/" + str(key) + "/citation"
    if re.fullmatch(r'^\d+-\d+$', key):
        out = gbif_GET_raw(url).decode('utf-8')
        return(out)
    else:
        raise ValueError("key must be a GBIF download key")


operators = [
    "equals",
    "and",
    "or",
    "lessThan",
    "lessThanOrEquals",
    "greaterThan",
    "greaterThanOrEquals",
    "in",
    "within",
    "not",
    "like",
    "isNull",
    "isNotNull",
]

operator_lkup = {
    "=": "equals",
    "&": "and",
    "|": "or",
    "<": "lessThan",
    "<=": "lessThanOrEquals",
    ">": "greaterThan",
    ">=": "greaterThanOrEquals",
    "!": "not",
    "in": "in",
    "within": "within",
    "like": "like",
    "is NULL": "isNull",
    "is not NULL": "isNotNull",
}

key_lkup = {
    "taxonKey": "TAXON_KEY",
    "scientificName": "SCIENTIFIC_NAME",
    "country": "COUNTRY",
    "publishingCountry": "PUBLISHING_COUNTRY",
    "hasCoordinate": "HAS_COORDINATE",
    "hasGeospatialIssue": "HAS_GEOSPATIAL_ISSUE",
    "typeStatus": "TYPE_STATUS",
    "recordNumber": "RECORD_NUMBER",
    "lastInterpreted": "LAST_INTERPRETED",
    "continent": "CONTINENT",
    "geometry": "GEOMETRY",
    "basisOfRecord": "BASIS_OF_RECORD",
    "datasetKey": "DATASET_KEY",
    "eventDate": "EVENT_DATE",
    "catalogNumber": "CATALOG_NUMBER",
    "year": "YEAR",
    "month": "MONTH",
    "decimalLatitude": "DECIMAL_LATITUDE",
    "decimalLongitude": "DECIMAL_LONGITUDE",
    "elevation": "ELEVATION",
    "depth": "DEPTH",
    "institutionCode": "INSTITUTION_CODE",
    "collectionCode": "COLLECTION_CODE",
    "issue": "ISSUE",
    "mediatype": "MEDIA_TYPE",
    "recordedBy": "RECORDED_BY",
    "repatriated": "REPATRIATED",
    "classKey": "CLASS_KEY",
    "coordinateUncertaintyInMeters": "COORDINATE_UNCERTAINTY_IN_METERS",
    "crawlId": "CRAWL_ID",
    "datasetId": "DATASET_ID",
    "datasetName": "DATASET_NAME",
    "distanceFromCentroidInMeters": "DISTANCE_FROM_CENTROID_IN_METERS",
    "establishmentMeans": "ESTABLISHMENT_MEANS",
    "eventId": "EVENT_ID",
    "familyKey": "FAMILY_KEY",
    "format": "FORMAT",
    "fromDate": "FROM_DATE",
    "genusKey": "GENUS_KEY",
    "geoDistance": "GEO_DISTANCE",
    "identifiedBy": "IDENTIFIED_BY",
    "identifiedByID": "IDENTIFIED_BY_ID",
    "kingdomKey": "KINGDOM_KEY",
    "license": "LICENSE",
    "locality": "LOCALITY",
    "modified": "MODIFIED",
    "networkKey": "NETWORK_KEY",
    "occurrenceId": "OCCURRENCE_ID",
    "occurrenceStatus": "OCCURRENCE_STATUS",
    "orderKey": "ORDER_KEY",
    "organismId": "ORGANISM_ID",
    "organismQuantity": "ORGANISM_QUANTITY",
    "organismQuantityType": "ORGANISM_QUANTITY_TYPE",
    "otherCatalogNumbers": "OTHER_CATALOG_NUMBERS",
    "phylumKey": "PHYLUM_KEY",
    "preparations": "PREPARATIONS",
    "programme": "PROGRAMME",
    "projectId": "PROJECT_ID",
    "protocol": "PROTOCOL",
    "publishingCountry": "PUBLISHING_COUNTRY",
    "publishingOrg": "PUBLISHING_ORG",
    "publishingOrgKey": "PUBLISHING_ORG_KEY",
    "recordedByID": "RECORDED_BY_ID",
    "recordNumber": "RECORD_NUMBER",
    "relativeOrganismQuantity": "RELATIVE_ORGANISM_QUANTITY",
    "sampleSizeUnit": "SAMPLE_SIZE_UNIT",
    "sampleSizeValue": "SAMPLE_SIZE_VALUE",
    "samplingProtocol": "SAMPLING_PROTOCOL",
    "speciesKey": "SPECIES_KEY",
    "stateProvince": "STATE_PROVINCE",
    "subgenusKey": "SUBGENUS_KEY",
    "taxonId": "TAXON_ID",
    "toDate": "TO_DATE",
    "userCountry": "USER_COUNTRY",
    "verbatimScientificName": "VERBATIM_SCIENTIFIC_NAME",
    "waterBody": "WATER_BODY",
}

formats = ["SIMPLE_CSV", "SIMPLE_PARQUET", "DWCA", "SPECIES_LIST", "SIMPLE_AVRO"]
