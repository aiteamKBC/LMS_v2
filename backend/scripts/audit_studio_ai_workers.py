"""Execute the unchanged limiter in two OS workers; no Django/DB/network."""
import ast
from pathlib import Path
import json
import subprocess
import sys

root = Path(__file__).resolve().parents[2]
source = (root/'backend/learner_api/studio_ai/views.py').read_text(encoding='utf-8')
tree = ast.parse(source)
function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'allowed')
body = 'import time, threading\nfrom collections import OrderedDict\n_lock=threading.Lock()\n_rates=OrderedDict()\n' + ast.get_source_segment(source,function)
body += '\nimport json\nprint(json.dumps([allowed(990071) for _ in range(9)]))\n'
workers = [subprocess.Popen([sys.executable,'-c',body],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(2)]
counts = []
for worker in workers:
    stdout, stderr = worker.communicate(timeout=15)
    assert worker.returncode == 0, 'Limiter worker failed'
    counts.append(sum(json.loads(stdout)))
result = dict(status='FAIL' if sum(counts)>8 else 'PASS',method='Exact source function, two independent OS processes',
    perWorkerAccepted=counts,sameAccountTotalAccepted=sum(counts),expectedAccountLimit=8,
    sharedEdgeEnforcement='NOT VERIFIED; deployment configuration not exercised')
out = root/'docs/frontend-features/studio-ai/final-acceptance/worker-audit.json'
out.write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
