"""Run the opt-in mobile facade suite against a disposable loopback PostgreSQL.

The shared isolated-cluster runner verifies the host, random port, empty data
directory and absence of a Neon branch before this callback is invoked.  This
runner deliberately excludes the mobile installation/migration group.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import sql

from test_source_activity_ksbs_postgres import main as isolated_main


BACKEND = Path(__file__).resolve().parents[1]
CONTRACT_MODULES = [
    path.stem
    for path in sorted((BACKEND / "mobile_integration_tests").glob("test_mobile*contract.py"))
]


def run(config):
    database = "kbc_rewards_test_review_la07"
    with psycopg.connect(**config, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))

    config_path = Path(config["host"] + "-mobile-la07.json")
    config_path = Path(os.environ.get("TEMP", str(BACKEND))) / config_path.name
    config_path.write_text(json.dumps({
        "host": config["host"],
        "port": config["port"],
        "dbname": database,
        "user": config["user"],
        "password": "",
    }), encoding="utf-8")
    environment = os.environ.copy()
    environment["KBC_MOBILE_ISOLATED_DB_CONFIG"] = str(config_path)
    environment["PYTHONPATH"] = os.pathsep.join(
        value for value in (str(BACKEND), environment.get("PYTHONPATH", "")) if value
    )
    totals = {"run": 0, "failures": 0, "errors": 0, "skipped": 0}
    succeeded = True
    for module in CONTRACT_MODULES:
        result = subprocess.run(
            [sys.executable, "-m", "unittest", module, "-q"],
            cwd=BACKEND / "mobile_integration_tests",
            env=environment,
            text=True,
            capture_output=True,
            timeout=300,
            check=False,
        )
        output = result.stdout + result.stderr
        print(f"===== {module} =====")
        print(output, end="")
        match = re.search(r"Ran (\d+) tests?", output)
        totals["run"] += int(match.group(1)) if match else 0
        failed = re.search(r"FAILED \(([^)]*)\)", output)
        if failed:
            for key, value in re.findall(r"(failures|errors|skipped)=(\d+)", failed.group(1)):
                totals[key] += int(value)
        else:
            skipped = re.search(r"OK \(skipped=(\d+)\)", output)
            totals["skipped"] += int(skipped.group(1)) if skipped else 0
        succeeded = succeeded and result.returncode == 0
    print("COUNTS " + " ".join(f"{key}={value}" for key, value in totals.items()))
    return succeeded


if __name__ == "__main__":
    import test_source_activity_ksbs_postgres as isolated

    isolated.run = run
    raise SystemExit(isolated_main())
