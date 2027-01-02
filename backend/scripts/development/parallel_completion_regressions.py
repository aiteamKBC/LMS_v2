"""Isolated audit runner; no migrations, dotenv, external services or live DB."""
import ast
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'backend'))
OUT = ROOT / 'backend/.qa-tmp/parallel-completion-20270102'

def main():
    mode = sys.argv[1]
    baseline = 'baseline' in sys.argv[2:]
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings_coaching_recordings_test',
        DJANGO_USE_SQLITE='true', RUN_APP_ON_TEST_BRANCH='false',
        USE_SECURITY_TEST_BRANCH='false', CURRICULUM_WARM='0')
    sys.argv = ['manage.py', 'test']
    read = Path.read_text
    connect = socket.socket.connect
    def local_only(sock, address):
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return connect(sock, address)
        raise AssertionError('External network disabled')
    def blocked(*args, **kwargs):
        raise AssertionError('External network disabled')
    with patch.object(Path, 'read_text', lambda p,*a,**kw: '' if p.name.startswith('.env') else read(p,*a,**kw)), \
         patch.object(socket.socket, 'connect', local_only), patch.object(socket.socket, 'connect_ex', blocked):
        import django
        from django.conf import settings
        assert all(d['ENGINE']=='django.db.backends.sqlite3' for d in settings.DATABASES.values())
        for d in settings.DATABASES.values(): d['NAME']=':memory:'
        django.setup()
        if baseline:
            for name, functions in {
                'live_session_progress': ['read_catalogue_live_credits','project_live_credits'],
                'my_learning': ['load_context', 'assemble_cards'],
                'my_learning_ksbs': ['card_ksb_progress'],
            }.items():
                module=importlib.import_module('learner_api.'+name)
                code=subprocess.check_output(['git','show','HEAD:backend/learner_api/'+name+'.py'],cwd=ROOT,text=True)
                tree=ast.parse(code)
                for node in tree.body:
                    if isinstance(node,ast.FunctionDef) and node.name in functions:
                        exec(compile(ast.Module(body=[node],type_ignores=[]),'<unchanged-reader>', 'exec'),module.__dict__)
        if mode=='shared':
            from learner_api.run_attendance_learning_tests import SUITES
            names=SUITES
        else:
            names=['curriculum_api.meetings.tests.tests_manual_live_completion.BulkManualCompletionPersistenceTests']
        suite=unittest.defaultTestLoader.loadTestsFromNames(names)
        result=unittest.TextTestRunner(verbosity=0).run(suite)
        data=dict(mode=mode,baseline=baseline,tests=result.testsRun,
            failures=[dict(test=str(t),trace=trace) for t,trace in result.failures],
            errors=[dict(test=str(t),trace=trace) for t,trace in result.errors],
            skipped=[dict(test=str(t),reason=reason) for t,reason in result.skipped],
            isolated=True)
        (OUT/(mode+('-baseline' if baseline else '-current')+'.json')).write_text(json.dumps(data,indent=2))
        print(json.dumps({k:v for k,v in data.items() if k not in ('failures','errors','skipped')}))
        return 0 if result.wasSuccessful() and not result.skipped else 1

if __name__=='__main__': sys.exit(main())
