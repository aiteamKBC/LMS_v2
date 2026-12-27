"""Trusted patch/merge gates. Never execute a model's generated instructions."""
import ast
import io
import math
import re
import subprocess
import tokenize

AUTO_SOURCE='backend/curriculum_api/recording_backoff.py'
AUTO_TEST='backend/curriculum_api/test_recording_backoff.py'
SOURCES=frozenset('backend/curriculum_api/'+name+'.py' for name in (
    'bunny_stream','recording_backoff','recording_retry','video_imports','session_bunny','session_archive',
    'session_captions','recording_direct_fetch','recording_channel_source','recording_identities',
    'tutor_video_jobs','tutor_video_pipeline','tutor_video_vision','tutor_video_policy','tutor_video_evidence',
    'tutor_video_staff','tutor_video_speaker','tutor_video_names','tutor_video_gallery','tutor_video_encoding')) | frozenset({
        'backend/coach_api/recordings_bunny.py','backend/coach_api/recordings_jobs.py',
        'backend/coach_api/recordings_transcripts.py'})
MAX_PATCH_BYTES=65536


class RejectedPatch(ValueError):
    pass


def allowed_path(path):
    return path in SOURCES or bool(re.fullmatch(
        r'backend/(?:curriculum_api|coach_api)/test_(?:recording|recordings|tutor_video|session_bunny|bunny_stream)[a-z0-9_]*\.py',path))


def validate_result(value,base):
    if not isinstance(value,dict) or set(value)!={'outcome','summary','reason','base_commit','patch','checks'}:
        raise RejectedPatch('Unexpected model result schema.')
    if value['outcome'] not in ('patch','already_fixed','needs_human') or value['base_commit']!=base:
        raise RejectedPatch('The patch is not bound to the trusted checkout.')
    if any(not isinstance(value[key],str) or len(value[key])>4000 for key in ('summary','reason')):
        raise RejectedPatch('Invalid model explanation.')
    if not isinstance(value['patch'],str) or len(value['patch'].encode())>MAX_PATCH_BYTES:
        raise RejectedPatch('The patch exceeds its fixed size limit.')
    if value['outcome']=='patch' and not value['patch'].strip():raise RejectedPatch('Empty repair patch.')
    if value['outcome']!='patch' and value['patch'].strip():raise RejectedPatch('Unexpected patch for a non-repair outcome.')
    if not isinstance(value['checks'],list) or len(value['checks'])>20:raise RejectedPatch('Invalid model check report.')
    for check in value['checks']:
        if not isinstance(check,dict) or set(check)!={'command','result'} or not isinstance(check['command'],str) \
                or len(check['command'])>1000 or check['result'] not in ('passed','failed','blocked'):
            raise RejectedPatch('Invalid model check report.')
    return value


def patch_paths(patch,repository='.'):
    if not isinstance(patch,str) or len(patch.encode())>MAX_PATCH_BYTES:
        raise RejectedPatch('The patch exceeds its fixed size limit.')
    if '\x00' in patch or re.search(r'^(?:GIT binary patch|Binary files |(?:old|new|deleted file) mode |rename |copy )',patch,re.M):
        raise RejectedPatch('Binary, removal, rename, copy and mode changes are forbidden.')
    modes=re.findall(r'^new file mode (.+)$',patch,re.M)
    if any(mode!='100644' for mode in modes):raise RejectedPatch('Only ordinary source files are allowed.')
    if re.search(r'(?:sk-(?:proj-)?[A-Za-z0-9_-]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16})',patch):
        raise RejectedPatch('Possible credential material in patch.')
    result=subprocess.run(['git','apply','--numstat','-z'],input=patch.encode(),cwd=repository,capture_output=True)
    if result.returncode:raise RejectedPatch('Unparseable git patch.')
    paths=[]
    for entry in result.stdout.split(b'\x00'):
        if not entry:continue
        fields=entry.split(b'\t',2)
        if len(fields)!=3 or not fields[0].isdigit() or not fields[1].isdigit():
            raise RejectedPatch('Non-textual or renamed file in patch.')
        path=fields[2].decode('utf-8',errors='strict')
        if not allowed_path(path):raise RejectedPatch('Patch touches a protected or unrelated path.')
        paths.append(path)
    if not paths or len(paths)>6 or len(paths)!=len(set(paths)):
        raise RejectedPatch('Invalid patch file count.')
    return paths


def _tokens(source):
    return [(item.type,item.string) for item in tokenize.generate_tokens(io.StringIO(source).readline)
            if item.type not in (tokenize.ENCODING,tokenize.ENDMARKER)]


def numeric_retry_change_only(before,after):
    """Auto-merge only bounded numeric edits in the existing pure retry module.

    All imports, operators, calls, control flow, identifiers, strings and comments
    must be identical. Data/lease/publication/decoder/routing changes are manual.
    """
    old,new=_tokens(before),_tokens(after)
    if len(old)!=len(new):return False
    changed=0
    for left,right in zip(old,new):
        if left==right:continue
        if left[0]!=tokenize.NUMBER or right[0]!=tokenize.NUMBER:return False
        try:value=ast.literal_eval(right[1])
        except (ValueError,SyntaxError):return False
        if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=3600:return False
        changed+=1
    if not 1<=changed<=4:return False
    old_functions={node.name:node for node in ast.parse(before).body if isinstance(node,ast.FunctionDef)}
    new_functions={node.name:node for node in ast.parse(after).body if isinstance(node,ast.FunctionDef)}
    if old_functions.keys()!=new_functions.keys() or any(ast.dump(node)!=ast.dump(new_functions[name])
            for name,node in old_functions.items() if name!='retry_delay'):return False
    function=new_functions.get('retry_delay')
    if function is None:return False
    defaults={arg.arg:ast.literal_eval(value) for arg,value in zip(function.args.kwonlyargs,function.args.kw_defaults)
              if value is not None and isinstance(value,ast.Constant)}
    return defaults.get('minimum')==60 and defaults.get('maximum')==3600


def existing_tests_preserved(before,after):
    old,new=ast.parse(before),ast.parse(after)
    if len(old.body)!=len(new.body):return False
    for previous,current in zip(old.body,new.body):
        if not isinstance(previous,ast.ClassDef):
            if ast.dump(previous)!=ast.dump(current):return False
            continue
        if not isinstance(current,ast.ClassDef) or previous.name!=current.name:return False
        previous_shell=ast.ClassDef(name=previous.name,bases=previous.bases,keywords=previous.keywords,
            body=[],decorator_list=previous.decorator_list)
        current_shell=ast.ClassDef(name=current.name,bases=current.bases,keywords=current.keywords,
            body=[],decorator_list=current.decorator_list)
        if ast.dump(previous_shell)!=ast.dump(current_shell):return False
        old_methods={node.name:node for node in previous.body if isinstance(node,ast.FunctionDef)}
        new_methods=[node for node in current.body if isinstance(node,ast.FunctionDef)]
        if len({node.name for node in new_methods})!=len(new_methods):return False
        if [ast.dump(node) for node in previous.body if not isinstance(node,ast.FunctionDef)] != \
                [ast.dump(node) for node in current.body if not isinstance(node,ast.FunctionDef)]:return False
        by_name={node.name:node for node in new_methods}
        if any(name not in by_name or ast.dump(node)!=ast.dump(by_name[name]) for name,node in old_methods.items()):return False
        for node in new_methods:
            if node.name not in old_methods and (not node.name.startswith('test_') or node.decorator_list):return False
    return True
