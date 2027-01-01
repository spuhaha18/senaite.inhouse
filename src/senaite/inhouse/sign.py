# -*- coding: utf-8 -*-
"""Page to sign transitions and the redirections to it
"""

from urllib import urlencode

from bika.lims import api
from bika.lims.browser.workflow import RequestContextAware
from bika.lims.interfaces import IAnalysisRequest
from bika.lims.interfaces import IWorkflowActionAdapter
from bika.lims.workflow import doActionFor
from bika.lims.workflow import isTransitionAllowed
from plone.protect import CheckAuthenticator
from plone.protect import PostOnly
from Products.CMFCore.utils import getToolByName
from Products.Five.browser.pagetemplatefile import ViewPageTemplateFile
from senaite.app.listing.adapters.workflow import ListingWorkflowTransition
from senaite.core.browser.samples.invalidate_samples import \
    InvalidateSamplesView
from senaite.inhouse import approval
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
    def is_invalidation(self):
        return self.action == "invalidate"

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
        """Return the objects and the analyses that are verified with them
        """
        objects = list(self.objects)
        for obj in self.objects:
            if self.action in ("verify", "retest"):
                for related in signature.get_related(obj, self.action):
                    if related not in objects:
                        objects.append(related)
        return objects

    def sign(self, password):
        form = self.request.form
        reason = form.get("reason", "").strip()
        if self.is_invalidation and self.is_reason_required and not reason:
            raise signature.SignatureError(u"무효화 사유를 입력하십시오.")
        if form.get("digest") != self.digest:
            raise signature.SignatureError(
                u"서명할 내용이 바뀌었습니다. 아래 내용을 다시 확인하십시오.")
        signature.check_password(password)

        done, failed = [], []
        with signature.signing(self.action, reason):
            for obj in self.objects:
                count = len(signature.get_signatures(obj))
                if self.is_invalidation:
                    self.invalidate(obj, comment=reason)
                else:
                    doActionFor(obj, self.action)
                # May also be done by a previous one it depends on
                signed = len(signature.get_signatures(obj)) > count
                if not signed:
                    signed = not isTransitionAllowed(obj, self.action)
                (done if signed else failed).append(obj)

        if self.is_invalidation and form.get("notify"):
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

    def get_names(self, objects):
        return u", ".join(map(self.get_name, objects))

    def get_name(self, obj):
        if IAnalysisRequest.providedBy(obj):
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
                    "recipients": self.is_invalidation and u", ".join(
                        map(api.safe_unicode, self.get_recipients(obj))),
                }

    def get_results(self):
        """Return the analyses with their results
        """
        for obj in self.signed_objects:
            if not IAnalysisRequest.providedBy(obj):
                yield {
                    "sample": self.get_parent_id(obj),
                    "title": api.get_title(obj),
                    "result": obj.getFormattedResult(html=False),
                    "unit": obj.getUnit(),
                    "analyst": approval.get_fullname(
                        obj.getSubmittedBy() or ""),
                }


class InvalidateRedirect(InvalidateSamplesView):
    """Replaces the page of the core, that does not ask for a signature
    """

    def __call__(self):
        samples = self.get_samples()
        if not samples:
            return self.redirect(
                message=u"무효화할 수 있는 검체가 없습니다.", level="warning")
        return self.redirect(redirect_url=get_sign_url(
            "invalidate", samples, self.back_url))
