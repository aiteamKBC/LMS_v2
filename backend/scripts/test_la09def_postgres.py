"""LA-09D/E/F Coach expiry gate on verified disposable PostgreSQL."""
import test_ksb_teams_postgres as harness


harness.SUITES = [
    "read_models.tests.SharedReadModelTests",
    "coach_api.tests_dashboard_sections.DashboardPostgresProjectionTests",
]
harness.EXPECTED_CASES = 23


if __name__ == "__main__":
    raise SystemExit(harness.main())
