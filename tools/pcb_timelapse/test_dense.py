import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pcb_capture import Capture, exclusive

HERE = Path(__file__).resolve().parent


class DenseTests(unittest.TestCase):
    def test_sampling_and_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'queue').mkdir()
            (root / 'snapshots').mkdir()
            recorder = Capture(root, every=2)
            board = Path()
            with patch('pcb_capture.serialize', return_value=b'test'), patch.object(
                    Path, 'GetFileName', return_value='test', create=True):
                self.assertEqual(recorder(board, 'move'), 1)
                self.assertIsNone(recorder(board, 'move'))
                with exclusive(root / 'queue/producer.lock'):
                    with self.assertRaises(OSError):
                        recorder(board, 'trial')
                self.assertEqual(recorder(board, 'final', force=True), 2)
                (root / 'STOP').touch()
                with self.assertRaises(ValueError):
                    recorder(board, 'final', force=True)
                recorder.enabled = False
                self.assertIsNone(recorder(board, 'disabled'))

    @unittest.skipUnless(os.getenv('TIMELAPSE_KICAD_PYTHON') and os.getenv('TIMELAPSE_TEST_PCB'),
                         'requires KiCad and a PCB fixture')
    def test_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed = Path(os.environ['TIMELAPSE_TEST_PCB'])
            path = root / 'copy.kicad_pcb'
            shutil.copyfile(seed, path)
            project = seed.with_suffix('.kicad_pro')
            copy = path.with_suffix('.kicad_pro')
            if project.exists():
                shutil.copyfile(project, copy)
            def run(*args):
                return subprocess.check_output([sys.executable, HERE / 'cli.py', *args],
                                               text=True).strip()
            session = Path(run('dense', '--case', 'test', '--root', root, '--bounds',
                               '-8', '-20', '30', '60', '--kicad-python',
                               os.environ['TIMELAPSE_KICAD_PYTHON']))
            subprocess.run([os.environ['TIMELAPSE_KICAD_PYTHON'], __file__, path, session],
                           check=True)
            run('render', session)
            # Simulate process death after PNG publication but before acknowledgement.
            (session / 'done/00000004.json').unlink()
            run('seal', session)
            run('render', session)
            records = [json.loads(p.read_bytes()) for p in sorted((session / 'records').glob('*.json'))]
            self.assertEqual([r['sequence'] for r in records], [1, 3, 4])
            self.assertEqual(records[0]['png_sha256'], records[-1]['png_sha256'])
            self.assertEqual(path.read_bytes(), seed.read_bytes())
            if project.exists():
                self.assertEqual(copy.read_bytes(), project.read_bytes())
            self.assertEqual(json.loads(run('status', '--root', root))['pending'], 0)


def native(path, session):
    import pcbnew as k
    board = k.LoadBoard(str(path))
    def state():
        items = list(board.GetTracks()) + list(board.GetPads()) + list(board.Zones())
        return (board.GetFileName(), [(i.GetNetCode(), i.GetNetname()) for i in items],
                [(z.IsFilled(), z.Outline().FullPointCount(),
                  z.GetFilledPolysList(z.GetLayer()).FullPointCount()) for z in board.Zones()
                 if not z.GetIsRuleArea()], board.GetDesignSettings().GetBoardThickness())
    before = state()
    capture = Capture(session)
    capture(board, 'start')
    capture(board, 'same')
    assert before == state()
    fp = next(f for f in board.GetFootprints() if f.GetReference() == 'C5')
    pos = fp.GetPosition()
    fp.SetPosition(k.VECTOR2I(pos.x+k.FromMM(1), pos.y))
    capture(board, 'move', 'trial')
    fp.SetPosition(pos)
    capture(board, 'restore', 'undo')
    assert before == state()


if __name__ == '__main__':
    native(Path(sys.argv[1]), sys.argv[2])
