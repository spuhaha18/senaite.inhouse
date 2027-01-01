# -*- coding: utf-8 -*-
"""Approval, signatures, corrections and notifications. Started by run.py.
"""

import functools
import json
from email import message_from_string
from email.header import decode_header

import transaction
from bika.lims import api
from bika.lims.api.security import check_permission
from bika.lims.utils.analysisrequest import create_duplicate_of
from bika.lims.utils.analysisrequest import create_partition
from DateTime import DateTime
from plone.protect.authenticator import createToken
from Products.CMFPlone.utils import get_installer
from senaite.core.interfaces import IDataManager
from senaite.impress.interfaces import IPdfReportStorage
from senaite.inhouse import approval
from senaite.inhouse import corrections
from senaite.inhouse import notification
from senaite.inhouse import results
from senaite.inhouse import signature
from senaite.inhouse import viewlets
from senaite.inhouse.tests.base import PASSWORD
from senaite.inhouse.tests.base import TestCase
from senaite.inhouse.tests.base import do
from senaite.inhouse.tests.base import login
from senaite.inhouse.tests.base import new_request
from senaite.inhouse.tests.base import unsigned
from zope.component import getMultiAdapter

PROFILE = "senaite.inhouse:default"


class TestRequestApproval(TestCase):

    def test_only_selected_manager(self):
        sample = self.add()
        for user_id in ("clerk", "manager2", "verifier", "admin"):
            login(user_id)
            self.assertFalse(do(sample, "approve_request"), user_id)
        self.approve(sample)
        self.assertState(sample, "sample_due")
        self.assertFalse(do(sample, "approve_request"))

    def test_reception(self):
        sample = self.add()
        self.assertFalse(unsigned(sample, "receive"))
        self.approve(sample)
        login("clerk")
        self.assertTrue(unsigned(sample, "receive"))

    def test_without_manager(self):
        sample = self.add(RequestManager="")
        login("manager1")
        self.assertFalse(do(sample, "approve_request"))

    def test_manager_sees_own_samples_only(self):
        sample = self.add()
        for user_id, expected in (("manager1", True), ("manager2", False)):
            login(user_id)
            self.assertEqual(
                bool(check_permission("View", sample)), expected)

    def test_fields_are_locked(self):
        sample = self.add()
        field = sample.getField("StudyTitle")
        field.set(sample, "before")
        self.approve(sample)
        login("clerk")
        with self.assertRaises(ValueError):
            field.set(sample, "after")

    def test_change_manager(self):
        sample = self.add()
        sample.getField("RequestManager").set(sample, "manager2")
        login("manager1")
        self.assertFalse(do(sample, "approve_request"))
        self.approve(sample, "manager2")

    def test_derived_samples(self):
        sample = self.receive()
        partition = create_partition(
            sample, self.request, self.analyses(sample))
        self.assertIsNotNone(approval.get_approval(partition))
        duplicate = create_duplicate_of(sample)
        self.assertIsNone(approval.get_approval(duplicate))

    def test_changed_tests_before_reception(self):
        sample = self.add()
        self.approve(sample)
        self.set_tests(sample, "ASSAY", "PURITY")
        self.assertEqual(
            approval.get_changed_tests(sample), ([u"Purity"], []))
        self.assertFalse(unsigned(sample, "receive"))
        self.set_tests(sample, "ASSAY")
        self.assertFalse(approval.needs_reapproval(sample))
        self.set_tests(sample, "PURITY")
        self.approve(sample)
        login("clerk")
        self.assertTrue(unsigned(sample, "receive"))

    def test_changed_tests_after_reception(self):
        sample = self.submit()
        self.set_tests(sample, "ASSAY", "PURITY")
        self.assertFalse(do(self.analysis(sample), "verify"))
        self.assertFalse(do(self.analysis(sample), "retest"))
        login("analyst")
        self.analysis(sample, "PURITY").setResult("3")
        self.assertTrue(unsigned(self.analysis(sample, "PURITY"), "submit"))
        self.approve(sample)
        login("verifier")
        self.assertTrue(do(self.analysis(sample), "verify"))

    def test_removed_test_blocks_publication(self):
        sample = self.verify()
        approval.IAnnotations(sample)[approval.TESTS_KEY]["GONE"] = u"Gone"
        self.assertFalse(unsigned(sample, "publish"))
        self.approve(sample)
        login("verifier")
        self.assertTrue(unsigned(sample, "publish"))


class TestSignatures(TestCase):

    def assertSigned(self, obj, action):
        last = signature.get_signatures(obj)[-1]
        self.assertEqual(last["action"], action)
        self.assertEqual(last["user_id"], api.get_current_user().getId())
        self.assertEqual(last["reason"], u"사유")
        self.assertEqual(len(last["digest"]), 64)

    def test_request(self):
        sample = self.add()
        login("manager1")
        self.assertFalse(unsigned(sample, "approve_request"))
        self.assertTrue(do(sample, "approve_request"))
        self.assertSigned(sample, "approve_request")

    def test_analysis(self):
        for action in ("verify", "retest", "retract", "reject"):
            analysis = self.analysis(self.submit())
            login("verifier")
            self.assertFalse(unsigned(analysis, action), action)
            self.assertTrue(do(analysis, action), action)
            actions = [
                item["action"] for item in signature.get_signatures(analysis)]
            self.assertIn(action, actions)

    def test_own_result(self):
        sample = self.receive()
        login("verifier")
        analysis = self.analysis(sample)
        analysis.setResult("5")
        self.assertTrue(unsigned(analysis, "submit"))
        self.assertFalse(do(analysis, "verify"))

    def test_two_verifications(self):
        sample = self.receive()
        analysis = self.analysis(sample)
        analysis.setNumberOfRequiredVerifications(2)
        login("analyst")
        analysis.setResult("5")
        unsigned(analysis, "submit")
        login("verifier")
        self.assertFalse(unsigned(analysis, "multi_verify"))
        self.assertTrue(do(analysis, "multi_verify"))
        self.assertFalse(do(analysis, "verify"))
        login("approver")
        self.assertTrue(do(analysis, "verify"))
        self.assertEqual(len(signature.get_signatures(analysis)), 2)

    def test_sample(self):
        self.site.setup.setEnableRejectionWorkflow(True)
        for action in ("retract", "reject"):
            sample = self.submit()
            login("verifier")
            self.assertFalse(unsigned(sample, action), action)
            self.assertTrue(do(sample, action), action)
            self.assertSigned(sample, action)

    def test_invalidate(self):
        sample = self.verify()
        self.assertFalse(unsigned(sample, "invalidate"))
        self.assertTrue(do(sample, "invalidate"))
        self.assertSigned(sample, "invalidate")
        self.assertFalse(approval.needs_reapproval(sample.getRetest()))

    def test_worksheet(self):
        sample = self.receive()
        login("verifier")
        worksheet = api.create(self.site.worksheets, "Worksheet")
        worksheet.addAnalyses(self.analyses(sample))
        worksheet.addDuplicateAnalyses(1)
        login("analyst")
        for analysis in worksheet.getAnalyses():
            analysis.setResult("7")
            self.assertTrue(unsigned(analysis, "submit"))
        login("verifier")
        self.assertFalse(unsigned(worksheet, "retract"))
        self.assertTrue(do(worksheet, "retract"))
        self.assertSigned(worksheet, "retract")

    def test_password(self):
        login("verifier")
        signature.check_password(PASSWORD)
        with self.assertRaises(signature.SignatureError):
            signature.check_password("")
        for index in range(signature.MAX_FAILURES):
            with self.assertRaises(signature.SignatureError):
                signature.check_password("wrong")
        with self.assertRaises(signature.SignatureError):
            signature.check_password(PASSWORD)
        login("approver")
        signature.check_password(PASSWORD)

    def test_signature_of_other_user(self):
        analysis = self.analysis(self.submit())
        login("verifier")
        with signature.signing("verify"):
            current = signature.get_signing()
        login("approver")
        self.assertFalse(current.covers("verify"))
        self.assertFalse(unsigned(analysis, "verify"))


class TestCorrections(TestCase):

    def enter(self, analysis, name, value):
        """Store a value the way the listings do
        """
        new_request()
        IDataManager(analysis).set(name, value)

    def correct(self, analysis, name, value):
        new_request()
        with corrections.correcting(u"오타"):
            IDataManager(analysis).set(name, value)

    def assertRefused(self, analysis, name, value):
        with self.assertRaises(corrections.CorrectionRequired):
            self.enter(analysis, name, value)

    def get_log(self, analysis):
        return [(item["key"], item["old"], item["new"])
                for item in corrections.get_corrections(analysis)]

    def receive(self, *keywords):
        sample = super(TestCorrections, self).receive(*keywords)
        login("analyst")
        return sample

    def test_result(self):
        analysis = self.analysis(self.receive())
        self.enter(analysis, "Result", "5")
        self.enter(analysis, "Result", "5")
        self.assertRefused(analysis, "Result", "6")
        self.assertRefused(analysis, "Result", "")
        self.assertEqual(analysis.getResult(), "5")
        self.assertEqual(self.get_log(analysis), [])

        self.correct(analysis, "Result", "6")
        self.assertEqual(analysis.getResult(), "6")
        self.assertEqual(self.get_log(analysis), [("Result", "5", "6")])
        entry = corrections.get_corrections(analysis)[0]
        self.assertEqual(entry["user_id"], "analyst")
        self.assertEqual(entry["reason"], u"오타")
        self.assertRefused(analysis, "Result", "5")

        self.correct(analysis, "Result", "")
        self.enter(analysis, "Result", "8")
        self.assertRefused(analysis, "Result", "9")

    def test_reason_is_mandatory(self):
        with self.assertRaises(ValueError):
            corrections.correcting("  ")

    def test_default_result(self):
        analysis = self.analysis(self.receive("PRESET"), "PRESET")
        self.assertEqual(analysis.getResult(), "1")
        self.enter(analysis, "Result", "2")
        self.assertRefused(analysis, "Result", "1")
        self.correct(analysis, "Result", "1")
        self.assertRefused(analysis, "Result", "2")

    def test_detection_limit(self):
        analysis = self.analysis(self.receive("LIMITED"), "LIMITED")
        self.enter(analysis, "Result", "<5")
        self.assertEqual(analysis.getDetectionLimitOperand(), "<")
        self.assertEqual(analysis.getResult(), "5")
        self.assertRefused(analysis, "Result", "<6")
        self.assertRefused(analysis, "DetectionLimitOperand", ">")
        self.correct(analysis, "Result", ">7")
        self.assertEqual(sorted(self.get_log(analysis)), [
            ("DetectionLimitOperand", "<", ">"), ("Result", "5", "7")])

    def test_interims(self):
        analysis = self.analysis(self.receive("WEIGHED"), "WEIGHED")
        self.enter(analysis, "W", "3")
        self.assertEqual(float(analysis.getResult()), 6)
        # default value
        self.enter(analysis, "F", "4")
        self.assertEqual(float(analysis.getResult()), 12)
        self.assertRefused(analysis, "F", "2")
        self.assertRefused(analysis, "W", "5")
        self.assertEqual(float(analysis.getResult()), 12)
        self.correct(analysis, "W", "5")
        self.assertEqual(float(analysis.getResult()), 20)
        self.assertIn(("W", "3", "5"), self.get_log(analysis))

    def test_calculated_results(self):
        sample = self.receive("ASSAY", "DOUBLE")
        source, target = self.analysis(sample), self.analysis(sample, "DOUBLE")
        self.enter(source, "Result", "5")
        self.assertEqual(float(target.getResult()), 10)
        self.assertRefused(target, "Result", "11")
        self.correct(source, "Result", "6")
        self.assertEqual(float(target.getResult()), 12)
        entry = corrections.get_corrections(target)[0]
        self.assertEqual(entry["reason"], u"오타")

    def test_retest(self):
        for keyword, name in (("ASSAY", "Result"), ("WEIGHED", "W")):
            sample = self.receive(keyword)
            analysis = self.analysis(sample, keyword)
            self.enter(analysis, name, "5")
            unsigned(analysis, "submit")
            login("verifier")
            self.assertTrue(do(analysis, "retract"))
            login("analyst")
            retest = analysis.getRetest()
            self.enter(retest, name, "6")
            self.assertRefused(retest, name, "7")

    def test_locked_after_submission(self):
        analysis = self.analysis(self.submit())
        login("analyst")
        self.correct(analysis, "Result", "6")
        self.assertEqual(analysis.getResult(), "5")

    def test_listing(self):
        sample = self.receive("WEIGHED", "ASSAY")
        self.enter(self.analysis(sample), "Result", "5")
        new_request()
        view = getMultiAdapter(
            (sample, self.request), name="table_lab_analyses")
        view.update()
        items = {item["Keyword"]: item for item in view.folderitems()}
        self.assertNotIn("Result", items["ASSAY"]["allow_edit"])
        self.assertIn(u"정정", items["ASSAY"]["after"]["Result"])
        self.assertIn("W", items["WEIGHED"]["allow_edit"])

    def post(self, analysis, **values):
        """Send the form and return its response
        """
        new_request()
        request = self.request
        request.form.clear()
        request.form.update(values, uid=api.get_uid(analysis), submitted="1")
        request.form["_authenticator"] = createToken()
        request.environ["REQUEST_METHOD"] = request.method = "POST"
        request.response.setStatus(200)
        try:
            return analysis.restrictedTraverse("edit_analysis_modal")()
        finally:
            request.form.clear()
            request.environ["REQUEST_METHOD"] = request.method = "GET"

    def test_form(self):
        analysis = self.analysis(self.receive())
        self.post(analysis, Result="5")
        self.assertEqual(analysis.getResult(), "5")
        self.assertEqual(signature.get_signatures(analysis), [])
        self.request.form["uid"] = api.get_uid(analysis)
        html = analysis.restrictedTraverse("edit_analysis_modal")()
        self.assertIn(u"correction_reason", html)
        self.assertIn(u"correction_password", html)

        for values in ({}, {"correction_reason": "typo"},
                       {"correction_password": PASSWORD}):
            with self.assertRaises(corrections.CorrectionRequired):
                self.post(analysis, Result="6", **values)
        self.post(analysis, Result="6", correction_reason="typo",
                  correction_password="wrong")
        self.assertEqual(self.request.response.getStatus(), 403)
        self.assertEqual(analysis.getResult(), "5")
        self.assertEqual(signature.get_signatures(analysis), [])

        self.post(analysis, Result="6", correction_reason="typo",
                  correction_password=PASSWORD)
        self.assertEqual(analysis.getResult(), "6")
        self.assertEqual(self.get_log(analysis), [("Result", "5", "6")])
        entry, = signature.get_signatures(analysis)
        self.assertEqual(entry["action"], signature.CORRECT)
        self.assertEqual(entry["user_id"], "analyst")
        self.assertEqual(entry["reason"], u"typo")
        self.assertEqual(len(entry["digest"]), 64)

    def test_form_without_correction(self):
        # Other fields are not signed
        analysis = self.analysis(self.receive())
        self.post(analysis, Result="5")
        self.post(analysis, Result="5", Method="")
        self.assertEqual(signature.get_signatures(analysis), [])

    def test_password_check(self):
        analysis = self.analysis(self.receive())
        self.enter(analysis, "Result", "5")
        check = functools.partial(self.post, analysis, check_password="1")
        self.assertEqual(
            json.loads(check(correction_password=PASSWORD)), {"error": None})
        for i in range(signature.MAX_FAILURES):
            self.assertTrue(
                json.loads(check(correction_password="wrong"))["error"])
        # Locked now, the correction as well
        self.assertTrue(
            json.loads(check(correction_password=PASSWORD))["error"])
        self.post(analysis, Result="6", correction_reason="typo",
                  correction_password=PASSWORD)
        self.assertEqual(analysis.getResult(), "5")

    def test_signatures_of_calculated_results(self):
        sample = self.receive("ASSAY", "DOUBLE")
        source, target = self.analysis(sample), self.analysis(sample, "DOUBLE")
        self.enter(source, "Result", "5")
        self.correct(source, "Result", "6")
        for analysis in (source, target):
            self.assertEqual(
                [item["action"] for item in
                 signature.get_signatures(analysis)], [signature.CORRECT])


class TestResultApproval(TestCase):

    def enable(self):
        api.get_tool("portal_registry")[
            "senaite.inhouse.result_approval"] = True

    def test_disabled(self):
        sample = self.verify()
        login("approver")
        self.assertFalse(do(sample, "approve_results"))
        self.assertTrue(unsigned(sample, "publish"))

    def test_enabled(self):
        self.enable()
        sample = self.verify()
        self.assertFalse(unsigned(sample, "publish"))
        for user_id in ("analyst", "verifier", "manager1", "admin"):
            login(user_id)
            self.assertFalse(do(sample, "approve_results"), user_id)
        login("approver")
        self.assertFalse(unsigned(sample, "approve_results"))
        self.assertTrue(do(sample, "approve_results"))
        self.assertFalse(do(sample, "approve_results"))
        self.assertState(sample, "verified")
        self.assertTrue(unsigned(sample, "publish"))
        self.assertState(self.analysis(sample), "published")

    def test_involved_approver(self):
        self.enable()
        self.site.portal_groups.addPrincipalToGroup(
            "verifier", results.APPROVERS_GROUP)
        sample = self.verify()
        self.assertFalse(do(sample, "approve_results"))

    def test_changed_results(self):
        self.enable()
        sample = self.verify()
        login("approver")
        do(sample, "approve_results")
        new_request()
        with corrections.correcting(u"test"):
            self.analysis(sample).setResult("6")
        self.assertFalse(unsigned(sample, "publish"))
        login("approver")
        self.assertTrue(do(sample, "approve_results"))

    def test_partition(self):
        self.enable()
        sample = self.receive("ASSAY", "PURITY")
        login("verifier")
        partition = create_partition(
            sample, self.request, [self.analysis(sample)],
            internal_use=False)
        login("analyst")
        for analysis in self.analyses(sample):
            analysis.setResult("5")
            self.assertTrue(unsigned(analysis, "submit"))
        login("verifier")
        for analysis in self.analyses(sample):
            self.assertTrue(do(analysis, "verify"))
        self.assertFalse(unsigned(partition, "publish"))
        login("approver")
        self.assertTrue(do(sample, "approve_results"))
        self.assertTrue(unsigned(sample, "publish"))
        self.assertState(partition, "published")

    def test_report(self):
        self.enable()
        sample = self.verify()
        storage = getMultiAdapter(
            (sample, self.request), IPdfReportStorage)
        with self.assertRaises(ValueError):
            storage.store("", "", [api.get_uid(sample)])
        self.assertNotIn("ResultsReport", map(
            api.get_portal_type, sample.objectValues()))


class TestNotification(TestCase):

    def setUp(self):
        super(TestNotification, self).setUp()
        registry = api.get_tool("portal_registry")
        registry["plone.email_from_address"] = "lims@example.com"
        registry["plone.email_from_name"] = u"사내 LIMS"
        api.get_tool("MailHost").smtp_host = "mail.example.com"
        self.sent = []
        self.original = notification.send
        notification.send = self.send

    def tearDown(self):
        notification.send = self.original
        super(TestNotification, self).tearDown()

    def send(self, success, mailer, sender, recipient, text):
        self.assertTrue(success)
        self.sent.append((recipient, message_from_string(text)))

    def commit(self):
        """Return the recipients and texts of the emails of the transaction
        """
        self.sent = []
        transaction.commit()
        return [(recipient, message.get_payload(decode=True))
                for recipient, message in self.sent]

    def test_new_samples(self):
        first, second = self.add(), self.add()
        other = self.add(RequestManager="manager2")
        emails = dict(self.commit())
        self.assertEqual(len(emails), 2)
        text = emails["manager1@example.com"]
        self.assertIn(api.get_id(first), text)
        self.assertIn(api.get_url(second), text)
        self.assertNotIn(api.get_url(other), text)
        subject = decode_header(self.sent[0][1]["Subject"])[0][0]
        self.assertIn(u"승인 요청".encode("utf-8"), subject)
        # no second email for the same
        second.getField("StudyTitle").set(second, "changed")
        notification.check(second)
        self.assertEqual(self.commit(), [])

    def test_changes(self):
        sample = self.add()
        self.commit()
        sample.getField("RequestManager").set(sample, "manager2")
        self.assertEqual(
            [item[0] for item in self.commit()], ["manager2@example.com"])
        self.approve(sample, "manager2")
        self.assertEqual(self.commit(), [])
        self.set_tests(sample, "ASSAY", "PURITY")
        (recipient, text), = self.commit()
        self.assertEqual(recipient, "manager2@example.com")
        self.assertIn(u"재승인".encode("utf-8"), text)
        self.approve(sample, "manager2")
        self.set_tests(sample, "ASSAY")
        self.assertEqual(len(self.commit()), 1)

    def test_derived_sample(self):
        sample = self.receive()
        self.commit()
        login("verifier")
        create_partition(sample, self.request, self.analyses(sample))
        self.assertEqual(self.commit(), [])

    def test_not_configured(self):
        self.assertIsNone(notification.get_problem("manager1"))
        api.get_tool("MailHost").smtp_host = ""
        self.assertIsNotNone(notification.get_problem("manager1"))
        sample = self.add()
        self.assertEqual(self.commit(), [])
        # sent once it is configured
        api.get_tool("MailHost").smtp_host = "mail.example.com"
        notification.check(sample)
        self.assertEqual(len(self.commit()), 1)

    def test_error_does_not_undo_registration(self):
        original = notification.get_messages
        notification.get_messages = lambda samples: 1 / 0
        try:
            sample = self.add()
            self.assertEqual(self.commit(), [])
        finally:
            notification.get_messages = original
        self.assertIsNotNone(api.get_object_by_uid(api.get_uid(sample)))


class TestSession(TestCase):

    def render(self):
        viewlet = viewlets.SessionViewlet(
            self.site, self.request, None, None)
        viewlet.update()
        return viewlet.render()

    def test_renewal(self):
        # Set by the installation
        login("analyst")
        self.assertIn('data-seconds="900"', self.render())
        login("admin")
        self.site.setup.setAutoLogOff(0)
        login("analyst")
        self.assertNotIn("<script", self.render())


class TestSetup(TestCase):

    def test_upgrade(self):
        tool = self.site.portal_setup
        workflow = self.site.portal_workflow.senaite_sample_workflow
        for name in ("approve_request", "approve_results"):
            workflow.transitions._delObject(name)
        for group in (approval.MANAGERS_GROUP, results.APPROVERS_GROUP):
            self.site.portal_groups.removeGroup(group)
        registry = self.site.portal_registry
        del registry.records["senaite.inhouse.result_approval"]
        self.site.setup.setAutoLogOff(0)
        tool.setLastVersionForProfile(PROFILE, "1")
        tool.upgradeProfile(PROFILE)
        self.assertEqual(
            tool.getLastVersionForProfile(PROFILE),
            tool.getVersionForProfile(PROFILE) and
            (tool.getVersionForProfile(PROFILE), ))
        self.assertIn("approve_request", workflow.transitions)
        self.assertIn(
            "approve_results", workflow.states.verified.transitions)
        self.assertFalse(registry["senaite.inhouse.result_approval"])
        self.assertEqual(self.site.setup.getAutoLogOff(), 15)
        self.assertEqual(self.site.acl_users.session.timeout, 900)
        for group in (approval.MANAGERS_GROUP, results.APPROVERS_GROUP):
            self.assertIsNotNone(
                self.site.portal_groups.getGroupById(group))

    def test_uninstall(self):
        sample = self.submit()
        login("admin")
        get_installer(self.site, self.request).uninstall_product(
            "senaite.inhouse")
        new = self.add(DateSampled=DateTime())
        self.assertTrue(unsigned(new, "receive"))
        login("verifier")
        self.assertTrue(unsigned(self.analysis(sample), "verify"))
