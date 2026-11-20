import pytest

from kodoku.license import detect, identify, is_license_file, matches_declared

MIT = """MIT License\n\nCopyright (c) 2012 Someone\n\nPermission is hereby granted, free of charge, to any person
obtaining a copy of this software ... The above copyright notice and this permission notice shall be included"""
APACHE = "Apache License\n   Version 2.0, January 2004\n   http://www.apache.org/licenses/"
GPL3 = "GNU GENERAL PUBLIC LICENSE\n Version 3, 29 June 2007"
GPL2 = "GNU GENERAL PUBLIC LICENSE\n Version 2, June 1991"
LGPL3 = "GNU LESSER GENERAL PUBLIC LICENSE\n Version 3, 29 June 2007\n This version of the GNU Lesser General Public License incorporates the terms of version 3 of the GNU General Public License"
LGPL21 = "GNU LESSER GENERAL PUBLIC LICENSE\n Version 2.1, February 1999"
AGPL3 = "GNU AFFERO GENERAL PUBLIC LICENSE\n Version 3, 19 November 2007 ... GNU General Public License"
BSD3 = "Redistribution and use in source and binary forms, with or without modification ... Neither the name of the copyright holder"
BSD2 = "Redistribution and use in source and binary forms, with or without modification, are permitted"
ISC = "Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee"


@pytest.mark.parametrize("text, spdx", [
    (MIT, "MIT"), (APACHE, "Apache-2.0"), (GPL3, "GPL-3.0"), (GPL2, "GPL-2.0"), (LGPL3, "LGPL-3.0"),
    (LGPL21, "LGPL-2.1"), (AGPL3, "AGPL-3.0"), (BSD3, "BSD-3-Clause"), (BSD2, "BSD-2-Clause"), (ISC, "ISC"),
    ("This project is licensed under the MIT License.", "MIT"),
    ("All rights reserved. Do not copy.", None),
    ("", None),
])
def test_identify(text, spdx):
    assert identify(text) == spdx


def test_identify_ignores_case_and_line_wrapping():
    assert identify("permission is hereby\n granted, FREE of charge ... the above copyright notice and\nthis permission notice") == "MIT"


def test_lgpl_project_shipping_gpl_text_is_lgpl_only():
    assert detect({"COPYING": GPL3, "COPYING.LESSER": LGPL3}) == ["LGPL-3.0"]


def test_dual_license_reports_both():
    assert detect({"LICENSE-MIT": MIT, "LICENSE-APACHE": APACHE}) == ["Apache-2.0", "MIT"]


def test_unknown_license_reports_nothing():
    assert detect({"LICENSE": "Custom terms: be nice."}) == []


@pytest.mark.parametrize("path, yes", [
    ("LICENSE", True), ("LICENSE.txt", True), ("License.md", True), ("LICENCE", True), ("COPYING", True),
    ("COPYING.LESSER", True), ("LICENSE-MIT", True), ("NOTICE", True), ("UNLICENSE", True),
    ("docs/LICENSE", True), ("licenses.py", False), ("license_check.js", False), ("README", False),
])
def test_is_license_file(path, yes):
    assert is_license_file(path) is yes


@pytest.mark.parametrize("detected, declared, expect", [
    (["Apache-2.0"], "Apache-2.0", True),
    (["LGPL-3.0"], "LGPL (repo license file)", True),
    (["LGPL-3.0"], "LGPL-2.1", False),
    (["LGPL-3.0"], "GPL", False),
    (["BSD-3-Clause"], "MIT", False),
    (["MIT"], None, None),
    (["MIT"], "   ", None),
    ([], "MIT", None),
])
def test_matches_declared(detected, declared, expect):
    assert matches_declared(detected, declared) is expect
