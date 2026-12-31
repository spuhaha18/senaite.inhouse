# -*- coding: utf-8 -*-
"""Request origin fields and numbering of samples
"""

from datetime import datetime

import pytz
from archetypes.schemaextender.interfaces import IBrowserLayerAwareExtender
from archetypes.schemaextender.interfaces import IOrderableSchemaExtender
from archetypes.schemaextender.interfaces import ISchemaModifier
from bika.lims import api
from bika.lims.browser.widgets import SelectionWidget
from bika.lims.adapters.widgetvisibility import SamplingFieldsVisibility
from bika.lims.interfaces import IAddSampleRecordsValidator
from bika.lims.interfaces import IAnalysisRequest
from Products.Archetypes.atapi import DisplayList
from Products.Archetypes.atapi import StringField
from Products.Archetypes.atapi import StringWidget
from Products.CMFCore.permissions import View
from senaite.core.idserver.idserver import make_storage_key
from senaite.core.interfaces import IIdServer
from senaite.core.interfaces import INumberGenerator
from senaite.core.permissions import FieldEditClientSampleID
from senaite.inhouse import approval
from senaite.inhouse import messageFactory as _
from senaite.inhouse import numbering
from senaite.inhouse import request_form
from senaite.inhouse.fields import LockableField
from senaite.inhouse.interfaces import ISenaiteInhouseLayer
from zope.component import adapter
from zope.component import getUtility
from zope.interface import implementer

def get_year():
    """Return the current year in the time zone of the site
    """
    # The clock of the container is in UTC, nine hours behind Korea
    zone = api.get_registry_record("plone.portal_timezone") or "Asia/Seoul"
    return datetime.now(pytz.timezone(zone)).year


class NumberingField(LockableField, StringField):
    """Field the sample number is built from

    The value can no longer be changed once the sample has its number,
    otherwise both would contradict each other.
    """

    def is_locked(self, instance):
        if api.is_temporary(instance):
            return False
        return bool(self.get_stored(instance))

    def clean(self, value):
        return (value or "").strip()

    def set(self, instance, value, **kw):
        super(NumberingField, self).set(instance, self.clean(value), **kw)


class ProjectField(NumberingField):

    def clean(self, value):
        return numbering.normalize(value).encode("utf-8")


class ProjectCodeField(ProjectField):

    def is_locked(self, instance):
        # The code is not part of the number of samples requested before the
        # project got it, so it can be filled in later
        origin = instance.getField("RequestOrigin")
        if origin and origin.get_stored(instance) == numbering.PRECODE:
            return False
        return super(ProjectCodeField, self).is_locked(instance)

    def validate(self, value, instance, errors=None, **kw):
        # Also covers codes that are filled in after the registration
        code = numbering.normalize(value)
        if code:
            try:
                numbering.check_code(code)
            except numbering.NumberingError as exc:
                return exc.message_text
        return super(ProjectCodeField, self).validate(
            value, instance, errors, **kw)


def _visible():
    return {
        "add": "edit",
        "secondary": "disabled",
        "header_table": "prominent",
    }


@implementer(IOrderableSchemaExtender, IBrowserLayerAwareExtender)
@adapter(IAnalysisRequest)
class SampleSchemaExtender(object):
    layer = ISenaiteInhouseLayer

    fields = [
        # None of the fields is flagged as required: the add form decides by
        # them which columns are empty. See `SampleRecordsValidator`.
        NumberingField(
            "RequestOrigin",
            vocabulary=DisplayList(
                (("", u"선택하십시오"), ) + numbering.ORIGINS),
            read_permission=View,
            write_permission=FieldEditClientSampleID,
            widget=SelectionWidget(
                label=_(
                    "label_RequestOrigin",
                    default=u"의뢰 구분"),
                description=_(
                    "description_RequestOrigin",
                    default=u"검체 번호의 형식을 정합니다. 등록 후에는 바꿀 수 없습니다."),
                format="select",
                render_own_label=True,
                visible=_visible(),
            ),
        ),
        ProjectCodeField(
            "ProjectCode",
            read_permission=View,
            write_permission=FieldEditClientSampleID,
            widget=StringWidget(
                label=_(
                    "label_ProjectCode",
                    default=u"과제코드"),
                description=_(
                    "description_ProjectCode",
                    default=u"연구소 내부 의뢰는 필수입니다. 하이픈 없이 입력합니다."),
                render_own_label=True,
                size=20,
                visible=_visible(),
            ),
        ),
        ProjectField(
            "ProjectShortName",
            read_permission=View,
            write_permission=FieldEditClientSampleID,
            widget=StringWidget(
                label=_(
                    "label_ProjectShortName",
                    default=u"과제명 약어(4자리)"),
                description=_(
                    "description_ProjectShortName",
                    default=u"과제코드 부여 전 의뢰는 필수입니다. 영문자와 숫자만 사용합니다."),
                render_own_label=True,
                size=20,
                visible=_visible(),
            ),
        ),
    ] + request_form.FIELDS

    def __init__(self, context):
        self.context = context

    def getOrder(self, schematas):
        default = schematas["default"]
        names = [field.getName() for field in self.fields]
        rest = [name for name in default if name not in names]
        index = rest.index("SampleType") if "SampleType" in rest else 0
        schematas["default"] = rest[:index] + names + rest[index:]
        return schematas

    def getFields(self):
        return self.fields


@implementer(ISchemaModifier, IBrowserLayerAwareExtender)
@adapter(IAnalysisRequest)
class SampleSchemaModifier(object):
    """Applies the setup's "Date sampled required" to all the samples
    """
    layer = ISenaiteInhouseLayer

    def __init__(self, context):
        self.context = context

    def fiddle(self, schema):
        # The core sets the flag on a field that is shared by all samples
        # when it displays one, so use a copy
        field = schema["DateSampled"].copy()
        field.required = bool(
            api.get_senaite_setup().getDateSampledRequired())
        schema["DateSampled"] = field


class DateSampledVisibility(SamplingFieldsVisibility):
    """Keeps the date optional in samples that have been received
    """

    def __init__(self, context):
        super(DateSampledVisibility, self).__init__(context)
        # Only the adapter with the highest sort is asked for a field
        self.sort = 1000
        self.field_names = ["DateSampled"]

    def isVisible(self, field, mode="view", default="visible"):
        visible = super(DateSampledVisibility, self).isVisible(
            field, mode=mode, default=default)
        if approval.is_installed() and field.required:
            field.required = bool(
                api.get_senaite_setup().getDateSampledRequired())
        return visible


@implementer(IAddSampleRecordsValidator)
class SampleRecordsValidator(object):
    """Refuse the add form before any sample is created
    """

    def __init__(self, request):
        self.request = request

    def validate(self, records):
        if not approval.is_installed():
            return None
        errors = []
        for index, record in enumerate(records, 1):
            if record.get("PrimaryAnalysisRequest"):
                continue
            try:
                numbering.get_prefix(
                    record.get("RequestOrigin"),
                    record.get("ProjectCode"),
                    record.get("ProjectShortName"),
                    get_year())
            except numbering.NumberingError as exc:
                errors.append(u"검체 {}: {}".format(index, exc.message_text))
            missing = request_form.get_missing(record)
            if missing:
                errors.append(u"검체 {}: 다음 항목을 입력하십시오: {}".format(
                    index, u", ".join(missing)))
            if approval.is_requester(
                    record.get("RequestManager"),
                    api.get_current_user().getId(),
                    record.get("Contact")):
                errors.append(
                    u"검체 {}: 의뢰부서장은 등록자나 의뢰자와 "
                    u"다른 사람이어야 합니다.".format(index))
        if errors:
            return {"message": u" ".join(errors), "fielderrors": {}}
        return None


@implementer(IIdServer)
@adapter(IAnalysisRequest)
class SampleIdServer(object):
    """Generates the sample number
    """

    def __init__(self, context):
        self.context = context

    def generate_id(self, portal_type, batch_size=None):
        if not approval.is_installed():
            return None
        if approval.is_derived(self.context):
            # Falls back to <number>-P01, -R01 and -S01
            return None

        # The fields of a duplicated sample are copied after it got its number
        source = self.context.getDuplicatedFrom() or self.context
        origin = self.get_value(source, "RequestOrigin")
        code = self.get_value(source, "ProjectCode")
        if source is not self.context and origin == numbering.PRECODE:
            # The source may have got its project code in the meantime
            code = None
        prefix = numbering.get_prefix(
            origin, code, self.get_value(source, "ProjectShortName"),
            get_year())

        key = make_storage_key("AnalysisRequest", prefix)
        number = getUtility(INumberGenerator).generate_number(key=key)
        return numbering.make_number(prefix, number)

    def get_value(self, sample, name):
        field = sample.getField(name)
        if field is None:
            raise ValueError("Field {} is missing".format(name))
        return field.get(sample)
