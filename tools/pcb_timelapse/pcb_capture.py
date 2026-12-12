"""Opt-in KiCad producer. No renderer or Pillow dependency."""
import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


@contextmanager
def exclusive(path):
    # Process death releases the kernel lock. Producer and consumer never share it.
    with path.open('a+b') as f:
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def publish(path, data):
    tmp = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def serialize(board):
    import pcbnew
    out = pcbnew.STRING_FORMATTER()
    pcbnew.PCB_IO_KICAD_SEXPR().FormatBoardToFormatter(out, board)
    return out.GetString().encode('utf-8')


class Capture:
    def __init__(self, session=None, *, every=1, minimum_seconds=0, enabled=True):
        target = session or os.getenv('PCB_TIMELAPSE_SESSION')
        self.root = Path(target).resolve() if target else None
        self.enabled = enabled
        if every < 1 or minimum_seconds < 0:
            raise ValueError('Invalid sampling settings')
        self.every, self.minimum = every, minimum_seconds
        self.count, self.last = 0, float('-inf')

    def __call__(self, board, action, state='accepted', *, force=False):
        if not self.enabled or not self.root:
            return None
        if state not in ('accepted', 'trial', 'undo'):
            raise ValueError('Expected accepted, trial or undo')
        self.count += 1
        start = time.perf_counter()
        if not force and ((self.count-1) % self.every or start-self.last < self.minimum):
            return None
        root = self.root
        queue = root / 'queue'
        with exclusive(queue / 'producer.lock'):
            if (root / 'STOP').exists():
                raise ValueError('Session sealed')
            seq = max((int(p.stem) for p in queue.glob('*.json')), default=0) + 1
            at = datetime.now(timezone.utc).isoformat(timespec='microseconds')
            data = serialize(board)
            sha = hashlib.sha256(data).hexdigest()
            path = root / 'snapshots' / (sha + '.kicad_pcb')
            if not path.exists():
                publish(path, data)
            item = dict(sequence=seq, recorded_at=at, source_time=at, reason=action,
                        decision=state, target_pcb=board.GetFileName(), pcb_sha256=sha,
                        save_ms=(time.perf_counter()-start)*1000)
            publish(queue / f'{seq:08d}.json', json.dumps(item).encode())
            self.last = start
            return seq
