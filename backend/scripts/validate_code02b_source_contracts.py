"""Framework-free source contracts: no network, subprocess or database drivers."""
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config.safe_diagnostics import install_stream_redaction, redact
install_stream_redaction()


def no_external_io(event, args):
    if event in {'socket.connect', 'socket.getaddrinfo', 'subprocess.Popen', 'sqlite3.connect'}:
        raise AssertionError('External IO prohibited in standalone source contracts')
    if event == 'import' and args[0].split('.')[0] in {'django', 'psycopg', 'psycopg2'}:
        raise AssertionError('Framework/database startup prohibited in standalone contracts')


sys.addaudithook(no_external_io)
names = ['curriculum_api.catalogue.tests.parity.test_' + name + '_standalone'
         for name in ('boundary', 'media_delivery', 'schema_reads', 'programme_identity')]
result = unittest.TextTestRunner(stream=io.StringIO()).run(unittest.defaultTestLoader.loadTestsFromNames(names))
report = {'suites': names, 'tests_run': result.testsRun,
          'failures': [{'test': t.id(), 'traceback': e} for t, e in result.failures],
          'errors': [{'test': t.id(), 'traceback': e} for t, e in result.errors],
          'skipped': [(t.id(), reason) for t, reason in result.skipped]}
path = Path(sys.argv[1])
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(redact(report), indent=2), encoding='utf-8')
print(json.dumps({'tests': result.testsRun, 'failures': len(result.failures), 'errors': len(result.errors), 'skipped': len(result.skipped)}))
raise SystemExit(not result.wasSuccessful())
