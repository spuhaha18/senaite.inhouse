# -*- coding: utf-8 -*-
"""Electronic signatures

The transitions in `SIGNED_ACTIONS` only take place while their user has given
the password in the same request. The check is done by the workflow itself, so
it applies to each way of triggering them: forms, listings and the API.
"""

import hashlib

from bika.lims import api
from bika.lims.interfaces import IAnalysisRequest
from bika.lims.workflow import isTransitionAllowed
from BTrees.OOBTree import OOBTree
from DateTime import DateTime
from persistent.list import PersistentList
from persistent.mapping import PersistentMapping
from Products.CMFCore.WorkflowCore import WorkflowException
from senaite.core.interfaces import IWorksheet
from senaite.inhouse import approval
from senaite.inhouse import logger
from senaite.inhouse import request_form
from senaite.inhouse import results
from zope.annotation.interfaces import IAnnotations
from zope.globalrequest import getRequest

SIGNATURES_KEY = "senaite.inhouse.signatures"
CONTEXT_KEY = "senaite.inhouse.signing"
FAILURES_KEY = "senaite.inhouse.signature_failures"

# Wrong passwords in a row until the user cannot sign for a while
MAX_FAILURES = 5
LOCK_MINUTES = 15

APPROVE = approval.APPROVE
APPROVE_RESULTS = results.APPROVE
# No transition, signed by the form to correct results
CORRECT = "correct"

# Meaning of the signature, by action
MEANINGS = {
    APPROVE: u"의뢰 내용을 확인하고 승인함",
    "verify": u"시험 결과를 검토하고 승인함",
    "multi_verify": u"시험 결과를 검토하고 승인함",
    "retest": u"시험 결과를 검토하고 재시험을 지시함",
    APPROVE_RESULTS: u"검체의 시험 결과를 최종 승인함",
    CORRECT: u"저장된 결과를 정정함",
    "invalidate": u"검체의 결과를 무효화함",
    "retract": u"내용을 확인하고 철회함",
    "reject": u"내용을 확인하고 반려함",
}

TITLES = {
    APPROVE: u"의뢰 승인",
    "verify": u"결과 검토",
    "multi_verify": u"결과 검토",
    "retest": u"재시험",
    APPROVE_RESULTS: u"결과 최종 승인",
    "invalidate": u"무효화",
    "retract": u"철회",
    "reject": u"반려",
}

# The core verifies the retested result, so it must be signed as well
ANALYSIS_ACTIONS = (
    "verify",
    "multi_verify",
    "retest",
    "retract",
    "reject",
)

SIGNED_ACTIONS = {
    "AnalysisRequest": (
        APPROVE, APPROVE_RESULTS, "invalidate", "retract", "reject"),
    "Worksheet": ("retract", ),
    "Analysis": ANALYSIS_ACTIONS,
    "DuplicateAnalysis": ANALYSIS_ACTIONS,
    "ReferenceAnalysis": ANALYSIS_ACTIONS,
    "RejectAnalysis": ANALYSIS_ACTIONS,
}

# Actions the core triggers on related analyses as part of the signed one
CASCADES = {
    "retest": ("verify", ),
}


class SignatureRequired(WorkflowException):
    """The transition is refused, because it is not signed
    """
    def with_traceback(self, traceback):
        # CMFCore calls this to raise it again, but Python 2 does not have it
        return self


class SignatureError(Exception):
    """The signature is refused. `message_text` tells the user why.
    """
    def __init__(self, text):
        self.message_text = text
        super(SignatureError, self).__init__(text.encode("utf-8"))


def is_signature_required(obj, action):
    return action in SIGNED_ACTIONS.get(api.get_portal_type(obj), ())


def get_signatures(obj):
    """Return the signatures of the object, oldest first
    """
    return list(IAnnotations(obj).get(SIGNATURES_KEY, ()))


def check_password(password):
    """Raise an error unless it is the password of the current user

    Failures are stored, so the transaction must be committed in either case.
    """
    if not password:
        raise SignatureError(u"비밀번호를 입력하십시오.")

    user_id = api.get_current_user().getId()
    annotations = IAnnotations(api.get_portal())
    failures = annotations.get(FAILURES_KEY)
    if failures is None:
        failures = annotations[FAILURES_KEY] = OOBTree()

    now = DateTime()
    count, last = failures.get(user_id, (0, now))
    if (now - last) * 24 * 60 >= LOCK_MINUTES:
        count = 0
    if count >= MAX_FAILURES:
        logger.warning("Signature of %s refused: locked", user_id)
        raise SignatureError(
            u"비밀번호를 {}회 잘못 입력했습니다. {}분 뒤에 다시 시도하십시오."
            .format(MAX_FAILURES, LOCK_MINUTES))

    membership = api.get_tool("portal_membership")
    user = membership.testCurrentPassword(password)
    if not user or user.getId() != user_id:
        failures[user_id] = (count + 1, now)
        logger.warning("Signature of %s refused: wrong password (%s/%s)",
                       user_id, count + 1, MAX_FAILURES)
        raise SignatureError(u"비밀번호가 올바르지 않습니다.")

    if user_id in failures:
        del failures[user_id]


class signing(object):
    """Context manager that signs the transitions of the current user

    Must only be used after `check_password`.
    """

    def __init__(self, action, reason=u""):
        self.action = action
        self.actions = (action, ) + CASCADES.get(action, ())
        self.reason = api.safe_unicode(reason)
        self.user_id = api.get_current_user().getId()
        self.digests = {}

    def __enter__(self):
        IAnnotations(getRequest())[CONTEXT_KEY] = self
        return self

    def __exit__(self, *args):
        del IAnnotations(getRequest())[CONTEXT_KEY]

    def covers(self, action):
        user_id = api.get_current_user().getId()
        return action in self.actions and user_id == self.user_id


def get_signing():
    request = getRequest()
    if request is None:
        return None
    return IAnnotations(request).get(CONTEXT_KEY)


def before_transition(obj, event):
    """Refuse the transition if it has to be signed and is not
    """
    if not event.transition or not approval.is_installed():
        return
    action = event.transition.id
    if not is_signature_required(obj, action):
        return
    current = get_signing()
    if current is None or not current.covers(action):
        raise SignatureRequired("'{}' of {} requires a signature".format(
            action, api.get_id(obj)))
    # The transition may change what was signed, e.g. create retests
    current.digests[api.get_uid(obj)] = get_digest([obj])


def after_transition(obj, event):
    """Store the signature in the object
    """
    if not event.transition or not approval.is_installed():
        return
    action = event.transition.id
    if not is_signature_required(obj, action):
        return
    current = get_signing()
    add_signature(
        obj,
        user_id=current.user_id,
        time=event.status.get("time") or DateTime(),
        action=action,
        meaning=MEANINGS[current.action],
        reason=current.reason,
        state=event.new_state.id,
        digest=current.digests[api.get_uid(obj)])

    if action == APPROVE:
        approval.store_tests(obj)
    elif action == APPROVE_RESULTS:
        results.store_approval(obj)
    elif action == "invalidate" and obj.getRetest():
        # The retest starts with the approval of this sample
        approval.store_tests(obj.getRetest())


def add_signature(obj, **values):
    values["fullname"] = approval.get_fullname(values["user_id"])
    annotations = IAnnotations(obj)
    if SIGNATURES_KEY not in annotations:
        annotations[SIGNATURES_KEY] = PersistentList()
    annotations[SIGNATURES_KEY].append(PersistentMapping(values))


def sign_correction(analysis, changes, reason):
    """Store the signature of a correction in the analysis

    Must only be used after `check_password`.

    :param changes: key, old and new value of the corrected values
    """
    content = "\n".join([get_digest([analysis])] + map(repr, changes))
    add_signature(
        analysis,
        user_id=api.get_current_user().getId(),
        time=DateTime(),
        action=CORRECT,
        meaning=MEANINGS[CORRECT],
        reason=reason,
        state=api.get_workflow_status_of(analysis),
        digest=hashlib.sha256(content).hexdigest())


def get_analyses(obj):
    """Return the analyses of a sample or worksheet
    """
    if IAnalysisRequest.providedBy(obj):
        return obj.getAnalyses(full_objects=True)
    return obj.getAnalyses()


def is_container(obj):
    return IAnalysisRequest.providedBy(obj) or IWorksheet.providedBy(obj)


def get_related(obj, action):
    """Return the analyses the core transitions together with this object
    """
    related = []
    if is_container(obj):
        if action in ("retract", "reject"):
            related.extend(get_analyses(obj))
    else:
        if action in ("verify", "retest", "retract"):
            related.extend(obj.getDependencies(recursive=True))
        if action in ("retest", "retract", "reject"):
            related.extend(obj.getDependents(recursive=True))
    if action == "retest":
        action = "verify"
    return [item for item in related if isTransitionAllowed(item, action)]


def get_digest(objects):
    """Return a hash of what is being signed
    """
    parts = []
    for obj in objects:
        parts.append(api.get_uid(obj))
        if IAnalysisRequest.providedBy(obj):
            parts.extend(
                repr(value) for label, value in get_sample_values(obj))
        if is_container(obj):
            parts.extend(sorted(
                "{} {}".format(api.get_uid(analysis), get_result(analysis))
                for analysis in get_analyses(obj)))
        else:
            parts.append(get_result(obj))
    return hashlib.sha256("\n".join(parts)).hexdigest()


def get_sample_values(sample):
    """Return the labels and values of the test request
    """
    values = []
    for name in ("RequestOrigin", "ProjectCode", "ProjectShortName"):
        values.append(get_field_value(sample, name))
    for field in request_form.FIELDS:
        values.append(get_field_value(sample, field.getName()))
    return values


def get_field_value(sample, name):
    field = sample.getField(name)
    value = field.get(sample)
    vocabulary = field.Vocabulary(sample)
    if value and vocabulary:
        value = vocabulary.getValue(value) or value
    elif hasattr(value, "strftime"):
        value = value.strftime("%Y-%m-%d")
    return field.widget.label.default, api.safe_unicode(value or u"")


def get_result(analysis):
    return repr((analysis.getResult(), analysis.getUnit(),
                 analysis.getResultCaptureDate()))
