"""Prepare and rehearse the scoped reader bundle locally; never deploys it."""
import ast
import base64
import copy
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import parallel_completion_release as release

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
FUNCTIONS={
    'backend/learner_api/live_session_progress.py':{'read_catalogue_live_credits','project_live_credits'},
    'backend/learner_api/my_learning.py':{'load_context','assemble_cards'},
    'backend/learner_api/my_learning_ksbs.py':{'card_ksb_progress'},
}

def outside_functions(tree,names):
    tree=copy.deepcopy(tree)
    tree.body=[ast.Expr(value=ast.Constant(value='approved-function:'+node.name))
        if isinstance(node,ast.FunctionDef) and node.name in names else node for node in tree.body]
    return ast.dump(tree,include_attributes=False)

def main():
    branch=subprocess.check_output(['git','branch','--show-current'],cwd=ROOT,text=True).strip()
    if branch!='dev':raise RuntimeError('Prepare only on the current Dev branch')
    bundle=dict(status='LOCAL_BUNDLE_ONLY_NOT_AUTHORIZED_FOR_EXECUTION',branch=branch,
        base_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),files=[])
    for relative,names in FUNCTIONS.items():
        before=subprocess.check_output(['git','show','HEAD:'+relative],cwd=ROOT)
        workspace=(ROOT/relative).read_bytes()
        after=workspace.replace(b'\r\n',b'\n')
        old=ast.parse(before.decode('utf-8-sig'));new=ast.parse(after.decode('utf-8-sig'))
        if outside_functions(old,names)!=outside_functions(new,names):
            raise RuntimeError('Unrelated source change found in '+relative)
        old_defs={n.name:ast.dump(n,include_attributes=False) for n in old.body if isinstance(n,ast.FunctionDef)}
        new_defs={n.name:ast.dump(n,include_attributes=False) for n in new.body if isinstance(n,ast.FunctionDef)}
        changed={name for name in old_defs.keys()|new_defs.keys() if old_defs.get(name)!=new_defs.get(name)}
        if changed!=names:raise RuntimeError('Approved function changes differ in '+relative)
        bundle['files'].append(dict(path=relative,before_sha256=release.digest(before),after_sha256=release.digest(after),
            workspace_sha256=release.digest(workspace),content_b64=base64.b64encode(after).decode(),changed_functions=sorted(changed)))
    with TemporaryDirectory() as folder:
        root=Path(folder)
        for item in bundle['files']:
            path=root/item['path'];path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(subprocess.check_output(['git','show','HEAD:'+item['path']],cwd=ROOT))
        state=root/'release-state.json'
        release.apply(root,bundle,state)
        assert all(release.digest((root/i['path']).read_bytes())==i['after_sha256'] for i in bundle['files'])
        release.rollback(root,state)
        assert all(release.digest((root/i['path']).read_bytes())==i['before_sha256'] for i in bundle['files'])
    bundle['actual_source_rollback']='PASS'
    (OUT/'dev-reader-bundle.private.json').write_text(json.dumps(bundle,indent=2))
    print(json.dumps(dict(status='LOCAL_BUNDLE_REHEARSED',files=len(FUNCTIONS),scope='approved functions only',rollback='exact bytes restored',deployment='NOT RUN')))

if __name__=='__main__':main()
