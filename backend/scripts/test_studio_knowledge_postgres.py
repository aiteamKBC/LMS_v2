"""Disposable pgvector integration/benchmark runner; never loads deployment settings.

Creates only a labelled loopback Docker test container, verifies ownership and a
fresh database before writes, denies non-test network/DB connections, and removes
only that container. Uses installed dependencies and the pinned local image.
"""
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'backend'), str(ROOT/'backend/tmp/hybrid-rag-tools')]
IMAGE = 'pgvector/pgvector@sha256:2ba9ca5f2e7daa0f0e7723cba1ee9167bab54efd3640516a44ac1a928dd67e7a'


def docker(*args):
    return subprocess.run(['docker',*args],check=True,capture_output=True,text=True,timeout=60).stdout.strip()


def main():
    if '--migration-prerequisites' in sys.argv:
        raise SystemExit('The historical combined rehearsal is retired; use --migration-rehearsal.')
    import psycopg
    nonce = uuid.uuid4().hex
    name, database = 'lms-studio-rag-' + nonce[:12], 'studio_rag_' + nonce[:12]
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        port = listener.getsockname()[1]
    # Require the image locally. This runner never installs or pulls dependencies.
    docker('image','inspect',IMAGE)
    started = False
    try:
        docker('run','--detach','--rm','--name',name,'--label','lms.studio.disposable='+nonce,
            '--publish',f'127.0.0.1:{port}:5432','--env','POSTGRES_HOST_AUTH_METHOD=trust',
            '--env','POSTGRES_DB='+database,IMAGE)
        started = True
        details = json.loads(docker('inspect',name))[0]
        assert details['Config']['Labels']['lms.studio.disposable'] == nonce
        assert docker('port',name,'5432/tcp') == f'127.0.0.1:{port}'
        assert not any(m['Type']=='bind' for m in details['Mounts'])
        db_config = dict(host='127.0.0.1',port=port,user='postgres',dbname=database,connect_timeout=5)
        deadline = time.monotonic()+45
        while True:
            try:
                with psycopg.connect(**db_config,autocommit=True) as db:
                    actual,branch,version = db.execute("SELECT current_database(),current_setting('neon.branch_id',true),current_setting('server_version')").fetchone()
                    assert actual==database and not branch and version.startswith('18.')
                    assert db.execute("SELECT count(*) FROM pg_namespace WHERE nspname IN ('curriculum','Learner','studio_knowledge')").fetchone()[0]==0
                    db.execute('CREATE EXTENSION vector')
                    vector = db.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()[0]
                    assert vector=='0.8.6'
                break
            except psycopg.OperationalError:
                if time.monotonic()>deadline:
                    raise
                time.sleep(.5)
        print(json.dumps({'verified_disposable_database':database,'postgresql':version,'pgvector':vector,'image':IMAGE}))
        from django.apps import AppConfig
        from django.conf import settings
        apps = ['quiz_api','coach_api','learner_api','audit_api','manual_audit_api','curriculum_api','engagement_api',
            'enrolment_api','progress_reviews_api','knowledge_base','mobile_comms','studio_community','integrations','read_models','mcp_api','login','qms_api']
        settings.configure(SECRET_KEY='synthetic-studio-knowledge',USE_TZ=True,
            DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
            INSTALLED_APPS=['django.contrib.admin.apps.SimpleAdminConfig','django.contrib.auth','django.contrib.contenttypes','django.contrib.sessions']+
                [AppConfig(app,importlib.import_module(app)) for app in apps]+
                ['studio_knowledge_index.apps.StudioKnowledgeIndexConfig'],
            DATABASE_ROUTERS=['learner_api.routers.EnrolmentRouter'],
            DATABASES={'default':{'ENGINE':'django.db.backends.postgresql','HOST':'127.0.0.1','PORT':port,'USER':'postgres','NAME':database},
                       'enrolment':{'ENGINE':'django.db.backends.postgresql','HOST':'127.0.0.1','PORT':port,'USER':'postgres','NAME':database}},
            CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}},
            STUDIO_KNOWLEDGE_NAMESPACE='disposable:'+nonce,STUDIO_KNOWLEDGE_MODE='hybrid',
            STUDIO_AI_CONTENT_PROVIDER_ENABLED=True,STUDIO_KNOWLEDGE_ALLOW_PAID=False,
            MEDIA_ROOT=str(ROOT/'backend/tmp/unused-studio-knowledge-media'))
        original_connect = psycopg.connect
        def connect_guard(*args,**kwargs):
            assert not args and kwargs.get('host')=='127.0.0.1' and int(kwargs.get('port'))==port and kwargs.get('dbname')==database
            return original_connect(**kwargs)
        original_socket_connect = socket.socket.connect
        def network_guard(sock,address):
            if isinstance(address,tuple) and address[:2]==('127.0.0.1',port):
                return original_socket_connect(sock,address)
            raise AssertionError('External network forbidden in disposable RAG tests')
        with patch.object(psycopg,'connect',connect_guard),patch.object(socket.socket,'connect',network_guard):
            import django
            django.setup()
            if '--migration-rehearsal' in sys.argv:
                from rehearse_studio_index_migration import review
                review()
                from django.db import connections
                connections.close_all()
                return 0
            from learner_api.studio_ai.knowledge.tests_postgres import install, benchmark
            install()
            if '--optimization-vector-scale' in sys.argv:
                from benchmark_studio_optimization import scale
                scale()
                from django.db import connections
                connections.close_all()
                return 0
            if '--optimization-retrieval-scale' in sys.argv:
                from benchmark_studio_optimization import retrieval_scale
                retrieval_scale()
                from django.db import connections
                connections.close_all()
                return 0
            if '--pilot-rehearsal' in sys.argv:
                from rehearse_studio_pilot import review
                review()
                from django.db import connections
                connections.close_all()
                return 0
            if '--indexing-review' in sys.argv:
                from learner_api.studio_ai.knowledge.performance_review import indexing_review
                indexing_review()
                from django.db import connections
                connections.close_all()
                return 0
            if '--vector-review' in sys.argv:
                from learner_api.studio_ai.knowledge.vector_review import review
                review()
                from django.db import connections
                connections.close_all()
                return 0
            if '--performance-review' in sys.argv:
                from learner_api.studio_ai.knowledge.performance_review import review
                review('optimized' if '--optimized' in sys.argv else 'baseline')
                from django.db import connections
                connections.close_all()
                return 0
            labels = sys.argv[sys.argv.index('--test-label')+1].split(',') if '--test-label' in sys.argv else ['learner_api.studio_ai.knowledge.tests_postgres']
            suite = unittest.defaultTestLoader.loadTestsFromNames(labels)
            result = unittest.TextTestRunner(verbosity=2,stream=sys.stdout).run(suite)
            if result.wasSuccessful() and '--skip-benchmark' not in sys.argv:
                benchmark()
            from django.db import connections
            connections.close_all()
        return int(not result.wasSuccessful())
    finally:
        if started:
            details = json.loads(docker('inspect',name))[0]
            assert details['Config']['Labels']['lms.studio.disposable']==nonce
            docker('rm','--force',name)
            print('Removed verified disposable container:',name)


if __name__=='__main__':
    raise SystemExit(main())
