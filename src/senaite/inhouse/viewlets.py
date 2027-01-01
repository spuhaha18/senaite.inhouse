# -*- coding: utf-8 -*-

from bika.lims import api
from bika.lims.browser import ulocalized_time
from bika.lims.interfaces import IAnalysisRequest
from bika.lims.interfaces import IReceived
from plone.app.layout.viewlets import ViewletBase
from Products.Five.browser.pagetemplatefile import ViewPageTemplateFile
from senaite.core.browser.viewlets.sample.not_sampled import NotSampledViewlet
from senaite.inhouse import approval
from senaite.inhouse import signature
from senaite.inhouse.sign import get_sign_url


class DateSampledViewlet(NotSampledViewlet):
    """Warns about a missing date only if it prevents the reception
    """

    def is_visible(self):
        if not super(DateSampledViewlet, self).is_visible():
            return False
        return not approval.SampleGuard(self.context).is_date_sampled_valid()


class ApprovalViewlet(ViewletBase):
    """Tells who has to approve the request or who did it
    """
    index = ViewPageTemplateFile("templates/approval.pt")

    def update(self):
        super(ApprovalViewlet, self).update()
        self.entry = approval.get_approval(self.context)
        status = api.get_workflow_status_of(self.context)
        self.added, self.removed = [], []
        if self.entry and status in approval.APPROVAL_STATES:
            self.added, self.removed = approval.get_changed_tests(
                self.context)
        self.changed = bool(self.added or self.removed)
        self.pending = self.changed or (
            not self.entry
            and not IReceived.providedBy(self.context)
            and status == "sample_due")

    def get_message(self):
        if self.changed:
            changes = []
            if self.added:
                changes.append(u"추가: {}".format(u", ".join(self.added)))
            if self.removed:
                changes.append(u"삭제: {}".format(u", ".join(self.removed)))
            manager_id = approval.get_manager_id(
                approval.get_root(self.context))
            return (
                u"승인 후 시험 목록이 바뀌었습니다({}). 의뢰부서장({})이 다시 "
                u"승인해야 접수, 결과 검토, 발행을 할 수 있습니다.").format(
                    u" / ".join(changes),
                    manager_id and approval.get_fullname(manager_id)
                    or u"미지정")
        if self.entry:
            return u"의뢰 승인: {} ({})".format(
                approval.get_fullname(self.entry["actor"]),
                ulocalized_time(self.entry["time"], long_format=True,
                                context=self.context, request=self.request))
        origin = approval.get_origin(self.context)
        manager_id = approval.get_manager_id(origin)
        if not manager_id:
            return u"의뢰부서장을 지정해야 승인하고 접수할 수 있습니다."
        return u"의뢰부서장({})이 승인해야 접수할 수 있습니다.".format(
            approval.get_fullname(manager_id))

    def can_approve(self):
        return self.pending and approval.can_approve(self.context)

    def approve_url(self):
        return get_sign_url(
            approval.APPROVE, [self.context], api.get_url(self.context))


class SignaturesViewlet(ViewletBase):
    """Lists the signatures of a sample or worksheet and its analyses
    """
    index = ViewPageTemplateFile("templates/signatures.pt")

    def get_signatures(self):
        items = []
        for obj in [self.context] + list(
                signature.get_analyses(self.context)):
            for item in signature.get_signatures(obj):
                items.append((item["time"], self.get_info(obj, item)))
        items.sort(key=lambda item: item[0])
        return [info for time, info in items]

    def get_info(self, obj, item):
        target = api.get_title(obj)
        if obj != self.context and not IAnalysisRequest.providedBy(
                self.context):
            target = "{} {}".format(api.get_id(api.get_parent(obj)), target)
        return {
            "target": api.safe_unicode(target),
            "meaning": item["meaning"],
            "signer": u"{} ({})".format(
                item["fullname"], api.safe_unicode(item["user_id"])),
            "time": ulocalized_time(
                item["time"], long_format=True,
                context=self.context, request=self.request),
            "reason": item["reason"],
        }
