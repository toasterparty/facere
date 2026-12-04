"""The name grammar and Facere's directory patterns, without a project."""

import pytest

from facere._match import matches_directory, validate_pattern
from facere._names import (
    ParsedTarget,
    TargetError,
    TargetKind,
    is_assignment,
    is_name_part,
    join_name,
    parse_target,
)


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ("lib.test", (TargetKind.NAME, None, "lib.test", None)),
        ("server.*", (TargetKind.NAME, None, "server.*", None)),
        ("*.release", (TargetKind.NAME, None, "*.release", None)),
        ("page[about]", (TargetKind.NAME, None, "page", "about")),
        (
            "lib/fac.py::server.release.run",
            (TargetKind.FILE_NAME, "lib/fac.py", "server.release.run", None),
        ),
        ("my.lib/fac.py::x", (TargetKind.FILE_NAME, "my.lib/fac.py", "x", None)),
        ("fac.py::page[about]", (TargetKind.FILE_NAME, "fac.py", "page", "about")),
        ("build/a.o", (TargetKind.PATH, None, "build/a.o", None)),
        ("./a.o", (TargetKind.PATH, None, "./a.o", None)),
        ("build\\a.o", (TargetKind.PATH, None, "build\\a.o", None)),
        ("./a=b", (TargetKind.PATH, None, "./a=b", None)),
        ("build/app/[slug]", (TargetKind.PATH, None, "build/app/[slug]", None)),
    ],
)
def test_a_target_is_a_file_name_a_path_or_a_dotted_name(
    text: str, parsed: tuple[TargetKind, str | None, str, str | None]
) -> None:
    assert parse_target(text) == ParsedTarget(*parsed, text)


@pytest.mark.parametrize(
    "text", ["te*", "a@b", "**", "a,b", "a..b", ".a", "", "lib/fac.py::", "::x", "a=b c"]
)
def test_a_target_holding_a_character_outside_the_grammar_or_no_fac_py_fails(text: str) -> None:
    with pytest.raises(TargetError, match=r"^target "):
        parse_target(text)


@pytest.mark.parametrize(
    ("text", "is_set"),
    [
        ("PORT=/dev/ttyUSB2", True),
        ("CC=", True),
        ("_x=1", True),
        ("./a=b", False),
        ("a.b=1", False),
        ("1A=b", False),
        ("PORT", False),
    ],
)
def test_an_argument_sets_a_variable_where_its_text_before_the_first_equals_is_an_identifier(
    text: str, is_set: bool
) -> None:
    assert is_assignment(text) is is_set


@pytest.mark.parametrize("text", ["a", "A-1_b", "0"])
def test_a_name_part_holds_letters_digits_underscores_and_dashes(text: str) -> None:
    assert is_name_part(text)


@pytest.mark.parametrize("text", ["", "a.b", "a b", "*", "@", "a/b", "café"])
def test_a_name_part_holds_nothing_else(text: str) -> None:
    assert not is_name_part(text)


def test_a_name_joins_its_parts_with_dots() -> None:
    assert join_name(("lib", "release", "cc")) == "lib.release.cc"
    assert join_name(()) == ""


@pytest.mark.parametrize(
    ("pattern", "path", "is_match"),
    [
        ("vendor", "vendor", True),
        ("vendor", "lib/vendor", False),
        ("vendor", "vendored", False),
        ("**/node_modules", "node_modules", True),
        ("**/node_modules", "a/b/node_modules", True),
        ("**/node_modules", "a/node_modules/x", False),
        ("third_party/*", "third_party/x", True),
        ("third_party/*", "third_party/x/y", False),
        ("third_party/*", "third_party", False),
        ("lib*", "library", True),
        ("lib*", "Library", False),
        ("a/**/c", "a/c", True),
        ("a/**/c", "a/b/b/c", True),
        ("./vendor/", "vendor", True),
    ],
)
def test_a_directory_pattern_matches_star_within_a_part_and_double_star_across_parts(
    pattern: str, path: str, is_match: bool
) -> None:
    assert matches_directory(validate_pattern("fac.exclude", pattern), path) is is_match


@pytest.mark.parametrize(
    "pattern", ["", ".", "/vendor", "../x", "a/../b", "a?", "[ab]", "a]", "a**", "**b/c", 3]
)
def test_a_pattern_that_is_empty_leaves_the_root_holds_reserved_syntax_or_splits_double_star_fails(
    pattern: object,
) -> None:
    with pytest.raises(ValueError, match=r"^fac\.exclude "):
        validate_pattern("fac.exclude", pattern)


def test_a_pattern_holding_a_backslash_fails_naming_it_since_only_a_slash_separates_parts() -> None:
    with pytest.raises(
        ValueError, match=r"^fac\.exclude got 'third_party\\\\vendor', which holds '\\\\'"
    ):
        validate_pattern("fac.exclude", "third_party\\vendor")
