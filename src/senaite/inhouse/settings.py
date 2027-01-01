# -*- coding: utf-8 -*-
"""Settings of the add-on that the SENAITE setup does not have
"""

from bika.lims import api
from plone.app.registry.browser.controlpanel import ControlPanelFormWrapper
from plone.app.registry.browser.controlpanel import RegistryEditForm
from plone.z3cform import layout
from zope import schema
from zope.interface import Interface

PREFIX = "senaite.inhouse"


class ISettings(Interface):

    result_approval = schema.Bool(
        title=u"결과 최종 승인 사용",
        description=u"검토가 끝난 검체를 '결과 승인자' 그룹의 사용자가 "
                    u"서명해야 발행할 수 있습니다. 결과를 입력하거나 검토한 "
                    u"사람은 승인할 수 없습니다.",
        required=False,
        default=False,
    )


def is_result_approval_enabled():
    return bool(api.get_registry_record(PREFIX + ".result_approval"))


class SettingsForm(RegistryEditForm):
    schema = ISettings
    schema_prefix = PREFIX
    label = u"사내 LIMS 설정"


SettingsView = layout.wrap_form(SettingsForm, ControlPanelFormWrapper)
