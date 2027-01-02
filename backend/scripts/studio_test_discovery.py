"""Run standalone Studio suites without reconfiguring the discovery process."""
from pathlib import Path
import subprocess
import sys
import unittest


def standalone_suite(script):
    script = Path(script).resolve()

    def run():
        result = subprocess.run(
            [sys.executable, str(script)], cwd=script.parent.parent,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            timeout=240,
        )
        # Retain the child suite's counts and failures in CI logs.
        print(result.stdout, end='')
        if result.returncode:
            raise AssertionError(f'{script.name} exited with {result.returncode}\n{result.stdout}')

    return unittest.TestSuite([unittest.FunctionTestCase(run, description=script.name)])
