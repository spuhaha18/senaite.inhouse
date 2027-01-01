# -*- coding: utf-8 -*-
"""Creates a site with invented users and samples to try the add-on

Started by docker-compose.demo.yml, see README.md. All users have the password
of the tests, so it must never be used for real data.
"""

import transaction
from bika.lims import api
from senaite.inhouse.tests import base
from senaite.inhouse.tests.base import login

base.SITE_ID = "demo"

NAMES = {
    "clerk": "접수담당",
    "analyst": "시험자",
    "manager1": "의뢰부서장1",
    "manager2": "의뢰부서장2",
    "verifier": "검토자",
    "approver": "결과승인자",
}

TITLES = {
    "ASSAY": "함량",
    "PURITY": "순도",
    "DOUBLE": "함량 x 2 (자동 계산)",
    "WEIGHED": "무게 환산 (중간값)",
    "PRESET": "기본값이 있는 시험",
    "LIMITED": "검출한계가 있는 시험",
}


class Demo(base.TestCase):

    def runTest(self):
        login("admin")
        membership = api.get_tool("portal_membership")
        for user_id, name in NAMES.items():
            membership.getMemberById(user_id).setMemberProperties(
                {"fullname": name})
        for service in self.site.bika_setup.bika_analysisservices \
                .objectValues():
            service.setTitle(TITLES[service.getKeyword()])
            service.reindexObject()
        self.site.setup.setAllowToSubmitNotAssigned(True)

        self.add("ASSAY", "PURITY", ProjectCode="DEMO01")
        self.approve(self.add("ASSAY", ProjectCode="DEMO02"))
        sample = self.receive(
            "ASSAY", "DOUBLE", "WEIGHED", ProjectCode="DEMO03")
        login("analyst")
        self.analysis(sample).setResult("5")
        self.analysis(sample, "DOUBLE").calculateResult(override=True)
        self.submit("ASSAY", "PURITY", ProjectCode="DEMO04")
        self.verify("ASSAY", ProjectCode="DEMO05")
        transaction.commit()


if base.SITE_ID not in app.objectIds():  # noqa: F821, by "bin/instance run"
    base.setup(app)  # noqa: F821
    demo = Demo()
    demo.setUp()
    demo.runTest()
