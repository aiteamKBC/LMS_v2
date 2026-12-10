"""Provision a fresh local PostgreSQL cluster for historical review regressions.

Never uses .env database credentials, migrations, shared databases or live APIs.
Requires locally installed initdb/pg_ctl. Run from the repository root.
"""
import argparse
import json
import inspect
import logging.config
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label',choices=['baseline','final'],default='final')
    parser.add_argument('--selector-only',action='store_true')
    parser.add_argument('--legacy-baseline', action='store_true')
    args=parser.parse_args()
    initdb,pgctl=shutil.which('initdb'),shutil.which('pg_ctl')
    assert initdb and pgctl,'Install local PostgreSQL binaries; no remote fallback is permitted'
    artifacts=ROOT/'.local/free-course-history-implementation'
    cluster=artifacts/('postgresql_'+uuid4().hex[:10])
    cluster.mkdir(parents=True)
    data=(cluster/'data').resolve()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    subprocess.run([initdb,'-D',str(data),'-U','postgres','-A','trust','--no-locale','-E','UTF8'],
                   check=True,capture_output=True,creationflags=flags,timeout=60)
    with (cluster/'startup.log').open('wb') as output:
        subprocess.run([pgctl,'-D',str(data),'-l',str(cluster/'server.log'),'-o',f'-h 127.0.0.1 -p {port}','-w','start'],
                       check=True,stdout=output,stderr=output,creationflags=flags,timeout=45)
    report={'cluster':str(cluster),'shared_database_connections':0,'label':args.label}
    try:
        with psycopg.connect(host='127.0.0.1',port=port,user='postgres',dbname='postgres',autocommit=True) as conn:
            actual,branch,version=conn.execute("SELECT current_setting('data_directory'),current_setting('neon.branch_id',true),version()").fetchone()
            assert Path(actual).resolve()==data and not branch
            report['version']=version
            conn.execute('CREATE DATABASE free_course_certificate_tests')
        os.environ['DJANGO_SETTINGS_MODULE']='config.settings_sqlite_test'
        os.environ['CURRICULUM_WARM']='0'
        from django.conf import settings
        for alias,config in settings.DATABASES.items():
            assert config['ENGINE']=='django.db.backends.sqlite3'
            settings.DATABASES[alias]={'ENGINE':'django.db.backends.postgresql','NAME':'free_course_certificate_tests',
                'HOST':'127.0.0.1','PORT':port,'USER':'postgres','PASSWORD':''}
        settings.CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}}
        # No ASGI server is exercised; avoid starting Daphne's Windows reactor.
        settings.INSTALLED_APPS=[app for app in settings.INSTALLED_APPS if app!='daphne']
        from django.db.backends.base.base import BaseDatabaseWrapper
        original=BaseDatabaseWrapper.ensure_connection
        def local_only(connection):
            config=connection.settings_dict
            assert config['HOST']=='127.0.0.1' and int(config['PORT'])==port
            assert config['NAME']=='free_course_certificate_tests'
            return original(connection)
        original_socket_connect=socket.socket.connect
        def local_network(sock,address):
            # Windows implements asyncio's private socketpair through loopback.
            socket_pair=any(frame.function=='_fallback_socketpair' and frame.filename==socket.__file__
                            for frame in inspect.stack())
            assert isinstance(address,tuple) and address[0] in ('127.0.0.1','::1') and (address[1]==port or socket_pair),'External network forbidden'
            return original_socket_connect(sock,address)
        with patch.object(BaseDatabaseWrapper,'ensure_connection',local_only),patch.object(logging.config,'dictConfig'),patch.object(socket.socket,'connect',local_network):
            import django
            django.setup()
            from learner_api import test_free_course_certificate_postgresql as tests
            tests.CLUSTER_DIRECTORY=data
            from learner_api import free_course_history
            if args.legacy_baseline:
                from learner_api import free_courses_view, free_course_attempts
                for module in (free_courses_view, free_course_attempts):
                    relative = Path(module.__file__).resolve().relative_to(ROOT).as_posix()
                    original_source = subprocess.check_output(['git','show','HEAD:'+relative],cwd=ROOT)
                    exec(compile(original_source,module.__file__,'exec'),module.__dict__)
            legacy_names = ['learner_api.tests_free_courses','learner_api.test_free_course_flow_no_db',
                'learner_api.test_free_course_progress_status_no_db','learner_api.test_free_course_unknown_dates_no_db',
                'learner_api.test_free_course_quiz_access_no_db','learner_api.test_free_course_assignments_no_db',
                'learner_api.tests_free_course_assignments_no_db','learner_api.test_free_course_hours.FreeCourseHoursTests']
            # Existing no-DB tests own native fixtures only. The new selector is
            # exercised unmocked against PostgreSQL below, including an unrelated owner.
            if args.selector_only:
                legacy_names = []
            with patch.object(free_course_history, 'activities', return_value=[]):
                legacy = (unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromNames(legacy_names))
                          if legacy_names else unittest.TestResult())
            from learner_api import test_free_course_history_postgresql as history_tests
            history_tests.CLUSTER_DIRECTORY=data
            suite=unittest.TestSuite() if args.legacy_baseline else unittest.defaultTestLoader.loadTestsFromNames(['learner_api.test_free_course_history_postgresql'])
            result=unittest.TextTestRunner(verbosity=2).run(suite)
            report.update(tests=result.testsRun+legacy.testsRun,failures=[(t.id(),trace) for t,trace in result.failures+legacy.failures],
                          errors=[(t.id(),trace) for t,trace in result.errors+legacy.errors],
                          skipped=[(t.id(),reason) for t,reason in result.skipped],passed=result.wasSuccessful() and legacy.wasSuccessful())
            from django.db import connections
            connections.close_all()
    finally:
        with (cluster/'shutdown.log').open('wb') as output:
            subprocess.run([pgctl,'-D',str(data),'-m','fast','-w','stop'],
                           check=True,stdout=output,stderr=output,creationflags=flags,timeout=45)
        report['cluster_stopped']=not (data/'postmaster.pid').exists()
        (artifacts/('legacy-baseline.json' if args.legacy_baseline else ('feature-'+args.label+'.json' if args.selector_only else 'phase1-'+args.label+'.json'))).write_text(json.dumps(report,indent=2),encoding='utf-8')
    return report['passed']


if __name__=='__main__':
    raise SystemExit(not main())
