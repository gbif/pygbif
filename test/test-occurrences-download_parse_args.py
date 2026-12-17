import unittest

from pygbif.occurrences.download import _parse_args


class TestParseArgs(unittest.TestCase):
    """_parse_args must look at the operator position, not search the whole predicate string"""

    def test_supported_forms_still_parse(self):
        self.assertEqual(
            _parse_args("year > 2000"),
            {"type": "greaterThan", "key": "YEAR", "value": "2000"},
        )
        self.assertEqual(
            _parse_args("country = US"),
            {"type": "equals", "key": "COUNTRY", "value": "US"},
        )
        self.assertEqual(
            _parse_args('taxonKey in ["2387246", "2399391"]'),
            {"type": "in", "key": "TAXON_KEY", "values": ["2387246", "2399391"]},
        )
        self.assertEqual(
            _parse_args("year !Null"), {"type": "isNotNull", "parameter": "YEAR"}
        )
        self.assertEqual(
            _parse_args("year Null"), {"type": "isNull", "parameter": "YEAR"}
        )
        self.assertEqual(
            _parse_args("issue !in ['A', 'B']"),
            {
                "type": "not",
                "predicate": {"type": "in", "key": "ISSUE", "values": ["A", "B"]},
            },
        )
        self.assertEqual(
            _parse_args("geometry within POLYGON((0 0, 1 0, 1 1, 0 0))"),
            {"type": "within", "geometry": "POLYGON((0 0, 1 0, 1 1, 0 0))"},
        )

    def test_value_containing_null_is_not_an_is_null_predicate(self):
        self.assertEqual(
            _parse_args("locality = Nullarbor"),
            {"type": "equals", "key": "LOCALITY", "value": "Nullarbor"},
        )
        self.assertEqual(
            _parse_args("waterBody = Nullica"),
            {"type": "equals", "key": "WATER_BODY", "value": "Nullica"},
        )

    def test_value_starting_with_not_is_not_negated_or_changed(self):
        self.assertEqual(
            _parse_args("locality = not-recorded"),
            {"type": "equals", "key": "LOCALITY", "value": "not-recorded"},
        )

    def test_value_starting_with_in_is_not_an_in_predicate(self):
        self.assertEqual(
            _parse_args("institutionCode = inhs"),
            {"type": "equals", "key": "INSTITUTION_CODE", "value": "inhs"},
        )
        self.assertEqual(
            _parse_args("recordedBy = ingrid"),
            {"type": "equals", "key": "RECORDED_BY", "value": "ingrid"},
        )

    def test_value_containing_exclamation_mark_is_not_negated(self):
        self.assertEqual(
            _parse_args("locality = Hello!"),
            {"type": "equals", "key": "LOCALITY", "value": "Hello!"},
        )
