# -*- coding: utf-8 -*-
"""Fields of the test request form

The requesting party and the requester are the Client and the Contact of the
sample, the test items its analyses. Receiver and date of receipt are recorded
by the "receive" transition.
"""

from archetypes.schemaextender.field import ExtensionField
from bika.lims.browser.widgets import DateTimeWidget
from bika.lims.browser.widgets import SelectionWidget
from Products.Archetypes.atapi import DisplayList
from Products.Archetypes.atapi import StringField
from Products.Archetypes.atapi import StringWidget
from Products.Archetypes.atapi import TextAreaWidget
from Products.CMFCore.permissions import View
from senaite.core.browser.fields.datetime import DateTimeField
from senaite.core.permissions import FieldEditClientSampleID
from senaite.inhouse import messageFactory as _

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


class ExtStringField(ExtensionField, StringField):
    pass


class ExtDateField(ExtensionField, DateTimeField):
    pass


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
    text("RequestManager", u"의뢰부서장"),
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
