"""One manually authenticated SSH preflight. Read-only; never deploys/restarts.

Run from PowerShell using the repository Python. Only hashes/identity metadata
cross SSH. No source, private receipts, credentials or learner data are uploaded.
"""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT/'backend/.qa-tmp/parallel-completion-20270102'

REMOTE = r'''
import hashlib,json,pathlib,socket,subprocess,sys
from urllib.parse import urlsplit
ROOT=pathlib.Path('/var/www/LMS_v2')
report={'mode':'READ_ONLY_PREFLIGHT','deployment':'NOT_RUN','checks':{},'blockers':[]}
def check(name,actual,expected):
    passed=actual==expected
    report['checks'][name]=passed
    if not passed: report['blockers'].append(name)
    return passed
def command(args):
    return subprocess.check_output(args,cwd=ROOT,text=True,stderr=subprocess.DEVNULL).strip()
def digest(path):
    return hashlib.sha256(path.read_bytes().replace(b'\r\n',b'\n')).hexdigest() if path.is_file() else None
try:
    if not check('hostname',socket.gethostname().split('.')[0],'srv1915049'): raise RuntimeError('identity')
    if not check('checkout_path',str(ROOT.resolve()),str(ROOT)): raise RuntimeError('identity')
    check('branch',command(['git','branch','--show-current']),'dev')
    report['deployed_commit']=command(['git','rev-parse','HEAD'])
    check('base_commit',report['deployed_commit'],EXPECT['commit'])
    check('origin',hashlib.sha256(command(['git','remote','get-url','origin']).encode()).hexdigest(),EXPECT['origin'])
    # No reset, stash, clean, pull or mutation is permitted by this preflight.
    check('clean_checkout',command(['git','status','--porcelain','--untracked-files=all']),'')
    for name,expected in EXPECT['readers'].items():check('reader_preimage:'+name,digest(ROOT/name),expected)
    for name,expected in EXPECT['dependencies'].items():check('preserved_dependency:'+name,digest(ROOT/name),expected)
    for name,expected in EXPECT['receipts'].items():
        path=ROOT/name
        check('private_receipt:'+name,hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None,expected)
    for name,expected in EXPECT['routing'].items():
        path=pathlib.Path(name)
        check('reviewed_routing:'+name,hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None,expected)
    probe = """
import json,os,sys
from urllib.parse import urlsplit
import psycopg
env=dict(part.split('=',1) for part in open('/proc/'+sys.argv[1]+'/environ','rb').read().decode().split('\\0') if '=' in part)
value=env.get('NEW_ENDPOINT_URL','')
url=urlsplit(value)
if not url.hostname or not url.hostname.endswith('.aws.neon.tech') or url.hostname.split('.')[0].removesuffix('-pooler')!='ep-odd-grass-ab4t9q2o' or url.path!='/neondb':
    print(json.dumps({'attested':False,'reason':'Dev endpoint mismatch'}));sys.exit(0)
try:
    with psycopg.connect(value,connect_timeout=10,autocommit=True) as db:
        db.execute('BEGIN READ ONLY')
        with db.cursor() as cursor:
            cursor.execute(\"SELECT current_database(),current_setting('neon.branch_id'),current_setting('transaction_read_only')\")
            identity=cursor.fetchone()
        db.execute('ROLLBACK')
    print(json.dumps({'attested':identity==('neondb','br-raspy-sky-abvs8lq9','on')}))
except Exception as exc:
    print(json.dumps({'attested':False,'error_type':type(exc).__name__}))
"""
    interpreter=ROOT/'backend/venv/bin/python'
    for unit in ('lms-learner.service','lms-curriculum.service','lms-coach.service'):
        values=command(['systemctl','show',unit,'--property=MainPID,WorkingDirectory,ActiveState,PartOf,PropagatesStopTo'])
        props=dict(line.split('=',1) for line in values.splitlines() if '=' in line)
        check(unit+':active',props.get('ActiveState'),'active')
        check(unit+':working_directory',props.get('WorkingDirectory'),str(ROOT/'backend'))
        check(unit+':no_shared_restart_dependency',bool(props.get('PartOf') or props.get('PropagatesStopTo')),False)
        pid=props.get('MainPID','0')
        if pid.isdigit() and int(pid)>0 and interpreter.is_file():
            result=json.loads(command([str(interpreter),'-c',probe,pid]))
            check(unit+':readonly_dev_database',result.get('attested'),True)
        else:check(unit+':process_probe_available',False,True)
except Exception as exc:
    report['blockers'].append('preflight_exception:'+type(exc).__name__)
report['status']='PREFLIGHT_PASS_NOT_DEPLOYMENT_APPROVAL' if not report['blockers'] else 'BLOCKED'
print(json.dumps(report,indent=2))
sys.exit(0 if not report['blockers'] else 2)
'''


def main():
    acceptance=json.loads((OUT/'final-local-acceptance.json').read_text())
    assert acceptance['status']=='LOCAL_READER_CHECKS_PASS'
    bundle=json.loads((OUT/'dev-reader-bundle.private.json').read_text())
    receipt=json.loads((ROOT/'backend/.qa-tmp/milena-late-approval-with-source-20270102/commit-verified-result.private.json').read_text())
    dependencies={name:hashlib.sha256((ROOT/name).read_bytes().replace(b'\r\n',b'\n')).hexdigest()
                  for name in receipt['source_hashes'] if '.qa-tmp' not in name and name not in {r['path'] for r in bundle['files']}}
    name='backend/curriculum_api/module_progress_metrics.py'
    dependencies[name]=hashlib.sha256((ROOT/name).read_bytes().replace(b'\r\n',b'\n')).hexdigest()
    for item in bundle['files']:
        assert hashlib.sha256((ROOT/item['path']).read_bytes()).hexdigest()==item['workspace_sha256']
    expected=dict(commit=bundle['base_commit'],
        origin=hashlib.sha256(subprocess.check_output(['git','remote','get-url','origin'],cwd=ROOT,text=True).strip().encode()).hexdigest(),
        readers={r['path']:r['before_sha256'] for r in bundle['files']},dependencies=dependencies,
        receipts={str(p.relative_to(ROOT)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'backend/.runtime').glob('verified*.json')},
        routing=json.loads((ROOT/'backend/.qa-tmp/reconciliation-window-20261231/hostinger-routing-reviewed.json').read_text(encoding='utf-8-sig'))['files'])
    script='EXPECT='+repr(expected)+'\n'+REMOTE
    compile(script,'<readonly-host-preflight>','exec')
    # SSH retains its normal host-key verification and prompts in the user's terminal.
    result=subprocess.run(['ssh','-T','-o','ConnectTimeout=15','root@168.231.115.201','python3','-'],input=script,text=True,stdout=subprocess.PIPE)
    if result.stdout.strip():
        report=json.loads(result.stdout)
        (OUT/'hosted-preflight.private.json').write_text(json.dumps(report,indent=2))
        print(json.dumps(report,indent=2))
    else:print('No hosted receipt. SSH authentication/connection did not complete; nothing deployed.')
    return result.returncode


if __name__=='__main__':
    raise SystemExit(main())
