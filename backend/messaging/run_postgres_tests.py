"""Messaging integration tests on the canonical, verified disposable PostgreSQL runner.

From backend:
  python -m messaging.run_postgres_tests --connection-file <JSON> --data-directory <cluster>
Optional positional arguments select modules or TestClass.test_name labels.
The connection file must name an empty local lms_gate_* database; the shared
runner verifies its server directory before creating and destroying its test DB.
No application database configuration or external service is used.
"""
import argparse
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection-file', required=True)
    parser.add_argument('--data-directory', required=True)
    parser.add_argument('tests', nargs='*')
    args = parser.parse_args()
    suites = args.tests or ['messaging.test_messaging', 'messaging.test_realtime', 'messaging.test_safety']
    suites = [name if name.startswith(('messaging.', 'learner_api.'))
              else 'messaging.test_messaging.' + name for name in suites]
    sys.argv = [sys.argv[0], '--connection-file', args.connection_file,
                '--data-directory', args.data_directory, '--messaging',
                *[part for suite in suites for part in ('--suite', suite)]]
    from curriculum_api.run_local_teams_tests import main as run_verified
    run_verified()


if __name__ == '__main__':
    main()
