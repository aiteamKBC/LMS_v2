"""Run the component-save regression and chart cache suite in disposable PostgreSQL.

Uses the existing runner's database identity checks and shuts its cluster down.
Set LMS_TEST_PG_BIN to the installed PostgreSQL binary directory.
"""
import test_monthly_log_status_postgres as runner


if __name__ == '__main__':
    runner.SUITES = ['coach_api.test_component_chart_owner_postgres.ComponentChartOwnerTests']
    raise SystemExit(runner.main())
