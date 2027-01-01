# -*- coding: utf-8 -*-
"""Approval of the test request by the manager of the requesting department

The approval is a workflow transition that keeps the sample in the state "due".
Its author and time are therefore part of the review history and of the audit
log. Without it, the sample cannot be received.
"""

from bika.lims import api
from bika.lims.interfaces import IAnalysisRequest
from bika.lims.interfaces import IAnalysisRequestPartition
from bika.lims.interfaces import IAnalysisRequestRetest
from bika.lims.interfaces import IAnalysisRequestSecondary
from bika.lims.interfaces import IGuardAdapter
from bika.lims.interfaces.analysis import IRequestAnalysis
from persistent.mapping import PersistentMapping
from plone.browserlayer.utils import registered_layers
from senaite.inhouse.interfaces import ISenaiteInhouseLayer
from zope.annotation.interfaces import IAnnotations
from zope.component import adapter
from zope.interface import implementer

APPROVE = "approve_request"
# Id the "receive" transition asks the guard for, see `setuphandlers`
RECEIVE = "receive_request"

# Members can be selected as the manager of the requesting department
MANAGERS_GROUP = "RequestManagers"

# Role the selected manager gets on the sample. It only allows to view it.
MANAGER_ROLE = "ClientGuest"

# States the request can be approved in, again if its tests are changed
APPROVAL_STATES = (
    "sample_due",
    "sample_received",
    "to_be_verified",
    "verified",
)

# Annotation with the tests that were approved
TESTS_KEY = "senaite.inhouse.approved_tests"

# Samples that derive from another one, with its number and approval
DERIVED = (
    IAnalysisRequestPartition,
    IAnalysisRequestRetest,
    IAnalysisRequestSecondary,
)


def is_installed():
    return ISenaiteInhouseLayer in registered_layers()


def is_derived(sample):
    return any(iface.providedBy(sample) for iface in DERIVED)


def get_source(sample):
    """Return the sample this one derives from or None
    """
    if not is_derived(sample):
        return None
    return (sample.getParentAnalysisRequest()
            or sample.getInvalidated()
            or sample.getPrimaryAnalysisRequest())


def get_origin(sample):
    """Return the sample the approval has to be given for
    """
    source = get_source(sample)
    while source:
        sample = source
        source = get_source(sample)
    return sample


def get_root(sample):
    """Return the sample the partition belongs to or the sample itself
    """
    parent = sample.getParentAnalysisRequest()
    while parent:
        sample = parent
        parent = sample.getParentAnalysisRequest()
    return sample


def get_approval(sample):
    """Return the review history entry of the approval or None
    """
    if api.is_temporary(sample):
        return None
    # A retest or secondary sample has an own one if its tests were changed
    for obj in (get_root(sample), get_origin(sample)):
        for entry in api.get_review_history(obj):
            if entry.get("action") == APPROVE:
                return entry
    return None


def get_tests(sample):
    """Return the titles of the tests of the sample by keyword

    Includes those of its partitions. Rejected and retracted tests count as
    well, so only adding and removing tests changes the result.
    """
    root = get_root(sample)
    tests = {}
    for obj in [root] + root.getDescendants(all_descendants=True):
        for analysis in obj.objectValues():
            if IRequestAnalysis.providedBy(analysis):
                title = api.safe_unicode(api.get_title(analysis))
                tests[analysis.getKeyword()] = title
    return tests


def store_tests(sample):
    """Remember the current tests of the sample as the approved ones
    """
    root = get_root(sample)
    IAnnotations(root)[TESTS_KEY] = PersistentMapping(get_tests(root))


def get_changed_tests(sample):
    """Return the titles of the tests added and removed since the approval
    """
    if api.is_temporary(sample):
        return [], []
    sample = root = get_root(sample)
    approved = IAnnotations(root).get(TESTS_KEY)
    while approved is None:
        source = get_source(sample)
        if not source:
            return [], []
        sample = get_root(source)
        approved = IAnnotations(sample).get(TESTS_KEY)

    tests = get_tests(root)
    added = [tests[key] for key in tests if key not in approved]
    removed = []
    if sample == root:
        removed = [approved[key] for key in approved if key not in tests]
    # Others may use a part of the tests that were approved for their source
    return sorted(added), sorted(removed)


def needs_reapproval(sample):
    return any(get_changed_tests(sample))


def get_manager_id(sample):
    field = sample.getField("RequestManager")
    return field.get(sample) if field else ""


def get_manager_ids():
    group = api.get_tool("portal_groups").getGroupById(MANAGERS_GROUP)
    return group.getGroupMemberIds() if group else []


def get_fullname(user_id):
    member = api.get_tool("portal_membership").getMemberById(user_id)
    name = member.getProperty("fullname") if member else ""
    return api.safe_unicode(name or user_id)


def is_requester(user_id, creator_id, contact):
    """Return whether the user registers the request or is its contact
    """
    contact = contact and api.get_object(contact, default=None)
    contact_id = contact.getUsername() if contact else None
    return user_id in (creator_id, contact_id)


def can_approve(sample):
    """Return whether the current user can approve the request
    """
    if sample.getParentAnalysisRequest():
        # Given for the whole sample
        return False
    if get_approval(sample):
        if not needs_reapproval(sample):
            return False
    elif is_derived(sample):
        return False
    user_id = api.get_current_user().getId()
    if not user_id or user_id != get_manager_id(sample):
        return False
    if user_id not in get_manager_ids():
        return False
    return not is_requester(user_id, sample.Creator(), sample.getContact())


@implementer(IGuardAdapter)
@adapter(IAnalysisRequest)
class SampleGuard(object):

    def __init__(self, context):
        self.context = context

    def guard(self, action):
        if action == APPROVE:
            return is_installed() and can_approve(self.context)
        if action == RECEIVE and not self.is_date_sampled_valid():
            return False
        if action in ("receive", RECEIVE) and is_installed():
            if get_approval(self.context) is None:
                return False
            return not needs_reapproval(self.context)
        if action == "publish" and is_installed():
            return not needs_reapproval(self.context)
        return True

    def is_date_sampled_valid(self):
        """The core never receives a sample without the date it was taken
        """
        if self.context.getDateSampled():
            return True
        if self.context.getSamplingRequired():
            return False
        return not api.get_senaite_setup().getDateSampledRequired()


@implementer(IGuardAdapter)
@adapter(IRequestAnalysis)
class AnalysisGuard(object):
    """Refuses to verify results until changed tests are approved
    """

    def __init__(self, context):
        self.context = context

    def guard(self, action):
        if action in ("verify", "multi_verify", "retest") and is_installed():
            return not needs_reapproval(self.context.getRequest())
        return True
