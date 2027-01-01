# -*- coding: utf-8 -*-
"""Fields of the test request form

The requesting party and the requester are the Client and the Contact of the
sample, the test items its analyses. The test registration number of the form is
the sample number. Receiver and date of receipt are recorded
by the "receive" transition.
"""

from bika.lims import api
from bika.lims.browser.widgets import DateTimeWidget
from bika.lims.browser.widgets import SelectionWidget
from Products.Archetypes.atapi import DisplayList
from Products.Archetypes.atapi import StringField
from Products.Archetypes.atapi import StringWidget
from Products.Archetypes.atapi import TextAreaWidget
from Products.CMFCore.permissions import View
from senaite.core.api.workflow import get_workflow
from senaite.core.browser.fields.datetime import DateTimeField
from senaite.core.permissions import FieldEditClientSampleID
from senaite.core.workflow import SAMPLE_WORKFLOW
from senaite.inhouse import approval
from senaite.inhouse import messageFactory as _
from senaite.inhouse import notification
from senaite.inhouse.fields import LockableField

EMPTY = (("", u"선택하십시오"), )

STORAGE_OTHER = "other"
STORAGE_CONDITIONS = DisplayList(EMPTY + (
    ("room", u"실온"),
    ("refrigerated", u"냉장"),
    ("frozen", u"냉동(-60℃)"),
    (STORAGE_OTHER, u"기타"),
))

AFTER_TEST = DisplayList(EMPTY + (
    ("dispose", u"폐기"),
    ("store", u"보관"),
    ("return", u"수거"),
))


class RequestField(LockableField):
    """Field that cannot be changed once the request is approved
    """

    def is_locked(self, instance):
        return approval.get_approval(instance) is not None

    def set(self, instance, value, **kw):
        if approval.is_derived(instance):
            # Gets the values of the approved sample
            super(LockableField, self).set(instance, value, **kw)
        else:
            super(RequestField, self).set(instance, value, **kw)


class ExtStringField(RequestField, StringField):
    pass


class ExtDateField(RequestField, DateTimeField):
    pass


class ManagerField(ExtStringField):
    """Holds the id of the user that has to approve the request
    """

    def is_locked(self, instance):
        # Another one may have to approve the changed tests
        return super(ManagerField, self).is_locked(instance) \
            and not approval.needs_reapproval(instance)

    def Vocabulary(self, content_instance=None):
        user_ids = set(approval.get_manager_ids())
        if content_instance is not None:
            # may not be a member of the group anymore
            user_ids.add(self.get_stored(content_instance))
        users = [(user_id, approval.get_fullname(user_id))
                 for user_id in user_ids if user_id]
        users.sort(key=lambda user: user[1])
        return DisplayList(EMPTY + tuple(users))

    def set(self, instance, value, **kw):
        previous = self.get_stored(instance)
        super(ManagerField, self).set(instance, value, **kw)
        value = self.get_stored(instance)
        if previous and previous != value:
            self.update_role(instance, previous, False)
        if value:
            self.update_role(instance, value, True)
        if previous != value:
            notification.check(instance)

    def update_role(self, instance, user_id, grant):
        """Let the manager view the sample, or no longer
        """
        roles = set(instance.get_local_roles_for_userid(user_id))
        roles.discard(approval.MANAGER_ROLE)
        if grant:
            roles.add(approval.MANAGER_ROLE)
        if roles:
            instance.manage_setLocalRoles(user_id, list(roles))
        else:
            instance.manage_delLocalRoles([user_id])
        # Samples from before the approval existed do not know the role yet
        if not api.is_temporary(instance):
            get_workflow(SAMPLE_WORKFLOW).updateRoleMappingsFor(instance)

    def validate(self, value, instance, errors=None, **kw):
        if value and value != self.get_stored(instance):
            if value not in approval.get_manager_ids():
                return u"의뢰부서장 그룹에 등록된 사용자를 선택하십시오."
        return super(ManagerField, self).validate(
            value, instance, errors, **kw)


def make_field(factory, widget, name, label, description=u"", **kw):
    """Create a sample field that is shown in the add form and the header
    """
    widget_options = kw.pop("widget_options", {})
    return factory(
        name,
        read_permission=View,
        write_permission=FieldEditClientSampleID,
        widget=widget(
            label=_("label_" + name, default=label),
            description=description and _(
                "description_" + name, default=description),
            render_own_label=True,
            visible={
                "add": "edit",
                "secondary": "disabled",
                "header_table": "visible",
            },
            **widget_options),
        **kw)


def text(name, label, description=u""):
    return make_field(ExtStringField, StringWidget, name, label, description,
                      widget_options={"size": 20})


def area(name, label, description=u""):
    return make_field(ExtStringField, TextAreaWidget, name, label,
                      description, widget_options={"rows": 3})


def date(name, label, description=u""):
    return make_field(ExtDateField, DateTimeWidget, name, label, description,
                      widget_options={"show_time": False})


def choice(name, label, vocabulary, description=u""):
    return make_field(ExtStringField, SelectionWidget, name, label,
                      description, vocabulary=vocabulary,
                      widget_options={"format": "select"})


FIELDS = [
    text("StudyNumber", u"시험번호", u"없으면 NA를 입력합니다."),
    text("StudyTitle", u"시험명"),
    text("RequestDepartment", u"의뢰부서"),
    make_field(ManagerField, SelectionWidget, "RequestManager", u"의뢰부서장",
               u"이 사용자가 승인해야 검체를 접수할 수 있습니다.",
               widget_options={"format": "select"}),
    date("RequestDate", u"의뢰일자"),
    text("ManufacturingNumber", u"제조번호",
         u"Batch No. 또는 Lot No. 없으면 NA를 입력합니다."),
    date("ManufacturingDate", u"제조일자", u"없으면 비워 둡니다."),
    text("ManufacturingAmount", u"제조수량",
         u"해당 배치의 전체 제조 수량 또는 무게"),
    text("SampleAmount", u"검체수량", u"전달하는 수량 또는 양"),
    area("SampleInformation", u"검체정보",
         u"과제 진행 단계, 물질 코드, 조제 방법과 농도, 주의사항 등"),
    area("RequestPurpose", u"시험목적"),
    choice("StorageCondition", u"검체 보관 조건", STORAGE_CONDITIONS),
    text("StorageConditionOther", u"기타 보관 조건",
         u"보관 조건이 '기타'이면 입력합니다."),
    choice("SampleAfterTest", u"시험 후 검체", AFTER_TEST),
    date("ResultDeadline", u"결과 통보 기한", u"없으면 비워 둡니다."),
]

# The form asks for "NA" where a text does not apply. Dates cannot hold "NA".
OPTIONAL = ("ManufacturingDate", "StorageConditionOther", "ResultDeadline")


def get_missing(record):
    """Return the labels of the mandatory fields the record has no value for
    """
    missing = [
        field.widget.label.default for field in FIELDS
        if field.getName() not in OPTIONAL
        and not has_value(record.get(field.getName()))]
    if record.get("StorageCondition") == STORAGE_OTHER:
        if not has_value(record.get("StorageConditionOther")):
            missing.append(u"기타 보관 조건")
    return missing


def has_value(value):
    if hasattr(value, "strip"):
        value = value.strip()
    return bool(value)
