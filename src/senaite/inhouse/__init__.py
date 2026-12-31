# -*- coding: utf-8 -*-

import logging

from zope.i18nmessageid import MessageFactory

PRODUCT_NAME = "senaite.inhouse"

logger = logging.getLogger(PRODUCT_NAME)

# Archetypes looks up the description of a widget as an attribute name, so the
# message id must be ASCII. The Korean text goes into the default.
messageFactory = MessageFactory(PRODUCT_NAME)
