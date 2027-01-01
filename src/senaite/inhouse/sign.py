# -*- coding: utf-8 -*-
"""Page to sign transitions and the redirections to it
"""

from urllib import urlencode

from bika.lims import api
from bika.lims.browser.workflow import RequestContextAware
from bika.lims.interfaces import IAnalysisRequest
from bika.lims.interfaces import IWorkflowActionAdapter
from bika.lims.utils.analysisrequest import do_rejection
from bika.lims.utils.analysisrequest import get_rejection_email_recipients
from bika.lims.workflow import isTransitionAllowed
from plone.protect import CheckAuthenticator
from plone.protect import PostOnly
from Products.CMFCore.utils import getToolByName
from Products.CMFCore.WorkflowCore import WorkflowException
from Products.Five.browser.pagetemplatefile import ViewPageTemplateFile
from senaite.app.listing.adapters.workflow import ListingWorkflowTransition
from senaite.core.browser.samples.invalidate_samples import \
    InvalidateSamplesView
from senaite.inhouse import approval
from senaite.inhouse import corrections
from senaite.inhouse import logger
from senaite.inhouse import results
from senaite.inhouse import signature
from zope.interface import implementer


def get_sign_url(action, objects, back_url):
    query = urlencode([
        ("action", action),
        ("uids", ",".join(map(api.get_uid, objects))),
        ("came_from", back_url),
    ])
    return "{}/sign?{}".format(api.get_url(api.get_portal()), query)


@implementer(IWorkflowActionAdapter)
class SignAction(RequestContextAware):
    """Sends the actions of menus and listings to the page to sign
    """

    def __call__(self, action, objects):
        required = [obj for obj in objects
                    if signature.is_signature_required(obj, action)]
        if not required:
            # e.g. the sample, that is verified by its analyses
            return self.redirect(
                message=u"서명할 수 있는 항목이 없습니다.", level="warning")
        back_url = self.request.get_header("referer") or self.back_url
        return self.redirect(
            redirect_url=get_sign_url(action, required, back_url))


class SignListingTransition(ListingWorkflowTransition):
    """Sends the actions of listings that work without reloading to the page
    """
    sign_url = ""

    def do_transition(self, transition, chained_uids, failed_transitions,
                      **kw):
        if not signature.is_signature_required(self.context, transition):
            return super(SignListingTransition, self).do_transition(
                transition, chained_uids, failed_transitions, **kw)
        back_url = (self.request.get_header("referer")
                    or api.get_url(self.view.context))
        # The listing joins the uids of the urls it gets
        self.sign_url = get_sign_url(transition, [self.context], back_url)

    def get_redirect_url(self):
        return self.sign_url


class SignView(InvalidateSamplesView):
    """Asks for the password and performs the transitions
    """
    template = ViewPageTemplateFile("templates/sign.pt")
    error = u""

    @property
    def action(self):
        return self.request.form.get("action", "")

    @property
    def title(self):
        return signature.TITLES[self.action]

    @property
    def meaning(self):
        return signature.MEANINGS[self.action]

    @property
    def is_reason_asked(self):
        return self.action in ("invalidate", "retract", "reject")

    @property
    def has_samples(self):
        return any(map(IAnalysisRequest.providedBy, self.objects))

    def can_notify(self):
        """Return whether the action on samples can be notified by email
        """
        return self.has_samples and self.action in ("invalidate", "reject")

    def notify_by_default(self):
        if self.action == "invalidate":
            return True
        return api.get_senaite_setup().getNotifyOnSampleRejection()

    def get_predefined_reasons(self):
        if self.has_samples and self.action == "reject":
            return api.get_senaite_setup().getRejectionReasons()
        return []

    @property
    def came_from(self):
        url = self.request.form.get("came_from", "")
        portal_url = getToolByName(self.portal, "portal_url")
        if url and portal_url.isURLInPortal(url):
            return url
        return api.get_url(self.portal)

    def __call__(self):
        self.request.set("disable_border", True)
        form = self.request.form
        self.back_url = self.came_from
        if self.action not in signature.MEANINGS:
            return self.redirect(
                message=u"서명할 작업이 없습니다.", level="error")

        self.objects = self.get_objects()
        if not self.objects:
            return self.redirect(
                message=u"{}할 수 있는 항목이 없습니다.".format(self.title),
                level="warning")
        self.signed_objects = self.get_signed_objects()
        self.digest = signature.get_digest(self.signed_objects)

        if form.get("button_cancel"):
            return self.redirect(message=u"서명을 취소했습니다.")
        if form.get("button_sign"):
            PostOnly(self.request)
            CheckAuthenticator(self.request)
            # Do not leave it in the request, which may end up in a log
            password = form.pop("password", "")
            self.request.other.pop("password", None)
            try:
                return self.sign(password)
            except signature.SignatureError as exc:
                self.error = exc.message_text
        return self.template()

    def get_objects(self):
        objects = []
        for uid in self.uids:
            obj = api.get_object_by_uid(uid, default=None)
            if obj is None:
                continue
            if not signature.is_signature_required(obj, self.action):
                continue
            if isTransitionAllowed(obj, self.action):
                objects.append(obj)
        return objects

    def get_signed_objects(self):
        """Return the objects and the analyses that change with them
        """
        objects = list(self.objects)
        for obj in self.objects:
            for related in signature.get_related(obj, self.action):
                if related not in objects:
                    objects.append(related)
        return objects

    def sign(self, password):
        form = self.request.form
        other = api.safe_unicode(form.get("reason", "")).strip()
        selected = map(api.safe_unicode, form.get("reasons", []))
        reason = u", ".join(filter(None, selected + [other]))
        if self.is_reason_asked and not reason:
            if self.action != "invalidate" or self.is_reason_required:
                raise signature.SignatureError(
                    u"{} 사유를 입력하십시오.".format(self.title))
        if form.get("digest") != self.digest:
            raise signature.SignatureError(
                u"서명할 내용이 바뀌었습니다. 아래 내용을 다시 확인하십시오.")
        signature.check_password(password)

        done, failed = [], []
        with signature.signing(self.action, reason):
            for obj in self.objects:
                count = len(signature.get_signatures(obj))
                if self.action == "reject" and \
                        IAnalysisRequest.providedBy(obj):
                    obj.setRejectionReasons(
                        [{"selected": selected, "other": other}])
                    do_rejection(obj, notify=bool(form.get("notify")))
                else:
                    self.do_action(obj, reason)
                # May also be done by a previous one it depends on
                signed = len(signature.get_signatures(obj)) > count
                if not signed:
                    signed = not isTransitionAllowed(obj, self.action)
                (done if signed else failed).append(obj)

        if self.action == "invalidate" and form.get("notify"):
            for sample in done:
                self.send_invalidation_email(sample)
        if failed:
            self.add_status_message(
                u"처리하지 못한 항목: {}".format(self.get_names(failed)),
                level="warning")
        if not done:
            return self.redirect()
        return self.redirect(message=u"{} 서명 완료: {}".format(
            self.title, self.get_names(done)))

    def do_action(self, obj, reason):
        workflow = api.get_tool("portal_workflow")
        try:
            workflow.doActionFor(obj, self.action, comment=reason)
        except WorkflowException as exc:
            # e.g. already done together with a previous one
            logger.warning("%s of %s: %s", self.action, api.get_id(obj), exc)

    def get_names(self, objects):
        return u", ".join(map(self.get_name, objects))

    def get_name(self, obj):
        if signature.is_container(obj):
            return api.safe_unicode(api.get_id(obj))
        return u"{} {}".format(
            api.safe_unicode(self.get_parent_id(obj)),
            api.safe_unicode(api.get_title(obj)))

    def get_parent_id(self, analysis):
        return api.get_id(api.get_parent(analysis))

    def get_signer(self):
        user_id = api.get_current_user().getId()
        return u"{} ({})".format(
            approval.get_fullname(user_id), api.safe_unicode(user_id))

    def get_requests(self):
        """Return the samples with the contents of the request
        """
        for obj in self.objects:
            if IAnalysisRequest.providedBy(obj):
                yield {
                    "name": self.get_name(obj),
                    "fields": [(label, value) for label, value
                               in signature.get_sample_values(obj) if value],
                    "analyses": u", ".join(
                        api.safe_unicode(api.get_title(analysis))
                        for analysis in obj.getAnalyses(full_objects=True)),
                    "recipients": u", ".join(self.get_emails(obj)),
                    "changes": self.get_changes(obj),
                }

    def get_emails(self, sample):
        if self.action == "invalidate":
            return map(api.safe_unicode, self.get_recipients(sample))
        if self.action == "reject":
            return map(api.safe_unicode,
                       get_rejection_email_recipients(sample))
        return []

    def get_changes(self, sample):
        """Return the tests that were changed since the last approval
        """
        if self.action != approval.APPROVE:
            return []
        added, removed = approval.get_changed_tests(sample)
        changes = [(u"승인 후 추가된 시험", u", ".join(added)),
                   (u"승인 후 삭제된 시험", u", ".join(removed))]
        return [change for change in changes if change[1]]

    def get_results(self):
        """Return the analyses with their results
        """
        objects = self.signed_objects
        if self.action == results.APPROVE:
            objects = [analysis for sample in self.objects
                       for analysis in results.get_reported(sample)]
        for obj in objects:
            if not signature.is_container(obj):
                yield {
                    "sample": self.get_parent_id(obj),
                    "title": api.get_title(obj),
                    "result": obj.getFormattedResult(html=False),
                    "unit": obj.getUnit(),
                    "analyst": approval.get_fullname(
                        obj.getSubmittedBy() or ""),
                    "corrections": [
                        u"{label}: {old} → {new} ({fullname}, {reason})"
                        .format(**item)
                        for item in corrections.get_corrections(obj)],
                }


class InvalidateRedirect(InvalidateSamplesView):
    """Replaces the page of the core, that does not ask for a signature
    """
    action = "invalidate"

    def __call__(self):
        samples = [api.get_object_by_uid(uid, default=None)
                   for uid in self.uids]
        samples = [sample for sample in samples
                   if IAnalysisRequest.providedBy(sample)
                   and isTransitionAllowed(sample, self.action)]
        if not samples:
            return self.redirect(
                message=u"{}할 수 있는 검체가 없습니다.".format(
                    signature.TITLES[self.action]),
                level="warning")
        return self.redirect(redirect_url=get_sign_url(
            self.action, samples, self.back_url))


class RejectRedirect(InvalidateRedirect):
    action = "reject"
