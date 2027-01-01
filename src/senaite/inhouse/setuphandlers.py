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
from senaite.inhouse import results

PROFILE = "profile-senaite.inhouse:default"

VIEW_PERMISSIONS = (View, AccessContentsInformation, ListFolderContents)

# Minutes without activity
AUTO_LOG_OFF = 15

# Initial values of the SENAITE setup, as (setter, value)
INITIAL_SETTINGS = (
    # Who submits a result must not verify it
    ("setSelfVerificationEnabled", False),
    # Multiple verifications must come from different users
    ("setTypeOfmultiVerification", "self_multi_disabled"),
    ("setEnableGlobalAuditlog", True),
    ("setInvalidationReasonRequired", True),
    ("setDateSampledRequired", False),
    ("setAutoLogOff", AUTO_LOG_OFF),
)


def post_install(portal_setup):
    """Apply the initial settings when the add-on is installed
    """
    setup = api.get_senaite_setup()
    for setter, value in INITIAL_SETTINGS:
        logger.info("%s(%r)", setter, value)
        getattr(setup, setter)(value)
    setup_request_approval()
    setup_result_approval()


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


def upgrade_to_5(portal_setup):
    """Add the settings and the final approval of results
    """
    for step in ("plone.app.registry", "controlpanel"):
        portal_setup.runImportStepFromProfile(PROFILE, step)
    setup_result_approval()


def upgrade_to_6(portal_setup):
    """Log off users after 15 minutes without activity
    """
    api.get_senaite_setup().setAutoLogOff(AUTO_LOG_OFF)


def add_group(group_id, title):
    groups = api.get_tool("portal_groups")
    if not groups.getGroupById(group_id):
        groups.addGroup(group_id, title=title)


def setup_result_approval():
    """Create the group of approvers and the transition to approve results
    """
    add_group(results.APPROVERS_GROUP, "결과 승인자")
    update_workflow(
        SAMPLE_WORKFLOW,
        states={results.STATE: {"transitions": [results.APPROVE]}},
        transitions={
            results.APPROVE: get_approve_transition(
                results.APPROVE, "Approve results"),
        })


def get_approve_transition(transition_id, title):
    return {
        "title": title,
        "action": title,
        # remains in the same state
        "new_state": "",
        "guard": {
            "guard_permissions": "",
            "guard_roles": "",
            "guard_expr": get_guard(transition_id),
        },
    }


def setup_request_approval():
    """Create the group of managers and the transition to approve requests
    """
    add_group(approval.MANAGERS_GROUP, "의뢰부서장")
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
            approval.APPROVE: get_approve_transition(
                approval.APPROVE, "Approve request"),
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
