# -*- coding: utf-8 -*-
"""Runs all tests in a new site, see README.md

Must only be started with an empty database: it creates a site and users.
"""

import sys
import unittest

from senaite.inhouse.tests import base
from senaite.inhouse.tests import test_numbering
from senaite.inhouse.tests import test_workflow

base.setup(app)  # noqa: F821, given by "bin/instance run"
loader = unittest.defaultTestLoader
suite = unittest.TestSuite(
    map(loader.loadTestsFromModule, [test_numbering, test_workflow]))
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.stdout.flush()
sys.exit(0 if result.wasSuccessful() else 1)
