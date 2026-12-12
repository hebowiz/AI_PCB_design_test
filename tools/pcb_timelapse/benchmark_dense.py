"""Run with KiCad Python on an A-2 test copy only. Writes into a fresh directory."""
import json
import statistics
import sys
import time
from pathlib import Path

import pcbnew as k

from pcb_capture import Capture, serialize
from cli import atomic_bytes


def exercise(seed, directory, session=None, delay=.15):
    path = directory / 'test.kicad_pcb'
    assert path.read_bytes() == seed.read_bytes()
    board = k.LoadBoard(str(path))
    log = Capture(session, enabled=bool(session))
    fp = next(f for f in board.GetFootprints() if f.GetReference() == 'C5')
    start = fp.GetPosition()
    tracks = [t for t in board.GetTracks() if type(t) == k.PCB_TRACK]
    saved = []
    cpu = time.process_time()
    begin = time.perf_counter()

    def record(action, state='accepted'):
        t = time.perf_counter()
        if session == 'watch':
            atomic_bytes(path, serialize(board))
        else:
            log(board, action, state)
        saved.append(time.perf_counter()-t)
        if delay:
            time.sleep(delay)

    record('initial')
    for i in range(1, 7):
        fp.SetPosition(k.VECTOR2I(start.x+i*k.FromMM(.35), start.y))
        record('move', 'trial')
    fp.SetPosition(start)
    record('restore', 'undo')
    groups = {}
    for t in tracks:
        groups.setdefault(t.GetNetname(), []).append(t)
    nets = sorted(groups, key=lambda n: -sum(t.GetLength() for t in groups[n]))[:6]
    for net in nets:
        for t in groups[net]:
            board.Remove(t)
        record('remove '+net, 'trial')
    for net in reversed(nets):
        for t in groups[net]:
            board.Add(t)
        record('restore '+net, 'undo')
    record('same')
    elapsed = time.perf_counter()-begin
    print(json.dumps(dict(wall=elapsed, cpu=time.process_time()-cpu,
                          save_ms=1000*statistics.mean(saved), calls=len(saved))))


if __name__ == '__main__':
    exercise(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
