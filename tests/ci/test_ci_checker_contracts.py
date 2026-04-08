from __future__ import annotations

import sys

from tests.helpers.ci_checker import run_checker_main


class _FailingChecker:
    @staticmethod
    def main(*_args):
        print("failure detail", file=sys.stderr)
        return 1


def test_checker_exit_code_and_stderr_semantics() -> None:
    code, stderr = run_checker_main(_FailingChecker)
    assert code == 1
    assert "failure detail" in stderr
