# -*- coding: utf-8 -*-

from bika.lims import api
from senaite.inhouse import logger

# Initial values of the SENAITE setup, as (setter, value)
INITIAL_SETTINGS = (
    # Who submits a result must not verify it
    ("setSelfVerificationEnabled", False),
    # Multiple verifications must come from different users
    ("setTypeOfmultiVerification", "self_multi_disabled"),
    ("setEnableGlobalAuditlog", True),
    ("setInvalidationReasonRequired", True),
)


def post_install(portal_setup):
    """Apply the initial settings when the add-on is installed
    """
    setup = api.get_senaite_setup()
    for setter, value in INITIAL_SETTINGS:
        logger.info("%s(%r)", setter, value)
        getattr(setup, setter)(value)
