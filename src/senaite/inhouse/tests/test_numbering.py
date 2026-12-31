# -*- coding: utf-8 -*-

import unittest

from senaite.inhouse.numbering import get_prefix
from senaite.inhouse.numbering import make_number
from senaite.inhouse.numbering import NumberingError


class TestNumbering(unittest.TestCase):

    def test_formats(self):
        self.assertEqual(
            get_prefix("internal", " abc01 ", "", 2026), "AN-ABC01")
        self.assertEqual(
            get_prefix("internal", "AB-01", "", 2026), "AN-AB-01")
        self.assertEqual(get_prefix("factory", "", "", 2026), "AN-FACT2026")
        self.assertEqual(get_prefix("precode", None, "demo", 2026), "AN-DEMO")
        self.assertEqual(make_number("AN-DEMO", 7), "AN-DEMO-0007")

    def test_refused(self):
        for origin, code, name in (
                ("", "ABC01", ""),
                (None, None, None),
                ("other", "ABC01", ""),
                ("internal", "", "DEMO"),
                ("internal", "A B", ""),
                ("internal", "-AB", ""),
                ("internal", u"과제", ""),
                ("internal", "FACT2026", ""),
                ("precode", "", "DEM"),
                ("precode", "", "DEMOS"),
                ("precode", "", u"가나다라"),
                ("precode", "ABC01", "DEMO")):
            with self.assertRaises(NumberingError):
                get_prefix(origin, code, name, 2026)


if __name__ == "__main__":
    unittest.main()
