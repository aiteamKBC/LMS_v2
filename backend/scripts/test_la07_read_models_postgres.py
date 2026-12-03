"""Exercise read-model outbox transactions in disposable PostgreSQL."""
import test_ksb_teams_postgres as harness


harness.SUITES = [
    "read_models.tests.SharedReadModelTests",
    "read_models.tests.PerformanceSampleTests",
]
harness.EXPECTED_CASES = 23


if __name__ == "__main__":
    raise SystemExit(harness.main())
