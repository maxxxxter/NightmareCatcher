"""Verweis auf ``ncommon.measure.tracer`` (seit 2.1 Teil der gemeinsamen Mess-Bibliothek).

Das Modul wird unter seinem alten Namen eingehängt, damit ``import tracer``
weiter dasselbe Modulobjekt liefert (auch für Tests, die Funktionen ersetzen).
"""
from __future__ import annotations

import _paths  # noqa: F401  - macht ncommon importierbar

import sys

from ncommon.measure import tracer as _impl

sys.modules[__name__] = _impl
