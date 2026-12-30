"""Shared FFmpeg tools and MP4 checks, independent of the private job store."""
import json
import os
import subprocess

from .core import ms, require


def run(tool,args,timeout=60):
    cmd = [os.getenv('QH_'+tool.upper(),tool),'-v','error',*map(str,args)]
    return subprocess.run(cmd,check=True,capture_output=True,stdin=subprocess.DEVNULL,timeout=timeout).stdout


def probe(path,output=False):
    data = json.loads(run('ffprobe',['-protocol_whitelist','file','-f','mov','-show_format','-show_streams','-of','json',path]))
    fmt = data['format']
    require('mp4' in fmt['format_name'] and path.stat().st_size==int(fmt['size'])>0,'invalid_media')
    streams = {s['codec_type']:s['codec_name'] for s in data['streams']}
    require('video' in streams and 'audio' in streams,'invalid_streams')
    if output:
        require(streams=={'video':'h264','audio':'aac'} and len(data['streams'])==2,'invalid_streams')
        with path.open('rb') as f:
            head = f.read(4194304)
        require(0<head.find(b'moov')<head.find(b'mdat'),'invalid_container')
    return ms(fmt['duration'])
