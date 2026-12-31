# -*- coding: utf-8 -*-

from bika.lims import api
from bika.lims.browser import ulocalized_time
from bika.lims.interfaces import IReceived
from plone.app.layout.viewlets import ViewletBase
from plone.protect.utils import addTokenToUrl
from Products.Five.browser.pagetemplatefile import ViewPageTemplateFile
from senaite.core.browser.viewlets.sample.not_sampled import NotSampledViewlet
from senaite.inhouse import approval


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
        self.pending = (
            not self.entry
            and not IReceived.providedBy(self.context)
            and api.get_workflow_status_of(self.context) == "sample_due")

    def get_message(self):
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
        # Without the token, Plone asks for an additional confirmation
        return addTokenToUrl("{}/content_status_modify?workflow_action={}"
                             .format(api.get_url(self.context),
                                     approval.APPROVE))
