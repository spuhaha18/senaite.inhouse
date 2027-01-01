# -*- coding: utf-8 -*-

import unittest

import transaction
from AccessControl.SecurityManagement import newSecurityManager
from Acquisition import aq_base
from bika.lims import api
from bika.lims.utils.analysisrequest import create_analysisrequest
from bika.lims.workflow import doActionFor
from plone.browserlayer.utils import registered_layers
from Products.CMFPlone.factory import addPloneSite
from senaite.inhouse import signature
from Testing.makerequest import makerequest
from zExceptions import Unauthorized
from zope.annotation.interfaces import IAnnotations
from zope.component.hooks import setSite
from zope.globalrequest import setRequest
from zope.interface import alsoProvides

SITE_ID = "testing"
PASSWORD = "Passw0rd!x"

USERS = (
    ("clerk", ["LabClerks"]),
    ("analyst", ["Analysts"]),
    ("manager1", ["RequestManagers"]),
    ("manager2", ["RequestManagers"]),
    ("verifier", ["LabManagers"]),
    ("approver", ["LabManagers", "ResultApprovers"]),
)

ROOT = {}


def setup(app):
    """Create the site with the users and test services
    """
    if SITE_ID in app.objectIds() or "senaite" in app.objectIds():
        raise ValueError("The database is not empty")
    # Comes with a request, whose caches would be used by all tests
    ROOT["database"] = aq_base(app)
    app = ROOT["app"] = makerequest(ROOT["database"])
    setRequest(app.REQUEST)
    admin = app.acl_users.getUserById("admin").__of__(app.acl_users)
    newSecurityManager(None, admin)
    addPloneSite(
        app, SITE_ID, default_language="ko", portal_timezone="Asia/Seoul",
        extension_ids=("senaite.lims:default", "senaite.inhouse:default"))
    connect()

    site = ROOT["site"]
    for user_id, groups in USERS:
        site.portal_registration.addMember(
            user_id, PASSWORD, ["Member"], properties={
                "username": user_id,
                "email": user_id + "@example.com",
                "fullname": user_id.title(),
            })
        for group in groups:
            site.portal_groups.addPrincipalToGroup(user_id, group)

    client = api.create(site.clients, "Client", title="Demo", ClientID="DEMO")
    api.create(client, "Contact", Firstname="Demo", Surname="User")
    api.create(site.setup.sampletypes, "SampleType", title="Powder",
               Prefix="PW")
    category = api.create(
        site.setup.analysiscategories, "AnalysisCategory", title="Chem")
    services = site.bika_setup.bika_analysisservices

    def add_service(keyword, **kw):
        return api.create(services, "AnalysisService", title=keyword.title(),
                          Keyword=keyword, Category=api.get_uid(category),
                          ManualEntryOfResults=True, **kw)

    add_service("ASSAY")
    add_service("PURITY")
    add_service("PRESET").setDefaultResult("1")
    add_service("LIMITED", DetectionLimitSelector=True,
                AllowManualDetectionLimit=True)
    folder = site.setup.calculations if "calculations" in site.setup \
        else site.bika_setup.bika_calculations
    for keyword, formula, interims in (
            ("DOUBLE", "[ASSAY]*2", []),
            ("WEIGHED", "[W]*[F]", [
                {"keyword": "W", "title": "Weight", "value": ""},
                {"keyword": "F", "title": "Factor", "value": "2"}])):
        calculation = api.create(folder, "Calculation", title=keyword)
        calculation.setInterimFields(interims)
        calculation.setFormula(formula)
        service = add_service(keyword)
        service.setUseDefaultCalculation(False)
        service.setCalculation(calculation)
    transaction.commit()


def connect():
    """Use the site as of the last commit, with an empty request
    """
    app = ROOT["app"] = makerequest(ROOT["database"])
    setRequest(app.REQUEST)
    site = ROOT["site"] = app[SITE_ID]
    setSite(site)
    site.setupCurrentSkin(app.REQUEST)
    alsoProvides(app.REQUEST, *registered_layers())


def new_request():
    """Forget what was remembered for the current request
    """
    annotations = IAnnotations(ROOT["app"].REQUEST)
    for key in list(annotations.keys()):
        del annotations[key]


def login(user_id):
    """Start a new request of the user
    """
    new_request()
    folder = ROOT["app"].acl_users if user_id == "admin" \
        else ROOT["site"].acl_users
    newSecurityManager(None, folder.getUserById(user_id).__of__(folder))


def unsigned(obj, action):
    """Return whether the transition took place
    """
    new_request()
    try:
        return doActionFor(obj, action)[0]
    except Unauthorized:
        return False


def do(obj, action):
    """Return whether the signed transition took place
    """
    new_request()
    try:
        with signature.signing(action, u"사유"):
            return doActionFor(obj, action)[0]
    except Unauthorized:
        return False


class TestCase(unittest.TestCase):

    def setUp(self):
        login("admin")
        self.site = ROOT["site"]
        self.request = ROOT["app"].REQUEST

    def tearDown(self):
        transaction.abort()
        connect()

    def get_uids(self, keywords):
        services = self.site.bika_setup.bika_analysisservices.objectValues()
        uids = {item.getKeyword(): api.get_uid(item) for item in services}
        return [uids[keyword] for keyword in keywords]

    def add(self, *keywords, **kw):
        """Register a sample
        """
        login("clerk")
        client = self.site.clients.objectValues()[0]
        contact = [item for item in client.objectValues()
                   if api.get_portal_type(item) == "Contact"][0]
        sample_type = self.site.setup.sampletypes.objectValues()[0]
        values = {
            "Client": api.get_uid(client),
            "Contact": api.get_uid(contact),
            "SampleType": api.get_uid(sample_type),
            "RequestOrigin": "internal",
            "ProjectCode": "TEST01",
            "RequestManager": "manager1",
        }
        values.update(kw)
        return create_analysisrequest(
            client, self.request, values, self.get_uids(keywords or ["ASSAY"]))

    def approve(self, sample, user_id="manager1"):
        login(user_id)
        self.assertTrue(do(sample, "approve_request"))

    def receive(self, *keywords, **kw):
        """Return an approved and received sample
        """
        sample = self.add(*keywords, **kw)
        self.approve(sample)
        login("clerk")
        self.assertTrue(unsigned(sample, "receive"))
        return sample

    def submit(self, *keywords, **kw):
        """Return a sample with submitted results
        """
        sample = self.receive(*keywords, **kw)
        login("analyst")
        for analysis in self.analyses(sample):
            if not analysis.getCalculationFormula():
                analysis.setResult("5")
        for analysis in self.analyses(sample):
            analysis.calculateResult(override=True)
        for analysis in self.analyses(sample):
            self.assertTrue(unsigned(analysis, "submit"))
        return sample

    def verify(self, *keywords, **kw):
        """Return a sample with verified results
        """
        sample = self.submit(*keywords, **kw)
        login("verifier")
        for analysis in self.analyses(sample):
            self.assertTrue(do(analysis, "verify"))
        self.assertState(sample, "verified")
        return sample

    def analyses(self, sample):
        return sample.getAnalyses(full_objects=True)

    def analysis(self, sample, keyword="ASSAY"):
        """Return the newest analysis with the keyword
        """
        return [item for item in self.analyses(sample)
                if item.getKeyword() == keyword
                and not item.getRetest()][-1]

    def set_tests(self, sample, *keywords):
        login("verifier")
        sample.setAnalyses(self.get_uids(keywords))

    def assertState(self, obj, state):
        self.assertEqual(api.get_workflow_status_of(obj), state)
