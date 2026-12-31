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
from plone.browserlayer.utils import registered_layers
from senaite.inhouse.interfaces import ISenaiteInhouseLayer
from zope.component import adapter
from zope.interface import implementer

APPROVE = "approve_request"
# Id the "receive" transition asks the guard for, see `setuphandlers`
RECEIVE = "receive_request"

# Members can be selected as the manager of the requesting department
MANAGERS_GROUP = "RequestManagers"

# Role the selected manager gets on the sample. It only allows to view it.
MANAGER_ROLE = "ClientGuest"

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


def get_origin(sample):
    """Return the sample the approval has to be given for
    """
    while is_derived(sample):
        source = (sample.getParentAnalysisRequest()
                  or sample.getInvalidated()
                  or sample.getPrimaryAnalysisRequest())
        if not source:
            break
        sample = source
    return sample


def get_approval(sample):
    """Return the review history entry of the approval or None
    """
    if api.is_temporary(sample):
        return None
    for entry in api.get_review_history(get_origin(sample)):
        if entry.get("action") == APPROVE:
            return entry
    return None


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
    if is_derived(sample) or get_approval(sample):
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
            return get_approval(self.context) is not None
        return True

    def is_date_sampled_valid(self):
        """The core never receives a sample without the date it was taken
        """
        if self.context.getDateSampled():
            return True
        if self.context.getSamplingRequired():
            return False
        return not api.get_senaite_setup().getDateSampledRequired()
