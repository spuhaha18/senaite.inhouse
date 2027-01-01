# -*- coding: utf-8 -*-
"""Corrections of results

A result, detection limit or interim value that is stored already can only be
changed together with a reason and the password. The check is done by the fields, so it applies
to each way of changing them: listings, forms, instrument imports and the API.
The previous and the new value are kept in the analysis.

Results are locked by the core once they are submitted. Afterwards, they can
only be retracted, which asks for a reason as well.
"""

import json

from Acquisition import aq_base
from archetypes.schemaextender.interfaces import IBrowserLayerAwareExtender
from archetypes.schemaextender.interfaces import ISchemaModifier
from bika.lims import api
from bika.lims.interfaces import IAnalysis
from bika.lims.interfaces.analysis import IRequestAnalysis
from DateTime import DateTime
from persistent.list import PersistentList
from persistent.mapping import PersistentMapping
from plone.protect import CheckAuthenticator
from plone.protect import PostOnly
from senaite.app.listing.interfaces import IListingViewAdapter
from senaite.core.browser.modals.analysis.form import EditAnalysisForm
from senaite.inhouse import approval
from senaite.inhouse import logger
from senaite.inhouse import signature
from senaite.inhouse.interfaces import ISenaiteInhouseLayer
from zope.annotation.interfaces import IAnnotations
from zope.component import adapter
from zope.globalrequest import getRequest
from zope.interface import implementer

# Annotations of the analysis
CORRECTIONS_KEY = "senaite.inhouse.corrections"
RECORDED_KEY = "senaite.inhouse.recorded_values"
INITIAL_KEY = "senaite.inhouse.initial_result"

# Annotation of the request
STATE_KEY = "senaite.inhouse.correcting"

RESULT = "Result"
OPERAND = "DetectionLimitOperand"
INTERIMS = "InterimFields"
FIELDS = (RESULT, OPERAND, INTERIMS)

LABELS = {
    RESULT: u"결과",
    OPERAND: u"검출한계 부호",
}

RECALCULATED = u"계산에 쓰인 값이 바뀌어 다시 계산됨"


class CorrectionRequired(ValueError):
    """The change of a stored value is refused, because it is not signed
    """
    def __init__(self, analysis, label):
        text = u"{}: 저장된 값({})을 바꾸려면 정정 사유와 비밀번호가 필요합니다.".format(
            api.safe_unicode(api.get_id(analysis)), label)
        super(CorrectionRequired, self).__init__(text.encode("utf-8"))


class State(object):
    """What happened in the current request
    """
    def __init__(self):
        # Analyses created in this request. The references keep the ids valid.
        self.created = {}
        # Values that had none when the request started
        self.opened = set()
        # The active `correcting` or None
        self.correcting = None
        # Analysis and values of the calculation that is only tried
        self.trying = None


def get_state():
    request = getRequest()
    if request is None:
        return State()
    annotations = IAnnotations(request)
    if STATE_KEY not in annotations:
        annotations[STATE_KEY] = State()
    return annotations[STATE_KEY]


def analysis_added(analysis, event):
    """Initial values are no entries of the user
    """
    get_state().created[id(aq_base(analysis))] = aq_base(analysis)


def normalize(value):
    """Return a comparable text for a raw value
    """
    if value is None:
        return u""
    if isinstance(value, (list, tuple)):
        value = json.dumps(value)
    if not isinstance(value, basestring):
        return api.safe_unicode(str(value))
    value = api.safe_unicode(value).strip()
    if value.startswith(u"["):
        try:
            return api.safe_unicode(json.dumps(json.loads(value)))
        except ValueError:
            pass
    return value


def to_values(name, value):
    """Return the values by key for the raw value of the field
    """
    if name != INTERIMS:
        return {name: normalize(value)}
    return {
        interim.get("keyword"): normalize(interim.get("value"))
        for interim in value or () if interim.get("keyword")}


def get_values(analysis, name):
    return to_values(name, analysis.getField(name).get(analysis))


def get_label(analysis, key):
    if key in LABELS:
        return LABELS[key]
    for interim in analysis.getInterimFields():
        if interim.get("keyword") == key:
            return api.safe_unicode(interim.get("title") or key)
    return api.safe_unicode(key)


def is_recorded(analysis, key, value):
    """Return whether it is a value that was entered, not a default one
    """
    if key == OPERAND:
        # Changes the meaning of the result, even if there was none before
        key = RESULT
        value = get_values(analysis, RESULT)[RESULT]
    if not value:
        return False
    annotations = IAnnotations(analysis)
    if key in annotations.get(RECORDED_KEY, ()):
        return True
    if key != RESULT or value == annotations.get(INITIAL_KEY):
        return False
    service = analysis.getAnalysisService()
    return not service or value != normalize(service.getDefaultResult())


def get_recorded_keys(analysis):
    """Return the keys of the values that need a reason to be changed
    """
    keys = set()
    for name in FIELDS:
        for key, value in get_values(analysis, name).items():
            if is_recorded(analysis, key, value):
                keys.add(key)
    return keys


def get_calculated(analysis):
    """Return the values the calculation of the analysis results in
    """
    state = get_state()
    if not analysis.getCalculationFormula():
        return {}
    state.trying = (aq_base(analysis), {})
    try:
        analysis.calculateResult(override=True)
        return state.trying[1]
    finally:
        state.trying = None


class RecordedField(object):
    """Mixin for the fields of an analysis that need a reason to be changed
    """

    def set(self, instance, value, **kw):
        if kw.get("_initializing_"):
            # Archetypes stores the default when it reads an empty field
            return super(RecordedField, self).set(instance, value, **kw)
        name = self.getName()
        state = get_state()
        if state.trying and state.trying[0] is aq_base(instance):
            state.trying[1].update(to_values(name, value))
            return
        changed = {}
        if id(aq_base(instance)) in state.created:
            if name == RESULT and IRequestAnalysis.providedBy(instance):
                # Default result or the one of the retested analysis
                IAnnotations(instance)[INITIAL_KEY] = normalize(value)
        elif not api.is_temporary(instance):
            changed = self.check(instance, name, value, state)
        super(RecordedField, self).set(instance, value, **kw)
        if changed:
            annotations = IAnnotations(instance)
            if RECORDED_KEY not in annotations:
                annotations[RECORDED_KEY] = PersistentMapping()
            annotations[RECORDED_KEY].update(
                {key: True for key, item in changed.items() if item})

    def check(self, analysis, name, value, state):
        """Return the changed values or raise an error if it lacks a reason
        """
        previous = get_values(analysis, name)
        changed = {
            key: new for key, new in to_values(name, value).items()
            if new != previous.get(key, u"")}
        uid = api.get_uid(analysis)
        calculated = None
        for key, new in changed.items():
            old = previous.get(key, u"")
            opened = (uid, RESULT if key == OPERAND else key) in state.opened
            if opened or not is_recorded(analysis, key, old):
                state.opened.add((uid, key))
                continue
            if state.correcting:
                state.correcting.remember(analysis, name, key, old)
                continue
            if calculated is None and name != INTERIMS:
                calculated = get_calculated(analysis)
            if not calculated or calculated.get(key) != new:
                raise CorrectionRequired(analysis, get_label(analysis, key))
            add_correction(analysis, key, old, new, RECALCULATED)
        return changed


CLASSES = {}


def get_recorded_field(field):
    """Return a copy of the field that checks the changes
    """
    klass = field.__class__
    if issubclass(klass, RecordedField):
        return field
    if klass not in CLASSES:
        CLASSES[klass] = type(
            "Recorded" + klass.__name__, (RecordedField, klass), {})
    recorded = CLASSES[klass](field.getName())
    recorded.__dict__.update(field.__dict__)
    return recorded


@implementer(ISchemaModifier, IBrowserLayerAwareExtender)
@adapter(IAnalysis)
class AnalysisSchemaModifier(object):
    layer = ISenaiteInhouseLayer

    def __init__(self, context):
        self.context = context

    def fiddle(self, schema):
        for name in FIELDS:
            if name in schema:
                schema[name] = get_recorded_field(schema[name])


class correcting(object):
    """Context manager that allows to change stored values and signs that

    Must only be used after `signature.check_password`.
    """

    def __init__(self, reason):
        self.reason = api.safe_unicode(reason).strip()
        if not self.reason:
            raise ValueError("Empty reason")
        self.previous = {}

    def __enter__(self):
        get_state().correcting = self
        return self

    def __exit__(self, exc_type, exc, traceback):
        get_state().correcting = None
        if exc_type:
            return
        signed = {}
        for analysis, name, key, old in self.previous.values():
            new = get_values(analysis, name).get(key, u"")
            if new != old:
                add_correction(analysis, key, old, new, self.reason)
                changes = signed.setdefault(
                    api.get_uid(analysis), (analysis, []))[1]
                changes.append((key, old, new))
        for analysis, changes in signed.values():
            signature.sign_correction(analysis, sorted(changes), self.reason)

    def remember(self, analysis, name, key, old):
        self.previous.setdefault(
            (api.get_uid(analysis), key), (analysis, name, key, old))


def add_correction(analysis, key, old, new, reason):
    annotations = IAnnotations(analysis)
    if CORRECTIONS_KEY not in annotations:
        annotations[CORRECTIONS_KEY] = PersistentList()
    user_id = api.get_current_user().getId() or ""
    annotations[CORRECTIONS_KEY].append(PersistentMapping({
        "user_id": user_id,
        "fullname": approval.get_fullname(user_id),
        "time": DateTime(),
        "key": key,
        "label": get_label(analysis, key),
        "old": old,
        "new": new,
        "reason": reason,
    }))


def get_corrections(analysis):
    """Return the corrections of the analysis, oldest first
    """
    return list(IAnnotations(analysis).get(CORRECTIONS_KEY, ()))


@implementer(IListingViewAdapter)
class AnalysesListing(object):
    """Makes stored values read-only and links to the form to correct them
    """

    def __init__(self, view, context):
        self.view = view
        self.context = context

    def before_render(self):
        pass

    def folder_item(self, obj, item, index):
        allowed = item.get("allow_edit")
        if not allowed or not approval.is_installed():
            return item
        recorded = get_recorded_keys(api.get_object(obj))
        locked = recorded.intersection(allowed)
        if not locked:
            return item
        item["allow_edit"] = [key for key in allowed if key not in locked]
        # Same link as the title, that opens the form
        item["after"][RESULT] = u"{} {}".format(
            api.safe_unicode(item["after"].get(RESULT) or u""),
            u'<a href="{}/edit_analysis_modal?uid={}" class="modal_link small"'
            u' data-form_id="{}">정정</a>'.format(
                api.get_url(self.context), api.get_uid(obj),
                self.view.form_id))
        return item


@implementer(IListingViewAdapter)
class BatchBookListing(AnalysesListing):
    """The rows are samples and the columns the keywords of their tests
    """

    def folder_item(self, obj, item, index):
        if not approval.is_installed():
            return item
        sample = api.get_object(obj)
        item["allow_edit"] = [
            key for key in item.get("allow_edit", ())
            if not self.is_result_recorded(sample.get(key))]
        return item

    def is_result_recorded(self, analysis):
        return IAnalysis.providedBy(analysis) \
            and RESULT in get_recorded_keys(analysis)


REASON = u"""
<div class="form-group row">
  <label class="col-sm-4 col-form-label col-form-label-sm"
         for="correction-reason">정정 사유</label>
  <div class="col-sm-8">
    <textarea id="correction-reason" name="correction_reason" rows="2"
              class="form-control form-control-sm"></textarea>
  </div>
</div>
<div class="form-group row">
  <label class="col-sm-4 col-form-label col-form-label-sm"
         for="correction-password">비밀번호</label>
  <div class="col-sm-8">
    <input type="password" id="correction-password" name="correction_password"
           class="form-control form-control-sm" autocomplete="off" />
    <small class="form-text text-muted">저장된 결과나 중간값을 바꾸면 사유와
      LIMS 로그인 비밀번호를 반드시 입력합니다. 저장하면 정정에 서명하며 이전
      값과 사유가 정정 이력에 남습니다.</small>
    <div id="correction-error" class="text-danger small" role="alert"></div>
  </div>
</div>
<script>
(function() {
  var keys = %s;
  var reason = document.getElementById("correction-reason");
  var password = document.getElementById("correction-password");
  var error = document.getElementById("correction-error");
  var form = reason.form;
  var button = form.querySelector("[type=submit]");
  var checked = false;
  function read() {
    return JSON.stringify(Array.from(form.elements).filter(function(el) {
      return keys.indexOf(el.name.split(":")[0]) !== -1;
    }).map(function(el) {
      if (el.type === "checkbox") { return el.checked; }
      return Array.from(el.selectedOptions || [el]).map(function(item) {
        return item.value;
      });
    }));
  }
  var initial = read();
  function update() {
    reason.required = password.required = read() !== initial;
  }
  form.addEventListener("input", update);
  form.addEventListener("change", update);
  // The listing closes the form in any case, so check the password before
  button.addEventListener("click", function(event) {
    update();
    if (checked || !password.required || !form.checkValidity()) { return; }
    event.preventDefault();
    event.stopImmediatePropagation();
    error.textContent = "";
    button.disabled = true;
    var data = new FormData(form);
    data.append("check_password", "1");
    fetch(%s, {method: "POST", body: data, credentials: "same-origin"})
      .then(function(response) { return response.json(); })
      .then(function(result) {
        button.disabled = false;
        if (result.error) {
          error.textContent = result.error;
          password.value = "";
          password.focus();
          return;
        }
        checked = true;
        button.click();
      })
      .catch(function() {
        button.disabled = false;
        error.textContent = "비밀번호를 확인하지 못했습니다. 다시 시도하십시오.";
      });
  }, true);
})();
</script>
"""

MARKER = u"<!-- Actions -->"


class CorrectAnalysisForm(EditAnalysisForm):
    """Form of the core to edit an analysis, plus the signature of corrections
    """

    def __call__(self):
        form = self.request.form
        # Do not leave it in the request, which may end up in a log
        self.password = form.pop("correction_password", "")
        self.request.other.pop("correction_password", None)
        if form.pop("check_password", None):
            return self.check_password()
        return super(CorrectAnalysisForm, self).__call__()

    def check_password(self):
        """Tell the form whether the password is correct
        """
        PostOnly(self.request)
        CheckAuthenticator(self.request)
        error = None
        try:
            signature.check_password(self.password)
        except signature.SignatureError as exc:
            error = exc.message_text
        self.request.response.setHeader("Content-Type", "application/json")
        return json.dumps({"error": error})

    def render(self):
        html = super(CorrectAnalysisForm, self).render()
        keys = get_recorded_keys(self.analysis)
        if not keys:
            return html
        if RESULT in keys:
            keys.add("ResultOther")
        if MARKER not in html:
            raise ValueError("The form of the core has changed")
        url = "{}/edit_analysis_modal".format(api.get_url(self.analysis))
        script = REASON % tuple(
            json.dumps(value).replace("<", "\\u003c")
            for value in (sorted(keys), url))
        return html.replace(MARKER, script + MARKER, 1)

    def handle_submit(self):
        reason = self.request.form.get("correction_reason", "").strip()
        if not reason or not self.password:
            # Raises an error if it changes a stored value
            return super(CorrectAnalysisForm, self).handle_submit()
        PostOnly(self.request)
        try:
            signature.check_password(self.password)
        except signature.SignatureError as exc:
            # Raising it would undo the count of the wrong passwords
            self.request.response.setStatus(403)
            logger.warning("Correction of %s refused: %s", api.get_id(
                self.analysis), exc.message_text)
            return
        with correcting(reason):
            super(CorrectAnalysisForm, self).handle_submit()
