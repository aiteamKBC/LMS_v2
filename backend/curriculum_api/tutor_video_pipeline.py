"""Private Microsoft bytes -> verified crop -> one Bunny video, never raw fallback."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from .bunny_stream import BunnyStream, VideoImportError, VideoUploadConflict
from .tutor_video_policy import VERSION, ELECTION_REVISION, binding, lecturer_plan
from .tutor_video_speaker import VISUAL_REVISION, prime_camera_reference, supports_visual_request
from .tutor_video_vision import (
    CameraTracker, PrivacyReview, shared_layout, shared_content_faces_allowed,
    validate_shared_content_receipt,
)

MAX_SOURCE_BYTES = 6 * 1024 ** 3
MAX_DURATION = 6 * 3600


def encoder_command(ffmpeg, source, output, width, height, fps, frames, *, offset=0):
    """Keep every rendered frame even when Teams audio ends before its video.

    The output duration bounds copied audio for smoke clips too. `-shortest`
    instead cuts valid video at the last audio packet, losing source frames.
    """
    return [ffmpeg, '-hide_banner', '-y', '-filter_threads', '2', '-f', 'rawvideo',
        '-pix_fmt', 'bgr24', '-s', f'{width}x{height}', '-r', str(fps), '-i', 'pipe:0',
        *(['-ss', str(offset)] if offset else []), '-i', str(source),
        '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'libx264',
        '-preset', 'veryfast', '-crf', '18', '-threads', '4', '-x264-params',
        'lookahead_threads=1', '-pix_fmt', 'yuv420p', '-c:a', 'copy',
        '-map_metadata', '-1', '-t', str(frames / fps), '-movflags', '+faststart', str(output)]


def sha256(path, heartbeat=lambda: None):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
            heartbeat()
    return digest.hexdigest()


def _verified_remote(asset, client, receipt, *, video_id=None):
    video_id = asset.video_id if video_id is None else video_id
    if (receipt.get('version') != VERSION or receipt.get('binding') != binding(asset)
            or not video_id or receipt.get('video_id') != video_id or not receipt.get('decode_verified')
            or receipt.get('library_id') != asset.library_id or receipt.get('collection_id') != asset.collection_id):
        return False
    video = client.video(video_id)
    tags = {row.get('property'): row.get('value') for row in video.get('metaTags') or []}
    if (video.get('guid') != video_id or video.get('collectionId') != asset.collection_id
            or tags.get('lms.tutor_video_version') != VERSION
            or tags.get('lms.tutor_video_output_sha256') != receipt.get('output_sha256')
            or tags.get('lms.tutor_video_binding') != receipt.get('binding')):
        raise PrivacyReview('prepared_video_receipt_mismatch')
    return video.get('status') in (1, 2, 3, 4)


def _upload(asset, client, output, receipt, remember, heartbeat=lambda: None):
    from .meetings.infrastructure.live_recording_transfer import create_video_once
    from .tutor_video_jobs import media_for
    media = media_for(asset)
    create_video_once(media, client)
    receipt = {**receipt, 'video_id': media.video_id}
    remember(receipt)
    scope = {} if asset.target_kind == 'tutor_smoke' else {
        key: value for key, value in asset.scope.items() if key != 'microsoft_captions_vtt'}
    scope.update(tutor_video_version=VERSION, tutor_video_binding=receipt['binding'],
                 tutor_video_output_sha256=receipt['output_sha256'])
    for attempt in range(3):
        video = client.video(media.video_id)
        if video.get('status') in (1, 2, 3, 4):
            if _verified_remote(asset, client, receipt, video_id=media.video_id):
                return receipt
        if video.get('status') not in (0,):
            raise PrivacyReview('prepared_video_upload_needs_review')
        client.metadata(media.video_id, scope, asset.title, existing_tags=video.get('metaTags') or [])
        try:
            with output.open('rb') as stream:
                class UploadProgress:
                    def __getattr__(self, name):
                        return getattr(stream, name)

                    def read(self, size=-1):
                        block = stream.read(size)
                        heartbeat()
                        return block

                client.upload(media.video_id, UploadProgress())
            return receipt
        except VideoUploadConflict:
            if _verified_remote(asset, client, receipt, video_id=media.video_id):
                return receipt
            raise
        except VideoImportError as failure:
            from .session_bunny import _transient_bunny_error
            if not _transient_bunny_error(failure) or attempt == 2:
                raise
            time.sleep(2 ** attempt)
    raise VideoImportError('The prepared video upload could not be confirmed.')


def recoverable_upload(asset, client, output, receipt, remember, heartbeat):
    from . import tutor_video_cache as cache
    prepared = receipt

    def journal(value):
        nonlocal prepared
        prepared = value
        remember(value)

    began = time.monotonic()
    try:
        result = _upload(asset, client, output, receipt, journal, heartbeat)
    except VideoImportError:
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            prepared = cache.save(asset, output, prepared, heartbeat)
        except (BotoCoreError, ClientError):
            prepared = {**prepared, 'cache_save': 'unavailable'}
        journal(prepared)
        raise
    result = cache.discard(asset, result)
    return {**result, 'upload_wall_seconds': time.monotonic() - began}


def prepare_and_upload(asset, *, heartbeat, previous=None, remember=lambda receipt: None):
    from .tutor_video_evidence import current_recording, evidence
    from .meetings.infrastructure.tutor_video_rebuild import verify_visual_source
    from .meetings.infrastructure.live_recording_transfer import original_stream
    from coach_api.shared.infrastructure.graph_client import microsoft_graph_token
    import cv2
    import imageio_ffmpeg

    started = time.monotonic()
    requested_visual = asset.scope.get('tutor_render_revision') or VISUAL_REVISION
    if not supports_visual_request(requested_visual, VISUAL_REVISION):
        raise PrivacyReview('unsupported_requested_visual_revision')
    allow_content_faces = shared_content_faces_allowed()
    from .tutor_video_layouts import DARK_SLIDES, WIDE_SHARE, approved_profile
    if previous:
        validate_shared_content_receipt(previous, allow_faces=allow_content_faces)
        if previous.get('layout_profile') and previous['layout_profile'] != approved_profile(asset, previous.get('source_sha256')):
            raise PrivacyReview('prepared_layout_approval_changed')
        verify_visual_source(asset, previous.get('source_sha256'))
    cv2.setNumThreads(2)
    recording = current_recording(asset)
    client = BunnyStream(asset.library_id)
    from .tutor_video_jobs import media_for
    media = media_for(asset)
    if previous and media.video_id and _verified_remote(asset, client, previous, video_id=media.video_id):
        from .tutor_video_cache import discard
        return {**discard(asset, previous), 'recovery': 'bunny_already_accepted'}
    if previous and previous.get('cache_until'):
        from .tutor_video_cache import restore
        with tempfile.TemporaryDirectory(prefix='tutor-video-retry-') as folder:
            output = Path(folder) / 'prepared.mp4'
            if restore(asset, previous, output, heartbeat):
                current_recording(asset)
                return recoverable_upload(asset, client, output,
                    {**previous, 'recovery': 'prepared_cache'}, remember, heartbeat)
    data = evidence(asset, recording)
    evidence_seconds = time.monotonic() - started
    downloaded_at = time.monotonic()
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    class Progress:
        def update(self, phase, transferred=0, total=None, **kwargs):
            if transferred > MAX_SOURCE_BYTES or (total and total > MAX_SOURCE_BYTES):
                raise PrivacyReview('recording_exceeds_processing_size_limit')
            heartbeat()

    with tempfile.TemporaryDirectory(prefix='tutor-video-') as folder:
        root = Path(folder)
        source = root / 'source.mp4'
        with original_stream(asset.source_at_start, microsoft_graph_token(), recording, Progress()) as stream:
            with source.open('wb') as target:
                while block := stream.read(1024 * 1024):
                    target.write(block)
                    if target.tell() > MAX_SOURCE_BYTES:
                        raise PrivacyReview('recording_exceeds_processing_size_limit')
                    heartbeat()
        source_bytes = source.stat().st_size
        source_hash = sha256(source, heartbeat)
        verify_visual_source(asset, source_hash)
        download_seconds = time.monotonic() - downloaded_at
        crop_started = time.monotonic()
        offset = 0
        sample_duration = None
        if asset.target_kind == 'tutor_smoke':
            offset = float(asset.scope.get('smoke_start_seconds', 0))
            sample_duration = float(asset.scope.get('smoke_duration_seconds', 600))
            if not (0 <= offset <= MAX_DURATION and 1 <= sample_duration <= 600):
                raise PrivacyReview('invalid_smoke_sample_bounds')
        # Decoder defaults follow the host core count, which can exceed a task's
        # CPU quota. Bound decoding independently from OpenCV's image threads.
        cap = cv2.VideoCapture(str(source), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 2])
        fps = cap.get(cv2.CAP_PROP_FPS)
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if (not cap.isOpened() or not 1 <= fps <= 60 or frames <= 0 or frames / fps > MAX_DURATION):
            cap.release()
            raise PrivacyReview('unsupported_recording_stream')
        full_plan = None
        if sample_duration is not None:
            full_plan = lecturer_plan(data['people'], data['cues'], frames/fps)
            start_frame = round(offset*fps)
            if start_frame >= frames or not cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame):
                cap.release()
                raise PrivacyReview('invalid_smoke_sample_bounds')
            offset = start_frame/fps
            frames = min(frames-start_frame, round(sample_duration*fps))
        duration = frames / fps
        people = [{**person, 'intervals': [(a-offset, b-offset) for a, b in person['intervals']]}
                  for person in data['people']]
        cues = [{**cue, 'start': cue['start']-offset, 'end': cue['end']-offset} for cue in data['cues']]
        if full_plan is None:
            plan = lecturer_plan(people, cues, duration)
        else:
            from .tutor_video_policy import sample_lecturer_plan
            plan = sample_lecturer_plan(full_plan, offset, duration)
        names = {row['id']: row['name'] for row in people}
        camera_enabled = any(row['speaker_id'] is not None for row in plan['segments'])
        tracker = CameraTracker(width, height)
        profile = approved_profile(asset, source_hash)
        if profile == WIDE_SHARE:
            tracker.layout = {**tracker.layout, 'approved_wide_share': True}
        elif profile == DARK_SLIDES:
            tracker.layout = {**tracker.layout, 'approved_dark_slides': True}
        if camera_enabled and sample_duration is None:
            try:
                prime_camera_reference(tracker, source, fps, plan['segments'], names, heartbeat)
            except Exception:
                cap.release()
                raise
        output = root / 'prepared.mp4'
        log = (root / 'encode.log').open('wb')
        command = encoder_command(ffmpeg, source, output, width, height, fps, frames, offset=offset)
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
        segment = 0
        processed = 0
        next_face_check = 0
        shared_face_samples = 0
        try:
            for index in range(frames):
                ok, frame = cap.read()
                if not ok:
                    raise PrivacyReview('recording_decode_incomplete')
                second = index / fps
                timestamp = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000 - offset
                if abs(timestamp - second) > 0.25:
                    raise PrivacyReview('variable_frame_timing_needs_review')
                heartbeat()
                if not allow_content_faces and second >= next_face_check and shared_layout(frame, tracker.layout):
                    if tracker.review_shared_content(frame, allow_faces=allow_content_faces):
                        shared_face_samples += 1
                    next_face_check = second + 1
                while segment + 1 < len(plan['segments']) and second >= plan['segments'][segment]['end']:
                    segment += 1
                speaker = plan['segments'][segment]['speaker_id']
                canvas = tracker.compose(frame, speaker, names.get(speaker, ''), second,
                                         camera_enabled=camera_enabled)
                process.stdin.write(memoryview(canvas).cast('B'))
                processed += 1
                if index % 100 == 0 and (shutil.disk_usage(root).free < 1024 ** 3
                        or (output.exists() and output.stat().st_size > MAX_SOURCE_BYTES)):
                    raise PrivacyReview('prepared_video_disk_budget_exceeded')
        finally:
            cap.release()
            try:
                process.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            try:
                code = process.wait(timeout=120)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                code = -1
            log.close()
        if code or processed != frames:
            raise PrivacyReview('prepared_video_encode_incomplete')
        verified_frames = sum(tracker.stats.get(key, 0) for key in ('screen_frames', 'speaker_frames', 'gallery_frames'))
        if verified_frames < max(fps * 30, frames * 0.5):
            raise PrivacyReview('shared_content_not_confirmed', encoder_completed=True, diagnostics={
                'expected_frames': frames, 'verified_frames': verified_frames,
                'screen_frames': tracker.stats.get('screen_frames', 0),
                'speaker_frames': tracker.stats.get('speaker_frames', 0),
                'gallery_frames': tracker.stats.get('gallery_frames', 0), 'source_fps': fps})
        crop_seconds = time.monotonic() - crop_started
        verify_started = time.monotonic()
        metadata = cv2.VideoCapture(str(output), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 2])
        measured = (int(metadata.get(cv2.CAP_PROP_FRAME_WIDTH)), int(metadata.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                    int(metadata.get(cv2.CAP_PROP_FRAME_COUNT)), metadata.get(cv2.CAP_PROP_FPS))
        metadata.release()
        if measured[:3] != (width, height, processed) or abs(measured[3]-fps) > .001:
            raise PrivacyReview('prepared_video_frame_metadata_changed', encoder_completed=True, diagnostics={
                'expected_width': width, 'expected_height': height, 'expected_frames': processed,
                'source_fps': fps, 'measured_width': measured[0], 'measured_height': measured[1],
                'measured_frames': measured[2], 'measured_fps': measured[3]})
        # Verify the full finished file, including its copied original audio.
        check = subprocess.Popen([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-threads', '2',
            '-i', str(output), '-progress', 'pipe:1', '-f', 'null', '-'], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True)
        decoded_frames = None
        try:
            for line in check.stdout:
                if line.startswith('out_time_us='):
                    heartbeat()
                elif line.startswith('frame='):
                    decoded_frames = int(line.partition('=')[2])
                if time.monotonic() - verify_started > max(300, duration / 4):
                    raise PrivacyReview('prepared_video_verification_timeout')
            code = check.wait(timeout=30)
        finally:
            if check.poll() is None:
                check.kill()
                check.wait()
            check.stdout.close()
        if code or decoded_frames != processed:
            raise PrivacyReview('prepared_video_decode_failed')
        heartbeat()
        current_recording(asset)  # Recheck authorization and placement after the long CPU work.
        if profile and approved_profile(asset, source_hash) != profile:
            raise PrivacyReview('prepared_layout_approval_changed')
        receipt = {'version': VERSION, 'binding': binding(asset), 'output_sha256': sha256(output, heartbeat),
            'source_sha256': source_hash, 'decode_verified': True, 'duration_seconds': processed/fps,
            'source_width': width, 'source_height': height, 'source_fps': fps,
            'processed_frames': processed, 'decoded_frames': decoded_frames,
            'encoder_crf': 18, 'encoder_preset': 'veryfast',
            'output_bytes': output.stat().st_size, 'library_id': asset.library_id,
            'collection_id': asset.collection_id,
            'mode': ('screen_and_tutor' if tracker.stats['screen_frames'] else 'tutor_only') if tracker.stats['camera_frames'] else 'screen_only',
            'visual_revision': VISUAL_REVISION,
            **({'layout_profile': profile} if profile else {}),
            **({'reviewed_slide_frames': tracker.stats.get('dark_slide_frames', 0)} if profile == DARK_SLIDES else {}),
            'requested_visual_revision': requested_visual,
            'camera_visible_seconds': tracker.stats['camera_frames']/fps,
            'speaker_only_seconds': tracker.stats.get('speaker_frames', 0)/fps,
            'gallery_only_seconds': tracker.stats.get('gallery_frames', 0)/fps,
            'camera_hidden_seconds': tracker.stats['camera_hidden_frames']/fps,
            'unshared_seconds': tracker.stats['unshared_frames']/fps,
            'ocr_passes': tracker.stats['ocr_passes'],
            'shared_content_face_policy': 'allow' if allow_content_faces else 'review',
            'shared_content_face_scan': 'skipped_by_policy' if allow_content_faces else 'sampled',
            'shared_content_face_samples': None if allow_content_faces else shared_face_samples,
            'election_revision': ELECTION_REVISION,
            'trusted_staff_count': sum(person.get('trusted_staff') is True for person in people),
            'lecturer_changes': max(0, len(plan['segments']) - 1),
            'source_bytes': source_bytes, 'evidence_wall_seconds': evidence_seconds,
            'download_wall_seconds': download_seconds, 'crop_wall_seconds': crop_seconds,
            'verify_wall_seconds': time.monotonic() - verify_started,
            'evidence_reason': data['reason'] or plan['reason'],
            'encoding_wall_seconds': time.monotonic()-started}
        receipt = recoverable_upload(asset, client, output, receipt, remember, heartbeat)
        return receipt
