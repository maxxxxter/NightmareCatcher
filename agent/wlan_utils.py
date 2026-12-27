"""Verweis auf ``ncommon.measure.wlan`` (seit 2.1 Teil der gemeinsamen Mess-Bibliothek).

Das Modul wird unter seinem alten Namen eingehängt, damit ``import wlan_utils``
weiter dasselbe Modulobjekt liefert (auch für Tests, die Funktionen ersetzen).
"""
from __future__ import annotations

import _paths  # noqa: F401  - macht ncommon importierbar

import sys

from ncommon.measure import wlan as _impl

sys.modules[__name__] = _impl
