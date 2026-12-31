# -*- coding: utf-8 -*-
"""Sample numbering rules, free of any Plone dependency

    Internal request            AN-<project code>-<4 digits>
    Factory or external request AN-FACT<2-digit year>-<4 digits>
    No project code yet         AN-<4 characters of project name>-<4 digits>

Each prefix has its own sequence.
"""

import re

INTERNAL = "internal"
FACTORY = "factory"
PRECODE = "precode"

ORIGINS = (
    (INTERNAL, u"연구소 내부"),
    (FACTORY, u"공장 또는 외부"),
    (PRECODE, u"과제코드 부여 전"),
)

CODE_REGEX = re.compile(r"^[A-Z0-9]+$")
NAME_REGEX = re.compile(r"^[A-Z0-9]{4}$")
# Would read as a factory request
RESERVED_REGEX = re.compile(r"^FACT[0-9]{2}$")


class NumberingError(ValueError):
    """The request data does not allow to build a sample number

    `str()` of the error is UTF-8, `message_text` is unicode
    """
    def __init__(self, text):
        self.message_text = text
        super(NumberingError, self).__init__(text.encode("utf-8"))


def normalize(value):
    """Return the value as entered in a sample number: trimmed, upper case
    """
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    return (value or u"").strip().upper()


def check_code(code):
    """Raise an error if the normalized project code is not allowed
    """
    if not CODE_REGEX.match(code):
        raise NumberingError(
            u"과제코드는 하이픈(-) 없이 영문자와 숫자로만 입력해야 합니다.")
    if RESERVED_REGEX.match(code):
        raise NumberingError(
            u"'FACT+연도'는 공장·외부 의뢰 번호이므로 "
            u"과제코드로 사용할 수 없습니다.")


def get_prefix(origin, code, name, year):
    """Return the sample number without the sequence, e.g. AN-FACT26
    """
    code = normalize(code)
    name = normalize(name)

    if origin == FACTORY:
        return "AN-FACT{:02d}".format(year % 100)

    if origin == INTERNAL:
        if not code:
            raise NumberingError(u"연구소 내부 의뢰는 과제코드를 입력해야 합니다.")
        check_code(code)
        return str("AN-" + code)

    if origin == PRECODE:
        if code:
            raise NumberingError(
                u"과제코드가 있으면 의뢰 구분을 '연구소 내부'로 선택하십시오.")
        if not NAME_REGEX.match(name):
            raise NumberingError(
                u"과제코드 부여 전 의뢰는 과제명 약어를 "
                u"영문자·숫자 4자리로 입력해야 합니다.")
        return str("AN-" + name)

    raise NumberingError(u"의뢰 구분을 선택하십시오.")


def make_number(prefix, sequence):
    return "{}-{:04d}".format(prefix, sequence)
