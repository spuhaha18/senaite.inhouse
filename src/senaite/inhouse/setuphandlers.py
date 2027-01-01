# -*- coding: utf-8 -*-

from bika.lims import api
from Products.CMFCore.permissions import AccessContentsInformation
from Products.CMFCore.permissions import ListFolderContents
from Products.CMFCore.permissions import View
from senaite.core.api.workflow import get_workflow
from senaite.core.api.workflow import update_workflow
from senaite.core.catalog import SAMPLE_CATALOG
from senaite.core.permissions import TransitionReceiveSample
from senaite.core.workflow import SAMPLE_WORKFLOW
from senaite.inhouse import approval
from senaite.inhouse import logger

VIEW_PERMISSIONS = (View, AccessContentsInformation, ListFolderContents)

# Initial values of the SENAITE setup, as (setter, value)
INITIAL_SETTINGS = (
    # Who submits a result must not verify it
    ("setSelfVerificationEnabled", False),
    # Multiple verifications must come from different users
    ("setTypeOfmultiVerification", "self_multi_disabled"),
    ("setEnableGlobalAuditlog", True),
    ("setInvalidationReasonRequired", True),
    ("setDateSampledRequired", False),
)


def post_install(portal_setup):
    """Apply the initial settings when the add-on is installed
    """
    setup = api.get_senaite_setup()
    for setter, value in INITIAL_SETTINGS:
        logger.info("%s(%r)", setter, value)
        getattr(setup, setter)(value)
    setup_request_approval()


def post_uninstall(portal_setup):
    """Give the reception of samples back to the core
    """
    # The transition stays, so the approvals remain in the review history. Its
    # guard refuses it while the add-on is not installed.
    set_receive_guard("receive")


def upgrade_to_3(portal_setup):
    """Add the approval of requests and make the date sampled optional
    """
    api.get_senaite_setup().setDateSampledRequired(False)
    setup_request_approval()


def upgrade_to_4(portal_setup):
    """Ask for a new approval if the tests are changed
    """
    setup_request_approval()
    # Their current tests count as approved
    count = 0
    for brain in api.search({"portal_type": "AnalysisRequest"},
                            SAMPLE_CATALOG):
        sample = api.get_object(brain)
        if sample.getParentAnalysisRequest():
            continue
        if approval.get_approval(sample):
            approval.store_tests(sample)
            count += 1
    logger.info("Stored the approved tests of %s samples", count)


def setup_request_approval():
    """Create the group of managers and the transition to approve requests
    """
    groups = api.get_tool("portal_groups")
    if not groups.getGroupById(approval.MANAGERS_GROUP):
        groups.addGroup(approval.MANAGERS_GROUP, title="의뢰부서장")
    # Open the list of samples to them. The samples are not stored there, so
    # they only see those they have the local role for.
    samples = api.get_portal().samples
    samples.manage_setLocalRoles(
        approval.MANAGERS_GROUP, [approval.MANAGER_ROLE])
    samples.reindexObjectSecurity()

    # The folder of clients hides the samples from the managers. Lists extend
    # the existing roles.
    roles = [approval.MANAGER_ROLE]
    permissions = {permission: roles for permission in VIEW_PERMISSIONS}
    states = {
        state_id: {"permissions": permissions}
        for state_id in get_workflow(SAMPLE_WORKFLOW).states.objectIds()}
    for state_id in approval.APPROVAL_STATES:
        states[state_id]["transitions"] = [approval.APPROVE]

    update_workflow(
        SAMPLE_WORKFLOW,
        states=states,
        transitions={
            approval.APPROVE: {
                "title": "Approve request",
                "action": "Approve request",
                # remains in the same state
                "new_state": "",
                "guard": {
                    "guard_permissions": "",
                    "guard_roles": "",
                    "guard_expr": get_guard(approval.APPROVE),
                },
            },
        })
    set_receive_guard(approval.RECEIVE)


def set_receive_guard(guard_id):
    # The guard of the core demands a date sampled
    update_workflow(SAMPLE_WORKFLOW, transitions={
        "receive": {
            "guard": {
                "guard_permissions": TransitionReceiveSample,
                "guard_roles": "",
                "guard_expr": get_guard(guard_id),
            },
        },
    })


def get_guard(guard_id):
    return "python:here.guard_handler('{}')".format(guard_id)
