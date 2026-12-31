# -*- coding: utf-8 -*-

from senaite.core.interfaces import ISenaiteCore
from senaite.lims.interfaces import ISenaiteLIMS


class ISenaiteInhouseLayer(ISenaiteCore, ISenaiteLIMS):
    """Browser layer, present on sites where the add-on is installed

    Extends the layers of the core so that views and viewlets registered for it
    take precedence.
    """
