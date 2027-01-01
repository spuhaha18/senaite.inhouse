# -*- coding: utf-8 -*-
"""Emails to the managers that have to approve a request

The samples a request changes are checked when its transaction is committed, so
a manager gets one email for all of them. It is sent afterwards in a thread: a
mail server that does not answer must not prevent or delay the registration.
"""

import hashlib
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr
from email.utils import formatdate
from email.utils import make_msgid
from threading import Thread

import transaction
from Acquisition import aq_base
from bika.lims import api
from bika.lims.interfaces import IAnalysisRequest
from senaite.inhouse import approval
from senaite.inhouse import logger
from zope.annotation.interfaces import IAnnotations

# Annotation with a hash of the last request for approval that was sent
NOTIFIED_KEY = "senaite.inhouse.approval_notified"

SUBJECT = u"[LIMS] 시험의뢰 승인 요청 {}건"
TEXT = u"""{manager} 님,

아래 시험의뢰의 승인이 필요합니다. 검체 화면에서 '의뢰 승인'을 눌러 주십시오.

{samples}

이 메일은 LIMS에서 자동으로 보냈습니다.
"""


class Pending(object):
    """Samples to check at the end of the transaction
    """
    def __init__(self):
        # By the id of the object, as new ones do not have their number yet
        self.samples = {}

    def __call__(self):
        try:
            for message in get_messages(self.samples.values()):
                transaction.get().addAfterCommitHook(send, message)
        except Exception:
            # An error here would undo the work of the user
            logger.exception("Cannot prepare the requests for approval")


def check(sample):
    """Notify the manager at the end of the transaction if necessary
    """
    if not approval.is_installed():
        return
    current = transaction.get()
    for hook, args, kw in current.getBeforeCommitHooks():
        if isinstance(hook, Pending):
            pending = hook
            break
    else:
        pending = Pending()
        current.addBeforeCommitHook(pending)
    pending.samples[id(aq_base(sample))] = sample


def analysis_changed(analysis, event):
    """A test was added to or removed from a sample
    """
    sample = event.newParent or event.oldParent
    if IAnalysisRequest.providedBy(sample):
        check(sample)


def needs_approval(sample):
    if api.get_workflow_status_of(sample) not in approval.APPROVAL_STATES:
        return False
    if approval.get_approval(sample):
        return approval.needs_reapproval(sample)
    return not approval.is_derived(sample)


def get_problem(manager_id):
    """Return why the manager cannot be notified or None
    """
    if not get_sender()[1] or not api.get_tool("MailHost").smtp_host:
        return u"메일 서버가 설정되지 않아"
    if not get_email(manager_id):
        return u"의뢰부서장의 이메일 주소가 없어"
    return None


def get_sender():
    return (api.get_registry_record("plone.email_from_name") or u"",
            api.get_registry_record("plone.email_from_address") or "")


def get_email(user_id):
    member = api.get_tool("portal_membership").getMemberById(user_id)
    return member.getProperty("email", "") if member else ""


def get_messages(samples):
    """Return the emails for the samples and remember them as notified
    """
    by_manager = {}
    for sample in samples:
        if sample.getId() not in api.get_parent(sample).objectIds():
            # Removed in the meantime or only used by the form to add samples
            continue
        sample = approval.get_root(sample)
        manager_id = approval.get_manager_id(sample)
        if not manager_id or not needs_approval(sample):
            continue
        tests = repr(sorted(approval.get_tests(sample)))
        if not approval.get_approval(sample):
            # Only the sample counts before its first approval
            tests = ""
        digest = hashlib.sha256(manager_id + tests).hexdigest()
        annotations = IAnnotations(sample)
        if annotations.get(NOTIFIED_KEY) == digest:
            continue
        problem = get_problem(manager_id)
        if problem:
            logger.warning("No email to %s for %s: %s", manager_id,
                           api.get_id(sample), problem.encode("utf-8"))
            continue
        annotations[NOTIFIED_KEY] = digest
        by_manager.setdefault(manager_id, {})[api.get_id(sample)] = sample

    for manager_id, found in by_manager.items():
        yield get_message(
            manager_id, [found[key] for key in sorted(found)])


def get_message(manager_id, samples):
    lines = []
    for sample in samples:
        kind = u"시험 목록 변경에 따른 재승인" \
            if approval.get_approval(sample) else u"새 의뢰"
        lines.append(u"- {} ({})\n  {}".format(
            api.safe_unicode(api.get_id(sample)), kind,
            api.safe_unicode(api.get_url(sample))))
    text = TEXT.format(
        manager=approval.get_fullname(manager_id), samples=u"\n".join(lines))
    name, address = get_sender()
    message = MIMEText(text.encode("utf-8"), "plain", "utf-8")
    message["Subject"] = Header(SUBJECT.format(len(samples)), "utf-8")
    message["From"] = formataddr((str(Header(name, "utf-8")), str(address)))
    message["To"] = str(get_email(manager_id))
    message["Date"] = formatdate(localtime=True)
    message["Message-Id"] = make_msgid()
    # The thread must not use the database
    mailer = api.get_tool("MailHost")._makeMailer()
    return mailer, str(address), message["To"], message.as_string()


def send(success, mailer, sender, recipient, text):
    if not success:
        return
    thread = Thread(target=deliver, args=(mailer, sender, recipient, text))
    thread.daemon = True
    thread.start()


def deliver(mailer, sender, recipient, text):
    try:
        mailer.send(sender, [recipient], text)
        logger.info("Sent a request for approval to %s", recipient)
    except Exception:
        logger.exception("Cannot send a request for approval to %s", recipient)
