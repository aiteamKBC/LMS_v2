"""Exact-file release/rollback primitives; no SSH, service or database actions."""
import ast
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile

FILES = {
    'backend/learner_api/live_session_progress.py',
    'backend/learner_api/my_learning.py',
    'backend/learner_api/my_learning_ksbs.py',
}

def digest(content):
    return hashlib.sha256(content).hexdigest()

def paths(root, bundle):
    root=Path(root).resolve()
    if {entry['path'] for entry in bundle['files']} != FILES or len(bundle['files'])!=len(FILES):
        raise RuntimeError('Release must contain exactly the approved reader files')
    result=[]
    for entry in bundle['files']:
        requested=root/entry['path']
        target=requested.resolve()
        if not target.is_relative_to(root/'backend') or requested.is_symlink() or any(p.is_symlink() for p in requested.parents if p!=root):
            raise RuntimeError('Release target is outside the approved backend')
        result.append((entry,target))
    return result

def atomic_bytes(target,content,mode,owner=None):
    target=Path(target)
    handle=tempfile.NamedTemporaryFile(dir=target.parent,prefix='.parallel-release-',delete=False)
    temporary=Path(handle.name)
    try:
        with handle:
            handle.write(content);handle.flush();os.fsync(handle.fileno())
        os.chmod(temporary,mode)
        if owner is not None and hasattr(os,'chown'):os.chown(temporary,*owner)
        os.replace(temporary,target)
    finally:
        if temporary.exists():temporary.unlink()

def apply(root,bundle,state_file):
    if Path(state_file).exists():raise RuntimeError('Release backup already exists; preserve it')
    targets=paths(root,bundle)
    backups=[]
    for entry,target in targets:
        old=target.read_bytes()
        new=base64.b64decode(entry['content_b64'],validate=True)
        if digest(old)!=entry['before_sha256'] or digest(new)!=entry['after_sha256']:
            raise RuntimeError('Reader preimage or bundle hash differs; no files changed')
        ast.parse(new.decode('utf-8-sig'),filename=entry['path'])
        stat=target.stat()
        backups.append(dict(path=entry['path'],content_b64=base64.b64encode(old).decode(),
            before_sha256=digest(old),after_sha256=digest(new),mode=stat.st_mode & 0o777,uid=stat.st_uid,gid=stat.st_gid))
    state=dict(status='PREPARED',files=backups)
    Path(state_file).write_text(json.dumps(state,indent=2))
    try:
        for (entry,target),backup in zip(targets,backups):
            if digest(target.read_bytes())!=backup['before_sha256']:
                raise RuntimeError('Concurrent reader change detected during release')
            atomic_bytes(target,base64.b64decode(entry['content_b64']),backup['mode'],(backup['uid'],backup['gid']))
        state['status']='APPLIED'
        Path(state_file).write_text(json.dumps(state,indent=2))
    except Exception:
        rollback(root,state_file)
        raise
    return state

def rollback(root,state_file):
    state=json.loads(Path(state_file).read_text())
    targets=paths(root,state)
    # Check every file before restoring any. Preserve concurrent changes.
    for entry,target in targets:
        if digest(target.read_bytes()) not in {entry['before_sha256'],entry['after_sha256']}:
            raise RuntimeError('Concurrent reader change blocks automatic rollback')
        if digest(base64.b64decode(entry['content_b64'],validate=True))!=entry['before_sha256']:
            raise RuntimeError('Rollback backup integrity check failed')
    for entry,target in targets:
        atomic_bytes(target,base64.b64decode(entry['content_b64']),entry['mode'],(entry['uid'],entry['gid']))
    state['status']='ROLLED_BACK'
    Path(state_file).write_text(json.dumps(state,indent=2))
    return state
