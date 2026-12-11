"""Phase 0: the simplest possible test. If this fails, the project setup is broken."""

import reviewly


def test_package_imports() -> None:
    assert reviewly.__version__ == "0.1.0"
