# -*- coding: utf-8 -*-

from archetypes.schemaextender.field import ExtensionField
from bika.lims import api


class LockableField(ExtensionField):
    """Base of the sample fields that can no longer be changed at some point
    """

    def is_locked(self, instance):
        raise NotImplementedError()

    def clean(self, value):
        return value or ""

    def get_stored(self, instance):
        """Return the stored value or an empty string

        `get` calls `set` if the sample has no value yet, which is the case in
        samples that were registered before the field existed.
        """
        try:
            value = self.getStorage(instance).get(self.getName(), instance)
        except AttributeError:
            return ""
        return self.clean(value)

    def checkPermission(self, mode, instance):
        if mode in ("w", "write", "edit", "set") and self.is_locked(instance):
            return False
        return super(LockableField, self).checkPermission(mode, instance)

    def set(self, instance, value, **kw):
        if self.is_locked(instance):
            if self.clean(value) != self.get_stored(instance):
                raise ValueError("{} of {} cannot be changed".format(
                    self.getName(), api.get_id(instance)))
        super(LockableField, self).set(instance, value, **kw)
