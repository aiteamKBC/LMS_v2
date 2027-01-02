"""Read-only local suggestions in a separate CPU process."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

from django.core.management.base import BaseCommand, CommandError
from qms_api.quality_stream import local_feedback as ai
from qms_api.quality_stream.client import StreamError
from qms_api.quality_stream.studio_media import local_bytes


def local_process(home,data,learner,coach,threads):
    py=home/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    model=home/ai.NAME
    if not py.is_file() or not model.is_file():
        raise CommandError('Local AI runtime missing. Run the installer with --install.')
    text=data.decode('utf-8')
    body=json.dumps(dict(vtt=text,learner=learner,coach=coach,threads=threads),ensure_ascii=False)
    cleanenv={k:v for k,v in os.environ.items() if k.upper() in
              ('SYSTEMROOT','WINDIR','PATH','TEMP','TMP','TMPDIR','LANG','USERPROFILE','HOME','LOCALAPPDATA')}
    cleanenv['OPENBLAS_NUM_THREADS']='1'
    completed=subprocess.run([str(py),'-I','-B',str(Path(ai.__file__).resolve()),str(model)],
                  input=body.encode('utf-8'),capture_output=True,cwd=home,timeout=3600,env=cleanenv)
    if completed.returncode:
        code=json.loads(completed.stdout or b'{}').get('error','runtime_unavailable')
        if not isinstance(code,str) or not code.replace('_','').isalnum() or len(code)>80:
            code='runtime_unavailable'
        raise CommandError(code)
    report=json.loads(completed.stdout)
    if report.get('format')!='quality-local-suggestions-v1' or report.get('model_sha256')!=ai.SHA or \
            report.get('input_sha256')!=hashlib.sha256(data).hexdigest():
        raise CommandError('Local result version mismatch.')
    return report


class Command(BaseCommand):
    requires_system_checks=[]
    requires_migrations_checks=False
    help='Analyse a private English VTT file on this CPU. Suggestions only. No writes or uploads.'

    def add_arguments(self,parser):
        parser.add_argument('--vtt',help='WebVTT basename in QUALITY_HUB_BUNNY_MEDIA_ROOT')
        parser.add_argument('--learner',default='Learner',help='Exact speaker label in the VTT')
        parser.add_argument('--coach',default='Coach',help='Exact speaker label in the VTT')
        parser.add_argument('--threads',type=int,default=4,choices=range(1,13))
        parser.add_argument('--json',action='store_true',help='Print private JSON including generated reasons')
        parser.add_argument('--status',action='store_true')

    def handle(self,*args,**o):
        home=ai.model_home()
        try:
            if o['status']:
                ai.verify_model(home/ai.NAME)
                if not (home/('Scripts/python.exe' if os.name=='nt' else 'bin/python')).is_file():
                    raise CommandError('No local runtime')
                return 'Verified Qwen3-4B model file. CPU runtime present.'
            if not o['vtt']:
                raise CommandError('Pass --vtt <filename.vtt> or --status.')
            data=local_bytes(o['vtt'],'.vtt',8*1024*1024)
            report=local_process(home,data,o['learner'],o['coach'],o['threads'])
        except (OSError,ValueError,StreamError,subprocess.SubprocessError,TypeError,KeyError,AttributeError):
            raise CommandError('Check your private media folder, WebVTT format and local model installation.') from None
        if o['json']:
            return json.dumps(report,ensure_ascii=True,indent=2)
        self.stdout.write(f"{report['cue_count']} cues | {report['transcript_start']} - {report['transcript_end']}")
        for m in report['suggestions']:
            self.stdout.write(f"{m['polarity']} | {m['topic']} | {m['start']} - {m['end']} | "
                              f"cues {m['first']}-{m['last']} | learner evidence {m['evidence']} | "
                              f"review {','.join(m['flags']) or 'required'}")
        return (f"{len(report['suggestions'])} suggestions, {len(report['rejected'])} rejected. "
                "Check timing and attribution manually. Nothing staged or uploaded.")
