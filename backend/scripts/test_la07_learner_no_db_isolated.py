"""Run every Learner no-DB module in its own Django process.

This prevents module stubs, monkeypatches and configured settings from leaking
between otherwise independent tests.  Modules that configure their own Django
settings are intentionally excluded and retain their dedicated runners.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


BACKEND = Path(__file__).resolve().parents[1]
PREFIX = "LA07_RESULT="
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def modules() -> list[str]:
    result = []
    for path in sorted((BACKEND / "learner_api").rglob("*no_db.py")):
        source = path.read_text(encoding="utf-8")
        if "settings.configure(" in source:
            continue
        result.append(".".join(path.relative_to(BACKEND).with_suffix("").parts))
    return result


def worker(module: str) -> int:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ["NEON_BRANCH_ID"] = ""
    os.environ.pop("CACHE_URL", None)
    os.environ.pop("REDIS_URL", None)
    import django

    django.setup()
    suite = unittest.defaultTestLoader.loadTestsFromName(module)
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=1).run(suite)
    payload = {
        "module": module,
        "tests": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "output": stream.getvalue() if not result.wasSuccessful() else "",
    }
    print(PREFIX + json.dumps(payload, ensure_ascii=True))
    return 0 if result.wasSuccessful() else 1


def launch(module: str) -> dict:
    environment = os.environ.copy()
    environment["NEON_BRANCH_ID"] = ""
    environment.pop("CACHE_URL", None)
    environment.pop("REDIS_URL", None)
    completed = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--worker", module],
        cwd=BACKEND,
        env=environment,
        text=True,
        capture_output=True,
        timeout=180,
    )
    line = next((item for item in reversed(completed.stdout.splitlines()) if item.startswith(PREFIX)), "")
    if line:
        return json.loads(line[len(PREFIX):])
    return {"module": module, "tests": 0, "failures": 0, "errors": 1, "skipped": 0,
            "output": (completed.stdout + completed.stderr)[-8000:]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker")
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()
    if args.worker:
        return worker(args.worker)

    selected = args.only or modules()
    results = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as executor:
        futures = {executor.submit(launch, module): module for module in selected}
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            if result["failures"] or result["errors"]:
                print(f"FAIL {result['module']}: {result['failures']} failures, {result['errors']} errors")

    results.sort(key=lambda item: item["module"])
    totals = {key: sum(item[key] for item in results) for key in ("tests", "failures", "errors", "skipped")}
    print(json.dumps({"modules": len(selected), **totals}, sort_keys=True))
    if args.details:
        for result in results:
            if result["failures"] or result["errors"]:
                print(f"\n--- {result['module']} ---\n{result['output'][-12000:]}")
    return 1 if totals["failures"] or totals["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
