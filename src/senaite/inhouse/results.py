# -*- coding: utf-8 -*-
"""Final approval of the results before they are published

Only applies if it is enabled in the settings. The approval is a workflow
transition that keeps the sample in the state "verified". It is valid for the
results it was given for: changing them makes another one necessary.
"""

import hashlib

from bika.lims import api
from bika.lims.browser.workflow.analysisrequest import \
    WorkflowActionPublishAdapter
from bika.lims.interfaces import IAnalysisRequest
from bika.lims.interfaces import IGuardAdapter
from senaite.impress.storage import PdfReportStorageAdapter
from senaite.inhouse import approval
from senaite.inhouse import settings
from zope.annotation.interfaces import IAnnotations
from zope.component import adapter
from zope.interface import implementer

APPROVE = "approve_results"

# Members can give the final approval
APPROVERS_GROUP = "ResultApprovers"

# State the results are approved in
STATE = "verified"

# Annotation with the hash of the approved results and the approval
RESULTS_KEY = "senaite.inhouse.approved_results"

# The analyses in these states are not reported
IGNORED_STATES = ("retracted", "rejected", "cancelled")


def get_reported(sample):
    """Return the analyses of the sample that count
    """
    return [analysis for analysis in sample.getAnalyses(full_objects=True)
            if api.get_workflow_status_of(analysis) not in IGNORED_STATES]


def get_digest(sample):
    parts = [
        repr((api.get_uid(analysis), analysis.getResult(),
              analysis.getDetectionLimitOperand(), analysis.getUnit(),
              analysis.getUncertainty()))
        for analysis in get_reported(sample)]
    return hashlib.sha256("\n".join(sorted(parts))).hexdigest()


def store_approval(sample):
    """Remember the approved results
    """
    IAnnotations(sample)[RESULTS_KEY] = get_digest(sample)


def get_approval(sample):
    """Return the review history entry of the valid approval or None
    """
    while sample:
        approved = IAnnotations(sample).get(RESULTS_KEY)
        if approved and approved == get_digest(sample):
            for entry in api.get_review_history(sample):
                if entry.get("action") == APPROVE:
                    return entry
        # The approval of a sample includes its partitions
        sample = sample.getParentAnalysisRequest()
    return None


def is_pending(sample):
    """Return whether the results have to be approved to publish them
    """
    return settings.is_result_approval_enabled() \
        and api.get_workflow_status_of(sample) == STATE \
        and get_approval(sample) is None


def get_approver_ids():
    group = api.get_tool("portal_groups").getGroupById(APPROVERS_GROUP)
    return group.getGroupMemberIds() if group else []


def can_approve(sample):
    """Return whether the current user can approve the results
    """
    if not is_pending(sample) or approval.needs_reapproval(sample):
        return False
    user_id = api.get_current_user().getId()
    if not user_id or user_id not in get_approver_ids():
        return False
    for analysis in get_reported(sample):
        if user_id == analysis.getSubmittedBy():
            return False
        if user_id in (analysis.getVerificators() or ()):
            return False
    return True


def get_publish_error(sample):
    """Return why the sample must not be published or None
    """
    if api.get_workflow_status_of(sample) == "published":
        # Was approved before
        return None
    if approval.needs_reapproval(sample):
        return u"바뀐 시험 목록을 의뢰부서장이 승인해야 발행할 수 있습니다."
    if is_pending(sample):
        return u"결과 승인자가 결과를 승인해야 발행할 수 있습니다."
    return None


def get_publish_errors(uids):
    errors = []
    for uid in uids:
        sample = api.get_object_by_uid(uid)
        error = get_publish_error(sample)
        if error:
            errors.append(u"{}: {}".format(
                api.safe_unicode(api.get_id(sample)), error))
    return errors


@implementer(IGuardAdapter)
@adapter(IAnalysisRequest)
class ResultsGuard(object):

    def __init__(self, context):
        self.context = context

    def guard(self, action):
        if action == APPROVE:
            return approval.is_installed() and can_approve(self.context)
        if action == "publish" and approval.is_installed():
            return get_publish_error(self.context) is None
        return True


class PublishAction(WorkflowActionPublishAdapter):
    """Tells the reason instead of opening the page to publish
    """

    def __call__(self, action, uids):
        errors = get_publish_errors(uids)
        if errors:
            return self.redirect(message=u" ".join(errors), level="warning")
        return super(PublishAction, self).__call__(action, uids)


class ReportStorage(PdfReportStorageAdapter):
    """Does not create reports of samples that must not be published
    """

    def store(self, pdf, html, uids, metadata=None):
        errors = get_publish_errors(uids)
        if errors:
            raise ValueError(u" ".join(errors).encode("utf-8"))
        return super(ReportStorage, self).store(
            pdf, html, uids, metadata=metadata)
