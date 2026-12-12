"""Record immutable PCB snapshots and render fixed-view timelapses without CAD writes."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone

from pcb_capture import exclusive

VERSION = '1.2.0'
HERE = Path(__file__).resolve().parent
FIELDS = ['frame', 'recorded_at', 'source_time', 'target_pcb', 'pcb_sha256',
          'git_commit', 'mode', 'branch', 'reason', 'image', 'snapshot', 'published_at']
COLORS = {'background': [20, 25, 31], 'B.Cu.zone': [76, 132, 240, 65],
          'F.Cu.zone': [239, 100, 87, 65], 'B.Cu': [76, 132, 240, 210],
          'F.Cu': [239, 100, 87, 220], 'B.Fab': [137, 174, 199, 170],
          'F.Fab': [198, 206, 215, 190], 'B.SilkS': [142, 187, 204, 180],
          'F.SilkS': [225, 231, 226, 220], 'Edge.Cuts': [240, 206, 85, 255],
          'references': [255, 255, 255, 255]}
LAYERS = ['B.Cu', 'F.Cu', 'B.Fab', 'F.Fab', 'B.SilkS', 'F.SilkS', 'Edge.Cuts']


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def stamp():
    return datetime.now().strftime('%Y%m%dT%H%M%S_%f')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def atomic_bytes(path, data):
    path = Path(path)
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # Antivirus and a concurrent Windows reader can briefly hold a handle.
        for attempt in range(20):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(.05)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path, value):
    atomic_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2,
                                 allow_nan=False) + '\n').encode('utf-8'))


def git(repo, *args, check=True):
    result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, timeout=60)
    if check and result.returncode:
        raise ValueError(result.stderr.decode('utf-8', errors='replace').strip())
    return result.stdout


def resolve(repo, ref):
    return git(repo, 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}').decode().strip()


def source_context(path):
    try:
        repo = Path(git(path.parent, 'rev-parse', '--show-toplevel').decode().strip())
        commit = resolve(repo, 'HEAD')
        branch = git(repo, 'symbolic-ref', '--short', '-q', 'HEAD', check=False).decode().strip()
        head = git(repo, 'rev-parse', '--path-format=absolute', '--git-path', 'HEAD').decode().strip()
        return {'git_commit': commit, 'branch': branch or '(detached)', 'repo': str(repo), 'head_path': head}
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        return {'git_commit': '', 'branch': '', 'repo': '', 'context_error': str(error)}


def check_branch(source):
    """A read of HEAD avoids launching Git on every unchanged polling cycle.

    Git failures are unavailable metadata, never evidence of a branch change.
    OSError here is handled as a transient read error by the watcher.
    """
    if source.get('head_path'):
        head = Path(source['head_path']).read_text(encoding='utf-8').strip()
        if not head:
            raise OSError('Git HEAD is temporarily empty')
        branch = head.removeprefix('ref: refs/heads/') if head.startswith('ref: refs/heads/') else '(detached)'
        if branch != source['branch']:
            raise RuntimeError('Design branch changed; start a separate recording session')


def complete_pcb(data):
    """Reject truncated S-expressions before asking the native loader to parse."""
    text = data.decode('utf-8-sig')
    if not text.lstrip().startswith('(kicad_pcb'):
        raise ValueError('Not a KiCad PCB S-expression')
    depth = 0
    quoted = escaped = finished = False
    for char in text:
        if finished and not char.isspace():
            raise ValueError('Trailing data after PCB expression')
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if depth < 0:
                raise ValueError('Unbalanced PCB expression')
            finished = depth == 0
    if quoted or depth != 0 or not finished:
        raise ValueError('Incomplete PCB save')


def read_stable(path):
    before = path.stat()
    data = path.read_bytes()
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('PCB changed while reading')
    complete_pcb(data)
    return data


def low_priority():
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
    else:
        try:
            os.nice(10)
        except OSError:
            pass


def alive(pid):
    if not pid:
        return False
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return bool(ok and code.value == 259)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def profile_for(args):
    if args.profile:
        profile = read_json(args.profile)
    else:
        if args.bounds is None:
            raise ValueError('--bounds XMIN YMIN XMAX YMAX is required for a fixed design area')
        profile = {'schema': 1, 'backend': 'kicad-polygons-2d-v1', 'size': args.size,
                   'bounds_mm': args.bounds, 'normalization': args.normalize,
                   'orientation': 'front-top-y-down-0deg', 'antialias': 2,
                   'layers': LAYERS, 'colors': COLORS}
    bounds, size = profile['bounds_mm'], profile['size']
    if len(bounds) != 4 or not all(math.isfinite(v) for v in bounds) or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
        raise ValueError('Invalid bounds')
    if len(size) != 2 or any(not isinstance(v, int) or v <= 0 or v % 2 for v in size):
        raise ValueError('Image dimensions must be positive even integers (MP4 yuv420p)')
    if profile.get('backend') != 'kicad-polygons-2d-v1' or profile.get('orientation') != 'front-top-y-down-0deg':
        raise ValueError('Unsupported rendering profile')
    if profile.get('normalization') not in ('outline', 'none') or profile.get('antialias') not in (1, 2, 3):
        raise ValueError('Unsupported normalization/antialias')
    if profile.get('layers') != LAYERS or set(profile.get('colors', {})) != set(COLORS):
        raise ValueError('Profile must contain the supported fixed layer/color set')
    for color in profile['colors'].values():
        if len(color) not in (3, 4) or any(not isinstance(v, int) or not 0 <= v <= 255 for v in color):
            raise ValueError('Colors must be RGB/RGBA bytes')
    return profile


def runtime(args):
    python = args.kicad_python or os.environ.get('KICAD_PYTHON')
    if not python:
        try:
            import pcbnew  # noqa: F401
            python = sys.executable
        except ImportError:
            raise ValueError('Supply --kicad-python or KICAD_PYTHON')
    packages = [str(Path(p).resolve()) for p in args.packages]
    pillow = None
    if not packages:
        try:
            import PIL
            packages = [str(Path(PIL.__file__).resolve().parent.parent)]
            pillow = {'version': PIL.__version__, 'module': str(Path(PIL.__file__).resolve())}
        except ImportError as error:
            raise ValueError('Pillow is missing from the CLI environment. Install '
                             'tools/pcb_timelapse/requirements.txt with this Python, '
                             'or supply --packages explicitly; no implicit KiCad Pillow fallback.') from error
    return {'python': str(Path(python).resolve()), 'packages': packages,
            'timeout': args.render_timeout, 'controller': {
                'python': sys.executable, 'version': sys.version,
                'prefix': sys.prefix, 'base_prefix': sys.base_prefix,
                'venv': sys.prefix != sys.base_prefix}, 'auto_selected_pillow': pillow}


def make_session(args, mode, source):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', args.case):
        raise ValueError('--case must be a safe directory name')
    profile = profile_for(args)
    selected_runtime = runtime(args)
    root = args.root.resolve()
    session = root / args.case / (stamp() + '_' + mode + '_' + uuid.uuid4().hex[:8])
    session.mkdir(parents=True, exist_ok=False)
    for name in ('frames', 'snapshots', 'records', 'videos'):
        (session / name).mkdir()
    write_json(session / 'profile.json', profile)
    config = {'schema': 1, 'tool_version': VERSION, 'created_at': now(), 'case': args.case,
              'mode': mode, 'source': source, 'origin_mm': args.origin,
              'profile_sha256': digest((session / 'profile.json').read_bytes()),
              'renderer_sha256': digest((HERE / 'render_2d.py').read_bytes()),
              'runtime': selected_runtime, 'interval': getattr(args, 'interval', 1),
              'settle': getattr(args, 'settle', .5), 'final_timeout': getattr(args, 'final_timeout', 15),
              'queue_size': getattr(args, 'queue_size', 16)}
    write_json(session / 'session.json', config)
    write_json(session / 'status.json', {'state': 'created', 'pid': None, 'updated_at': now()})
    return session


def completed(session, cutoff=None):
    # Per-frame JSON is the commit marker; PNG alone never denotes completion.
    files = sorted((session / 'records').glob('*.json'))
    rows = [read_json(path) for path in files]
    return [r for r in rows if cutoff is None or r['published_at'] <= cutoff]


class Recorder:
    def __init__(self, session, *, resume=False):
        # Session files are immutable after completion. Even an accidental second
        # internal _watch invocation must never reuse its numbering or overwrite.
        if not resume:
            with (session / 'RECORDER.lock').open('x', encoding='utf-8') as stream:
                stream.write(json.dumps({'pid': os.getpid(), 'started_at': now()}))
        self.session = session
        self.config = read_json(session / 'session.json')
        self.rows = []
        self.last_hash = None
        self.last_image_hash = None
        self.lock = threading.Lock()
        self.failures = 0

    def event(self, kind, **values):
        with self.lock:
            with (self.session / 'events.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'at': now(), 'event': kind, **values}, ensure_ascii=False) + '\n')

    def status(self, state, **values):
        with self.lock:
            write_json(self.session / 'status.json', {'state': state, 'pid': os.getpid(),
                       'updated_at': now(), 'frames': len(self.rows), 'render_failures': self.failures, **values})

    def capture(self, data, meta):
        sha = digest(data)
        if sha == self.last_hash:
            self.event('unchanged', reason=meta['reason'], pcb_sha256=sha, frame=len(self.rows))
            return len(self.rows)
        complete_pcb(data)
        frame = len(self.rows) + 1
        snapshot = self.session / 'snapshots' / f'{sha}.kicad_pcb'
        if not snapshot.exists():
            atomic_bytes(snapshot, data)
        output = self.session / 'frames' / f'{frame:08d}.png'
        temporary = output.with_suffix('.' + uuid.uuid4().hex + '.partial.png')
        config = self.config
        if digest((self.session / 'profile.json').read_bytes()) != config['profile_sha256']:
            raise ValueError('Session profile was modified; create a new session')
        if digest((HERE / 'render_2d.py').read_bytes()) != config['renderer_sha256']:
            raise ValueError('Renderer changed; start a new session')
        command = [config['runtime']['python'], '-X', 'utf8', str(HERE / 'render_2d.py'),
                   '--snapshot', str(snapshot), '--output', str(temporary),
                   '--profile', str(self.session / 'profile.json'), '--origin',
                   *map(str, config['origin_mm'])]
        for path in config['runtime']['packages']:
            command += ['--packages', path]
        try:
            result = subprocess.run(command, capture_output=True, encoding='utf-8', errors='replace',
                                    timeout=config['runtime']['timeout'])
            if result.returncode:
                raise ValueError(result.stderr[-3000:] or result.stdout[-3000:])
            info = json.loads(result.stdout.strip().splitlines()[-1])
            image_hash = digest(temporary.read_bytes())
            if image_hash == self.last_image_hash:
                self.last_hash = sha
                self.event('visually_unchanged', frame=len(self.rows), pcb_sha256=sha,
                           snapshot=snapshot.relative_to(self.session).as_posix(), **meta)
                return len(self.rows)
            os.replace(temporary, output)
            record = {**meta, 'frame': frame, 'pcb_sha256': sha,
                      'mode': config['mode'], 'image': output.relative_to(self.session).as_posix(),
                      'snapshot': snapshot.relative_to(self.session).as_posix(),
                      'render': info, 'png_sha256': image_hash, 'published_at': now()}
            write_json(self.session / 'records' / f'{frame:08d}.json', record)
            self.rows.append(record)
            self.last_hash = sha
            self.last_image_hash = image_hash
            if info.get('content_outside_frame'):
                self.event('clipping_warning', frame=frame,
                           message='Geometry exceeds fixed frame; use a larger profile in a new session')
            self.write_csv()
            self.status('recording')
            return frame
        finally:
            temporary.unlink(missing_ok=True)


    def write_csv(self):
        fields = FIELDS + (['sequence', 'decision', 'save_ms'] if self.config['mode']=='dense' else [])
        stream = io.StringIO(newline='')
        writer = csv.DictWriter(stream, fields, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        writer.writerows(self.rows)
        atomic_bytes(self.session / 'frames.csv', stream.getvalue().encode('utf-8'))

def dense(args):
    source = source_context(args.target.resolve()) if args.target else {}
    session = make_session(args, 'dense', source)
    (session / 'queue').mkdir()
    (session / 'done').mkdir()
    print(session)


def counts(session, cutoff=None):
    def visible(folder, field):
        return sum(1 for path in (session / folder).glob('*.json')
                   if not cutoff or read_json(path)[field] <= cutoff)
    done = visible('done', 'finished_at')
    total = visible('queue', 'recorded_at')
    return {'captured': total, 'processed': done, 'pending': total-done}


def render_queue(args):
    session = args.session.resolve()
    if read_json(session / 'session.json')['mode'] != 'dense':
        raise ValueError('Expected a dense session')
    with exclusive(session / 'consumer.lock'):
        rec = Recorder(session, resume=True)
        rec.rows = completed(session)
        if rec.rows:
            rec.last_image_hash = rec.rows[-1]['png_sha256']
            rec.write_csv()
        seq = len(list((session / 'done').glob('*.json'))) + 1
        if seq > 1:
            rec.last_hash = read_json(session / 'queue' / f'{seq-1:08d}.json')['pcb_sha256']
        rec.status('rendering')
        try:
            while True:
                item = session / 'queue' / f'{seq:08d}.json'
                sealed = (session / 'STOP').exists()
                if not item.exists():
                    if sealed or not args.follow:
                        rec.status('stopped' if sealed else 'idle')
                        return
                    time.sleep(.2)
                    continue
                meta = {**rec.config['source'], **read_json(item)}
                sha = meta.pop('pcb_sha256')
                data = (session / 'snapshots' / (sha + '.kicad_pcb')).read_bytes()
                if meta['sequence'] != seq or digest(data) != sha:
                    raise ValueError('Snapshot integrity check failed')
                start = time.monotonic()
                # A crash can leave a committed PNG record without its acknowledgement.
                if rec.rows and rec.rows[-1]['sequence'] == seq:
                    frame = len(rec.rows)
                    rec.last_hash = sha
                else:
                    frame = rec.capture(data, meta)
                write_json(session / 'done' / item.name, {
                    'frame': frame, 'finished_at': now(), 'seconds': time.monotonic()-start,
                    'duplicate': rec.rows[-1]['sequence'] != seq})
                seq += 1
        except BaseException as error:
            rec.failures += 1
            rec.status('interrupted', sequence=seq, error=str(error))
            raise


def seal(args):
    session = args.session.resolve()
    if read_json(session / 'session.json')['mode'] != 'dense':
        raise ValueError('Expected a dense session')
    with exclusive(session / 'queue' / 'producer.lock'):
        atomic_bytes(session / 'STOP', b'sealed')
    print(json.dumps(counts(session)))


def history(args):
    repo = args.repo.resolve()
    tip = resolve(repo, args.branch)
    chain = git(repo, 'rev-list', '--first-parent', '--reverse', tip).decode().splitlines()
    if args.start:
        start = resolve(repo, args.start)
        if start not in chain:
            raise ValueError('--start must be on the selected branch first-parent chain')
        chain = chain[chain.index(start):]
    if args.end:
        end = resolve(repo, args.end)
        if end not in chain:
            raise ValueError('--end must follow --start on the selected branch first-parent chain')
        chain = chain[:chain.index(end) + 1]
    # Resolve each path against each commit instead of checkout/log simplification.
    versions = []
    previous_blob = None
    for commit in chain:
        blob = git(repo, 'rev-parse', '--verify', f'{commit}:{args.pcb}', check=False).decode().strip()
        if not re.fullmatch(r'[0-9a-f]{40,64}', blob):
            previous_blob = None
            continue
        if blob == previous_blob:
            continue
        previous_blob = blob
        versions.append((commit, blob))
    if not versions:
        raise ValueError('No PCB versions found in the selected range')
    source = {'repo': str(repo), 'branch': args.branch, 'resolved_tip': tip,
              'pcb': args.pcb, 'start': args.start, 'end': args.end, 'traversal': 'first-parent'}
    session = make_session(args, 'git', source)
    print(str(session), flush=True)
    recorder = Recorder(session)
    recorder.event('start', source=source)
    try:
        for index, (commit, blob) in enumerate(versions):
            write_json(session / 'pending.json', {'pending': len(versions)-index})
            data = git(repo, 'cat-file', 'blob', blob)
            source_time = git(repo, 'show', '-s', '--format=%cI', commit).decode().strip()
            recorder.capture(data, {'recorded_at': now(), 'source_time': source_time,
                             'target_pcb': args.pcb, 'git_commit': commit,
                             'branch': args.branch, 'reason': 'history'})
        write_json(session / 'pending.json', {'pending': 0})
        recorder.event('end', frame=len(recorder.rows))
        recorder.status('completed')
    except Exception as error:
        recorder.event('error', message=str(error))
        recorder.status('failed', error=str(error))
        raise


def choose_pcb(path):
    path = path.resolve()
    if path.is_dir():
        candidates = sorted(path.glob('*.kicad_pcb'))
        if len(candidates) != 1:
            raise ValueError('Folder must contain exactly one direct *.kicad_pcb; specify the file explicitly: '
                             + ', '.join(p.name for p in candidates))
        return candidates[0]
    if path.suffix != '.kicad_pcb':
        raise ValueError('Target must be a .kicad_pcb file')
    return path


def watch(args):
    path = choose_pcb(args.target)
    context = source_context(path)
    source = {'pcb': str(path), **context}
    session = make_session(args, 'live', source)
    print(str(session), flush=True)
    if args.background:
        command = [sys.executable, '-X', 'utf8', str(HERE / 'cli.py'), '_watch', str(session)]
        kwargs = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                  | subprocess.DETACHED_PROCESS} if os.name == 'nt' else {'start_new_session': True}
        with (session / 'watch.log').open('ab', buffering=0) as log:
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **kwargs)
        print(json.dumps({'pid': child.pid, 'session': str(session)}), flush=True)
        return
    return run_watch(session)


def run_watch(session):
    low_priority()
    recorder = Recorder(session)
    config = recorder.config
    path = Path(config['source']['pcb'])
    stop = threading.Event()
    jobs = queue.Queue(maxsize=config['queue_size'])
    progress_lock = threading.Lock()

    def report_pending():
        # Keep progress I/O outside the queue mutex. A failed status write must
        # never strand the worker and block normal shutdown at jobs.join().
        with progress_lock:
            with jobs.all_tasks_done:
                pending = jobs.unfinished_tasks
            try:
                write_json(session / 'pending.json', {'pending': pending})
            except OSError as error:
                print(f'Cannot publish pending count: {error}', file=sys.stderr)
    last_error = None
    sentinel = object()
    recorder.event('start', source=config['source'])
    recorder.status('recording')

    def worker():
        while True:
            job = jobs.get()
            try:
                if job is sentinel:
                    return
                data, meta = job
                try:
                    recorder.capture(data, meta)
                except Exception as error:
                    recorder.failures += 1
                    recorder.event('render_error', message=str(error), pcb_sha256=digest(data))
            finally:
                jobs.task_done()
                report_pending()

    thread = threading.Thread(target=worker, name='pcb-render', daemon=True)
    thread.start()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    candidate = None
    candidate_since = 0
    submitted = False
    last_submitted_hash = None
    failure = None
    try:
        while not stop.is_set() and not (session / 'STOP').exists():
            try:
                check_branch(config['source'])
                data = read_stable(path)
                sha = digest(data)
                current = time.monotonic()
                if sha != candidate:
                    candidate, candidate_since = sha, current
                elif current - candidate_since >= config['settle']:
                    with jobs.all_tasks_done:
                        idle = jobs.unfinished_tasks == 0
                    # Deduplicate only consecutive observed states. A -> B -> A
                    # must remain three states even while the first A is rendering.
                    if sha != last_submitted_hash or (idle and sha != recorder.last_hash):
                        context = source_context(path)
                        check_branch(config['source'])
                        meta = {'recorded_at': now(), 'source_time': now(), 'target_pcb': str(path),
                                **context, 'reason': 'change' if submitted else 'start'}
                        try:
                            jobs.put_nowait((data, meta))
                        except queue.Full:
                            recorder.event('backpressure', message='Queue full; latest stable state will be retried')
                        else:
                            report_pending()
                            last_submitted_hash = sha
                            submitted = True
                if last_error:
                    recorder.event('read_recovered')
                last_error = None
            except (OSError, ValueError, UnicodeError) as error:
                candidate = None
                message = str(error)
                if message != last_error:
                    recorder.event('read_error', message=message)
                last_error = message
            stop.wait(config['interval'])
    except Exception as error:
        failure = str(error)
        recorder.event('fatal', message=failure)
    finally:
        recorder.status('stopping')
        jobs.join()
        jobs.put(sentinel)
        thread.join()
        # Normal exit samples the final state again after the render queue drains.
        # If unchanged, an end event links the existing frame; no duplicate PNG.
        final_frame = None
        if failure is None:
            deadline = time.monotonic() + config['final_timeout']
            last = None
            since = 0
            while time.monotonic() < deadline:
                try:
                    check_branch(config['source'])
                    data = read_stable(path)
                    sha = digest(data)
                    if sha != last:
                        last, since = sha, time.monotonic()
                    elif time.monotonic() - since >= config['settle']:
                        context = source_context(path)
                        check_branch(config['source'])
                        final_frame = recorder.capture(data, {'recorded_at': now(), 'source_time': now(),
                                     'target_pcb': str(path), **context, 'reason': 'end'})
                        break
                except Exception as error:
                    recorder.event('final_retry', message=str(error))
                    last = None
                time.sleep(min(config['interval'], .5))
            if final_frame is None and failure is None:
                failure = 'Final state could not be recorded before timeout'
        recorder.event('end', frame=final_frame, error=failure)
        recorder.status('failed' if failure else 'stopped', error=failure)
    return 2 if failure else 0


def stop_watch(args):
    session = args.session.resolve()
    config = read_json(session / 'session.json')
    if config['mode'] != 'live':
        raise ValueError('Not a live recording')
    atomic_bytes(session / 'STOP', b'normal stop requested\n')
    deadline = time.monotonic() + args.wait
    while time.monotonic() < deadline:
        state = read_json(session / 'status.json')
        if state['state'] in ('stopped', 'failed'):
            print(json.dumps(state))
            return 0 if state['state'] == 'stopped' else 2
        time.sleep(.25)
    print(json.dumps({'session': str(session), 'stop_requested': True}))


def sessions(args):
    root = args.root.resolve()
    values = []
    for path in sorted(root.glob((args.case or '*') + '/*/session.json')):
        config = read_json(path)
        if getattr(args, 'mode', None) and config['mode'] != args.mode:
            continue
        values.append((path.parent, config))
    return values


def status(args):
    for path, config in sessions(args):
        state = read_json(path / 'status.json')
        if config['mode'] == 'dense':
            state.update(counts(path), frames=len(completed(path)), sealed=(path/'STOP').exists())
        print(json.dumps({'session': str(path), 'case': config['case'], 'mode': config['mode'],
                         **state, 'process_alive': alive(state.get('pid'))}, ensure_ascii=False))


def parse_time(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('Time filters require an explicit timezone, e.g. +09:00')
    return dt


def video(args):
    cutoff = now()  # Never include frames completed after invocation started.
    selected = [p.resolve() for p in args.sessions]
    if args.latest:
        if selected or not args.case:
            raise ValueError('--latest requires --case and no explicit sessions')
        available = sessions(args)
        if not available:
            raise ValueError('No matching recording sessions')
        selected = [available[-1][0]]
    if not selected:
        raise ValueError('Specify a session, or --latest --case CASE')
    if len(selected) > 1 and not args.combine:
        raise ValueError('Multiple sessions require explicit --combine in the supplied order')
    configs = [read_json(p / 'session.json') for p in selected]
    profiles = [read_json(p / 'profile.json') for p in selected]
    if any(c['case'] != configs[0]['case'] for c in configs) or any(p != profiles[0] for p in profiles):
        raise ValueError('Combined sessions must have the same case and identical rendering profiles')
    for path, config in zip(selected, configs):
        if digest((path / 'profile.json').read_bytes()) != config['profile_sha256']:
            raise ValueError('Session profile was modified')
    if len(selected) > 1 and (args.from_frame or args.to_frame):
        raise ValueError('Frame ranges apply to one session; use time ranges for combinations')
    begin = parse_time(args.since) if args.since else None
    end = parse_time(args.until) if args.until else None
    if begin and end and begin > end:
        raise ValueError('--since must precede --until')
    if args.from_frame and args.to_frame and args.from_frame > args.to_frame:
        raise ValueError('--from-frame must not exceed --to-frame')
    rows = []
    progress = []
    for path, config in zip(selected, configs):
        ready = completed(path, cutoff)
        pending = path / 'pending.json'
        stats = read_json(pending) if pending.exists() else {'pending': None}
        if config['mode'] == 'dense':
            stats = counts(path, cutoff)
        progress.append({'rendered_frames': len(ready), **stats})
        for row in ready:
            if args.from_frame and row['frame'] < args.from_frame:
                continue
            if args.to_frame and row['frame'] > args.to_frame:
                continue
            when = parse_time(row[args.time_field])
            if (begin and when < begin) or (end and when > end):
                continue
            rows.append((path, row))
    if not rows:
        raise ValueError('No completed frames in the selected range: ' + json.dumps(progress))
    ffmpeg = shutil.which(args.ffmpeg)
    if not ffmpeg:
        raise ValueError('FFmpeg is not available; supply --ffmpeg')
    destination = selected[-1] / 'videos'
    name = stamp() + '_' + uuid.uuid4().hex[:8]
    output = destination / (name + '.mp4')
    partial = destination / (name + '.partial.mp4')
    manifest = {'created_at': now(), 'cutoff': cutoff, 'fps': args.fps, 'tool_version': VERSION,
                'progress': progress, 'profile': profiles[0], 'sessions': list(map(str, selected)),
                'frames': [{'session': str(p), **r} for p, r in rows]}
    # Hardlinks/copies freeze the completed image set while recording continues.
    with tempfile.TemporaryDirectory(prefix='encode-', dir=destination) as temporary:
        for index, (path, row) in enumerate(rows, 1):
            src = path / row['image']
            dst = Path(temporary) / f'{index:08d}.png'
            try:
                os.link(src, dst)
            except OSError:
                shutil.copyfile(src, dst)
        command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin', '-n',
                   '-threads', '1', '-filter_threads', '1', '-framerate', str(args.fps),
                   '-start_number', '1', '-i', str(Path(temporary) / '%08d.png'),
                   '-frames:v', str(len(rows)), '-c:v', 'libx264', '-threads', '1',
                   '-preset', 'fast', '-crf', '20', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(partial)]
        try:
            subprocess.run(command, check=True)
            os.replace(partial, output)
        finally:
            partial.unlink(missing_ok=True)
    manifest['output'] = str(output)
    write_json(destination / (name + '.json'), manifest)
    print(json.dumps({'video': str(output), 'frames': len(rows), 'fps': args.fps,
                      'progress': progress, 'cutoff': cutoff}, ensure_ascii=False))


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('Must be finite and positive')
    return number


def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('Must be positive')
    return number


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--version', action='version', version=VERSION)
    sub = ap.add_subparsers(dest='command', required=True)
    root_default = HERE.parents[1] / 'timelapse'

    def output_options(p, required=True):
        p.add_argument('--root', type=Path, default=root_default)
        p.add_argument('--case', required=required)

    def capture_options(p):
        output_options(p)
        p.add_argument('--bounds', type=float, nargs=4)
        p.add_argument('--profile', type=Path, help='Reuse another session profile.json')
        p.add_argument('--size', type=int, nargs=2, default=[1920, 1080])
        p.add_argument('--normalize', choices=['outline', 'none'], default='outline')
        p.add_argument('--origin', type=float, nargs=2, default=[0, 0],
                       help='Fallback source origin when Edge.Cuts is absent')
        p.add_argument('--kicad-python')
        p.add_argument('--packages', action='append', default=[])
        p.add_argument('--render-timeout', type=positive, default=120)

    p = sub.add_parser('dense', help='Create an API capture session')
    capture_options(p)
    p.add_argument('--target', type=Path, help='PCB path for Git context at session start')
    p.set_defaults(func=dense)
    p = sub.add_parser('render', help='Drain or resume a dense queue')
    p.add_argument('session', type=Path)
    p.add_argument('--follow', action='store_true')
    p.set_defaults(func=render_queue)
    p = sub.add_parser('seal', help='Close dense input and let the renderer finish')
    p.add_argument('session', type=Path)
    p.set_defaults(func=seal)
    p = sub.add_parser('history', help='Render PCB blobs along one first-parent branch')
    capture_options(p)
    p.add_argument('--repo', type=Path, default=HERE.parents[1])
    p.add_argument('--branch', required=True)
    p.add_argument('--pcb', required=True, help='Repository-relative PCB path at each revision')
    p.add_argument('--start', help='Inclusive first commit')
    p.add_argument('--end', help='Inclusive last commit')
    p.set_defaults(func=history)
    p = sub.add_parser('watch', help='Watch a PCB or a folder containing one PCB')
    capture_options(p)
    p.add_argument('target', type=Path)
    p.add_argument('--interval', type=positive, default=1)
    p.add_argument('--settle', type=positive, default=.5)
    p.add_argument('--final-timeout', type=positive, default=15)
    p.add_argument('--queue-size', type=positive_int, default=16)
    p.add_argument('--background', action='store_true')
    p.set_defaults(func=watch)
    p = sub.add_parser('_watch', help=argparse.SUPPRESS)
    p.add_argument('session', type=Path)
    p.set_defaults(func=lambda a: run_watch(a.session.resolve()))
    p = sub.add_parser('stop', help='Request normal termination and final capture')
    p.add_argument('session', type=Path)
    p.add_argument('--wait', type=positive, default=30)
    p.set_defaults(func=stop_watch)
    p = sub.add_parser('status', help='List sessions and live process state')
    output_options(p, False)
    p.add_argument('--mode', choices=['git', 'live', 'dense'])
    p.set_defaults(func=status)
    p = sub.add_parser('video', help='Encode completed frames without stopping recording')
    output_options(p, False)
    p.add_argument('sessions', type=Path, nargs='*')
    p.add_argument('--latest', action='store_true')
    p.add_argument('--mode', choices=['git', 'live', 'dense'], default='live')
    p.add_argument('--combine', action='store_true')
    p.add_argument('--fps', type=positive, default=10)
    p.add_argument('--from-frame', type=positive_int)
    p.add_argument('--to-frame', type=positive_int)
    p.add_argument('--since')
    p.add_argument('--until')
    p.add_argument('--time-field', choices=['recorded_at', 'source_time'], default='source_time')
    p.add_argument('--ffmpeg', default='ffmpeg')
    p.set_defaults(func=video)
    return ap


def main():
    low_priority()
    args = parser().parse_args()
    try:
        if hasattr(args, 'origin') and not all(math.isfinite(v) for v in args.origin):
            raise ValueError('Origin must be finite')
        return args.func(args) or 0
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
