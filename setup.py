# -*- coding: utf-8 -*-

from setuptools import find_packages
from setuptools import setup

setup(
    name="senaite.inhouse",
    version="0.1.0",
    description="In-house customization of SENAITE LIMS",
    license="GPLv2",
    packages=find_packages("src"),
    package_dir={"": "src"},
    namespace_packages=["senaite"],
    include_package_data=True,
    zip_safe=False,
    install_requires=[
        "setuptools",
        "senaite.lims",
    ],
    entry_points="""
      [z3c.autoinclude.plugin]
      target = plone
      """,
)
