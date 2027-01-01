# -*- coding: utf-8 -*-

from bika.lims import api
from bika.lims.browser import ulocalized_time
from bika.lims.interfaces import IAnalysisRequest
from bika.lims.interfaces import IReceived
from plone.app.layout.viewlets import ViewletBase
from Products.Five.browser.pagetemplatefile import ViewPageTemplateFile
from senaite.core.browser.viewlets.sample.not_sampled import NotSampledViewlet
from senaite.inhouse import approval
from senaite.inhouse import corrections
from senaite.inhouse import notification
from senaite.inhouse import results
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
    button = signature.TITLES[approval.APPROVE]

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
        message = self.get_approval_message()
        if not self.pending:
            return message
        root = approval.get_root(
            self.context if self.changed
            else approval.get_origin(self.context))
        manager_id = approval.get_manager_id(root)
        problem = manager_id and notification.get_problem(manager_id)
        if problem:
            message += u" {} 이메일 알림은 보내지 못합니다.".format(problem)
        return message

    def get_approval_message(self):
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


class ResultApprovalViewlet(ViewletBase):
    """Tells whether the results are approved
    """
    index = ViewPageTemplateFile("templates/approval.pt")
    button = signature.TITLES[results.APPROVE]

    def update(self):
        super(ResultApprovalViewlet, self).update()
        self.entry = results.get_approval(self.context)
        self.pending = results.is_pending(self.context)

    def get_message(self):
        if self.entry:
            return u"결과 최종 승인: {} ({})".format(
                approval.get_fullname(self.entry["actor"]),
                ulocalized_time(self.entry["time"], long_format=True,
                                context=self.context, request=self.request))
        return u"결과 승인자가 결과를 승인해야 발행할 수 있습니다."

    def can_approve(self):
        return results.can_approve(self.context)

    def approve_url(self):
        return get_sign_url(
            results.APPROVE, [self.context], api.get_url(self.context))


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
        return {
            "target": get_target(self.context, obj),
            "meaning": item["meaning"],
            "signer": u"{} ({})".format(
                item["fullname"], api.safe_unicode(item["user_id"])),
            "time": ulocalized_time(
                item["time"], long_format=True,
                context=self.context, request=self.request),
            "reason": item["reason"],
        }


class CorrectionsViewlet(ViewletBase):
    """Lists the corrected results of a sample or worksheet
    """
    index = ViewPageTemplateFile("templates/corrections.pt")

    def get_corrections(self):
        items = []
        for obj in signature.get_analyses(self.context):
            for item in corrections.get_corrections(obj):
                info = dict(item)
                info["target"] = get_target(self.context, obj)
                info["user"] = u"{} ({})".format(
                    item["fullname"], api.safe_unicode(item["user_id"]))
                info["when"] = ulocalized_time(
                    item["time"], long_format=True,
                    context=self.context, request=self.request)
                items.append(info)
        return sorted(items, key=lambda item: item["time"])


def get_target(context, obj):
    """Return the name of an object that is shown in the page of the context
    """
    target = api.safe_unicode(api.get_title(obj))
    if obj == context or IAnalysisRequest.providedBy(context):
        return target
    parent_id = api.get_id(api.get_parent(obj))
    return u"{} {}".format(api.safe_unicode(parent_id), target)


class SessionViewlet(ViewletBase):
    """Renews the session while the user works

    The time of the automatic log-off counts from the login otherwise, because
    no page of the core calls the refresh view of the session plugin.
    """
    index = ViewPageTemplateFile("templates/session.pt")

    def get_seconds(self):
        session = api.get_tool("acl_users").get("session")
        if session is None or self.portal_state.anonymous():
            return 0
        if session.refresh_interval < 0:
            # Refused by the session plugin
            return 0
        return session.timeout
