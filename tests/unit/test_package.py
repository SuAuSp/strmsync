"""Package-level smoke tests."""

import strmsync


def test_package_version() -> None:
    assert strmsync.__version__ == "0.1.0"

