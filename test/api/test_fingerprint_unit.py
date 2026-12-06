"""Which parts of a rule's fingerprint name the values that changed, as the state keeps them."""

from facere._fingerprint import Fingerprint, find_changed_values

CURRENT = Fingerprint(
    "code",
    (("cflags", "cflags-1"), ("env", "env-parameter-1")),
    (("env", "env-1"), ("epoch", "epoch-1"), ("python", "python-1")),
)


def test_the_parts_are_the_code_then_each_value_then_each_setting() -> None:
    assert CURRENT.to_parts() == (
        ("code", "code"),
        ("cflags", "cflags-1"),
        ("env", "env-parameter-1"),
        ("env", "env-1"),
        ("epoch", "epoch-1"),
        ("python", "python-1"),
    )


def test_nothing_recorded_names_no_value() -> None:
    assert find_changed_values(None, CURRENT) is None


def test_changed_code_names_no_value() -> None:
    recorded = (
        ("code", "code-0"),
        ("cflags", "cflags-0"),
        ("env", "env-parameter-1"),
        ("env", "env-1"),
        ("epoch", "epoch-1"),
        ("python", "python-1"),
    )

    assert find_changed_values(recorded, CURRENT) is None


def test_a_changed_setting_is_told_from_a_parameter_of_its_name() -> None:
    recorded = (
        ("code", "code"),
        ("cflags", "cflags-1"),
        ("env", "env-parameter-1"),
        ("env", "env-0"),
        ("epoch", "epoch-1"),
        ("python", "python-1"),
    )

    assert find_changed_values(recorded, CURRENT) == ("env",)


def test_a_changed_parameter_is_told_from_a_setting_of_its_name() -> None:
    recorded = (
        ("code", "code"),
        ("cflags", "cflags-0"),
        ("env", "env-parameter-0"),
        ("env", "env-1"),
        ("epoch", "epoch-0"),
        ("python", "python-1"),
    )

    assert find_changed_values(recorded, CURRENT) == ("cflags", "env", "epoch")


def test_a_value_the_record_lacks_is_named() -> None:
    recorded = (
        ("code", "code"),
        ("cflags", "cflags-1"),
        ("env", "env-1"),
        ("epoch", "epoch-1"),
        ("python", "python-1"),
    )

    assert find_changed_values(recorded, CURRENT) == ("env",)
