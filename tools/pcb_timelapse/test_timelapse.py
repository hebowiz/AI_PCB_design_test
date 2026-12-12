"""Standard-library regression tests; native integration is opt-in via environment.

TIMELAPSE_KICAD_PYTHON: KiCad Python executable
TIMELAPSE_TEST_PCB: A-2 PCB input (read only; mutations use temporary copies)
TIMELAPSE_TEST_OUTPUT: optional retained integration evidence folder
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import time
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli


class CoreTests(unittest.TestCase):
    def test_runtime_selects_active_environment_pillow(self):
        import PIL
        args = argparse.Namespace(kicad_python=sys.executable, packages=[], render_timeout=120)
        result = cli.runtime(args)
        self.assertEqual(result['packages'], [str(Path(PIL.__file__).resolve().parent.parent)])
        self.assertEqual(result['auto_selected_pillow']['version'], PIL.__version__)
        self.assertEqual(result['controller']['python'], sys.executable)
        self.assertEqual(result['controller']['venv'], sys.prefix != sys.base_prefix)

    def test_missing_pillow_does_not_fall_back_to_kicad_copy(self):
        args = argparse.Namespace(kicad_python=sys.executable, packages=[], render_timeout=120)
        with patch.dict(sys.modules, {'PIL': None}):
            with self.assertRaisesRegex(ValueError, 'no implicit KiCad Pillow fallback'):
                cli.runtime(args)

    def test_partial_and_quoted_expressions(self):
        for text in [b'', b'(kicad_pcb', b'(kicad_pcb "unterminated)',
                     b'(kicad_pcb))', b'(kicad_pcb) extra', b'(footprint)']:
            with self.subTest(text=text), self.assertRaises(ValueError):
                cli.complete_pcb(text)
        cli.complete_pcb(b'(kicad_pcb (text "a \\" (b) \\\\ c"))\n')

    def test_profiles_are_fixed(self):
        args = cli.parser().parse_args(['watch', 'board.kicad_pcb', '--case', 'A-2',
                                       '--bounds', '-5', '-8', '27', '58'])
        profile = cli.profile_for(args)
        self.assertEqual(profile['size'], [1920, 1080])
        self.assertEqual(profile['layers'], cli.LAYERS)
        self.assertEqual(args.interval, 1)
        args.bounds = [0, 0, 0, 2]
        with self.assertRaises(ValueError):
            cli.profile_for(args)
        args.bounds = [0, 0, 22, 50]
        args.size = [1919, 1080]
        with self.assertRaises(ValueError):
            cli.profile_for(args)

    def test_ambiguous_folder_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'a.kicad_pcb').touch()
            (path / 'b.kicad_pcb').touch()
            with self.assertRaises(ValueError):
                cli.choose_pcb(path)

    def test_unpublished_images_and_time_cutoff(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'records').mkdir()
            (path / 'frames').mkdir()
            (path / 'frames' / '00000003.png').touch()
            cli.write_json(path / 'records' / '00000001.json', {'published_at': '2026-01-01', 'frame': 1})
            cli.write_json(path / 'records' / '00000002.json', {'published_at': '2026-01-03', 'frame': 2})
            (path / 'records' / '.partial.tmp').write_text('broken')
            self.assertEqual([r['frame'] for r in cli.completed(path, '2026-01-02')], [1])

    def test_timezone_required(self):
        self.assertEqual(cli.parse_time('2026-12-09T00:00:00Z'),
                         cli.parse_time('2026-12-09T09:00:00+09:00'))
        with self.assertRaises(ValueError):
            cli.parse_time('2026-12-09T09:00:00')

    def test_branch_guard_and_transient_head(self):
        with tempfile.TemporaryDirectory() as directory:
            head = Path(directory) / 'HEAD'
            source = {'head_path': str(head), 'branch': 'design'}
            head.write_text('ref: refs/heads/design\n')
            cli.check_branch(source)
            head.write_text('')
            with self.assertRaises(OSError):
                cli.check_branch(source)
            head.write_text('ref: refs/heads/another-design\n')
            with self.assertRaises(RuntimeError):
                cli.check_branch(source)

    def test_session_cannot_be_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)
            cli.write_json(session / 'session.json', {})
            cli.Recorder(session)
            with self.assertRaises(FileExistsError):
                cli.Recorder(session)

    def test_reversion_is_preserved_while_renderer_is_busy(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)
            target = session / 'input.kicad_pcb'
            a, b = b'(kicad_pcb (version 1))', b'(kicad_pcb (version 2))'
            target.write_bytes(a)
            started = threading.Event()
            captured = []

            class SlowRecorder:
                def __init__(self, _):
                    self.config = {'source': {'pcb': str(target)}, 'queue_size': 16,
                                   'settle': .04, 'interval': .02, 'final_timeout': 2}
                    self.last_hash = None
                    self.failures = 0

                def capture(self, data, meta):
                    if cli.digest(data) != self.last_hash:
                        started.set()
                        time.sleep(.5)
                        captured.append(data)
                        self.last_hash = cli.digest(data)
                    return len(captured)

                def event(self, *args, **kwargs):
                    pass

                def status(self, *args, **kwargs):
                    pass

            def feed():
                started.wait(timeout=5)
                target.write_bytes(b)
                time.sleep(.2)
                target.write_bytes(a)
                time.sleep(.2)
                (session / 'STOP').touch()

            feeder = threading.Thread(target=feed)
            feeder.start()
            with patch.object(cli, 'Recorder', SlowRecorder), \
                    patch.object(cli, 'source_context', return_value={}), \
                    patch.object(cli.signal, 'signal'), patch.object(cli, 'low_priority'):
                self.assertEqual(cli.run_watch(session), 0)
            feeder.join()
            self.assertEqual(captured, [a, b, a])

    def test_git_reads_one_lineage_without_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            cli.git(repo, 'init', '-b', 'main')
            cli.git(repo, 'config', 'user.email', 'test@example.invalid')
            cli.git(repo, 'config', 'user.name', 'Test')
            board = repo / 'board.kicad_pcb'
            board.write_text('(kicad_pcb (version 1))')
            cli.git(repo, 'add', '.')
            cli.git(repo, 'commit', '-m', 'first')
            first = cli.resolve(repo, 'HEAD')
            cli.git(repo, 'switch', '-c', 'side')
            board.write_text('(kicad_pcb (version 999))')
            cli.git(repo, 'commit', '-am', 'side')
            side = cli.resolve(repo, 'HEAD')
            cli.git(repo, 'switch', 'main')
            board.write_text('(kicad_pcb (version 2))')
            cli.git(repo, 'commit', '-am', 'second')
            tip = cli.resolve(repo, 'HEAD')
            (repo / 'note.txt').write_text('no pcb change')
            cli.git(repo, 'add', '.')
            cli.git(repo, 'commit', '-m', 'unrelated')
            before = cli.git(repo, 'status', '--porcelain')
            args = cli.parser().parse_args(['history', '--repo', str(repo), '--branch', 'main',
                       '--pcb', 'board.kicad_pcb', '--case', 'test', '--bounds', '0', '0', '22', '50',
                       '--root', str(repo / 'output'), '--kicad-python', sys.executable])
            seen = []
            with patch.object(cli.Recorder, 'capture', lambda _, data, meta: seen.append((data, meta))), \
                    contextlib.redirect_stdout(io.StringIO()):
                cli.history(args)
            self.assertEqual([m['git_commit'] for _, m in seen], [first, tip])
            self.assertNotIn(side, [m['git_commit'] for _, m in seen])
            self.assertEqual(board.read_text(encoding='utf-8'), '(kicad_pcb (version 2))')
            self.assertEqual(cli.git(repo, 'symbolic-ref', '--short', 'HEAD').strip(), b'main')
            args.start = side
            with self.assertRaises(ValueError):
                cli.history(args)
            self.assertEqual(before, b'')


@unittest.skipUnless(os.environ.get('TIMELAPSE_KICAD_PYTHON') and os.environ.get('TIMELAPSE_TEST_PCB'),
                     'Set TIMELAPSE_KICAD_PYTHON and TIMELAPSE_TEST_PCB for native A-2 integration')
class NativeTests(unittest.TestCase):
    def test_native_watch_video_and_normalization(self):
        root = Path(os.environ.get('TIMELAPSE_TEST_OUTPUT', tempfile.mkdtemp(prefix='pcb-timelapse-test-')))
        root.mkdir(parents=True, exist_ok=True)
        source = Path(os.environ['TIMELAPSE_TEST_PCB'])
        original = source.read_bytes()
        target = root / 'test.kicad_pcb'
        target.write_bytes(original)
        python = os.environ['TIMELAPSE_KICAD_PYTHON']
        # Only these temporary copies are loaded AND saved by this test fixture.
        fixture = root / 'make_fixture.py'
        fixture.write_text('''import sys
import pcbnew as k
b=k.LoadBoard(sys.argv[1])
t=k.PCB_TRACK(b)
origin=b.GetBoardEdgesBoundingBox().GetOrigin()
t.SetStart(origin+k.VECTOR2I(k.FromMM(-2),k.FromMM(5)))
t.SetEnd(origin+k.VECTOR2I(k.FromMM(-2),k.FromMM(40)))
t.SetWidth(k.FromMM(.4)); t.SetLayer(k.B_Cu); b.Add(t)
k.SaveBoard(sys.argv[2],b)
delta=k.VECTOR2I(k.FromMM(100),k.FromMM(80))
for item in [*b.GetFootprints(),*b.GetTracks(),*b.GetDrawings(),*b.Zones()]: item.Move(delta)
k.SaveBoard(sys.argv[3],b)
''', encoding='utf-8')
        changed = root / 'changed.kicad_pcb'
        shifted = root / 'shifted.kicad_pcb'
        subprocess.run([python, str(fixture), str(target), str(changed), str(shifted)], check=True)
        base = [sys.executable, str(cli.HERE / 'cli.py')]
        command = base + ['watch', str(target), '--case', 'A-2-test', '--root', str(root / 'sessions'),
                         '--bounds', '-8', '-20', '30', '60', '--kicad-python', python,
                         '--interval', '.1', '--settle', '.2', '--final-timeout', '4']
        log = (root / 'watch-test.log').open('w')
        child = subprocess.Popen(command, stdout=log, stderr=log)

        def wait_for(predicate, timeout=40):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if predicate():
                    return
                if child.poll() is not None:
                    raise AssertionError('Watch process exited: ' + (root / 'watch-test.log').read_text(encoding='utf-8'))
                time.sleep(.1)
            raise AssertionError('Timed out waiting for integration result')

        session = None
        try:
            wait_for(lambda: bool(list((root / 'sessions').glob('*/*/session.json'))))
            session = next((root / 'sessions').glob('*/*/session.json')).parent
            wait_for(lambda: len(cli.completed(session)) == 1)
            time.sleep(.6)
            self.assertEqual(len(cli.completed(session)), 1)
            # A complete but invisible byte change also must not duplicate PNGs.
            target.write_bytes(original + b'\n\n')
            wait_for(lambda: 'visually_unchanged' in (session / 'events.jsonl').read_text(encoding='utf-8'))
            self.assertEqual(len(cli.completed(session)), 1)
            # Simulate a save paused halfway through, followed by a missing file.
            target.write_bytes(original[:len(original)//2])
            wait_for(lambda: 'read_error' in (session / 'events.jsonl').read_text(encoding='utf-8'))
            target.unlink()
            time.sleep(.4)
            self.assertIsNone(child.poll())
            target.write_bytes(b'(kicad_pcb (version invalid))')
            wait_for(lambda: 'render_error' in (session / 'events.jsonl').read_text(encoding='utf-8'))
            self.assertIsNone(child.poll())
            target.write_bytes(changed.read_bytes())
            wait_for(lambda: len(cli.completed(session)) == 2)
            self.assertIn('read_recovered', (session / 'events.jsonl').read_text(encoding='utf-8'))
            # Encode twice during monitoring; the recording process must survive.
            first = subprocess.run(base + ['video', str(session)], check=True, capture_output=True, text=True)
            first_video = json.loads(first.stdout)['video']
            second = subprocess.run(base + ['video', str(session), '--from-frame', '2', '--to-frame', '2',
                                           '--fps', '5'], check=True, capture_output=True, text=True)
            second_video = json.loads(second.stdout)['video']
            self.assertNotEqual(first_video, second_video)
            self.assertTrue(Path(first_video).exists())
            probe = shutil.which('ffprobe')
            if probe:
                metadata = json.loads(subprocess.check_output([probe, '-v', 'error', '-select_streams', 'v:0',
                    '-show_entries', 'stream=width,height,nb_frames,r_frame_rate', '-of', 'json', first_video]))
                self.assertEqual(metadata['streams'][0], {'width': 1920, 'height': 1080,
                                 'r_frame_rate': '10/1', 'nb_frames': '2'})
            self.assertIsNone(child.poll())
            cutoff = cli.now()
            target.write_bytes(shifted.read_bytes())
            wait_for(lambda: (session / 'events.jsonl').read_text(encoding='utf-8').count('visually_unchanged') >= 2)
            # Whole-board translation must produce identical pixels.
            self.assertEqual(len(cli.completed(session)), 2)
            # A final state change followed immediately by STOP tests final capture.
            target.write_bytes(original)
            stop = subprocess.run(base + ['stop', str(session), '--wait', '30'], check=True,
                                  capture_output=True, text=True)
            child.wait(timeout=10)
            self.assertEqual(child.returncode, 0)
            rows = cli.completed(session)
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[-1]['reason'], 'end')
            self.assertEqual(len(cli.completed(session, cutoff)), 2)
            self.assertEqual(rows[0]['png_sha256'], rows[2]['png_sha256'])
            self.assertFalse(any(r['render']['content_outside_frame'] for r in rows))
            self.assertEqual(len({r['render']['pixels_per_mm'] for r in rows}), 1)
            from PIL import Image
            for row in rows:
                with Image.open(session / row['image']) as image:
                    self.assertEqual(image.size, (1920, 1080))
            self.assertEqual(source.read_bytes(), original)
            cli.write_json(root / 'verification.json', {'session': str(session), 'frames': len(rows),
                           'source_unchanged': True, 'translated_pixels_identical': True,
                           'duplicate_content_and_image_suppressed': True,
                           'partial_and_missing_recovered': True, 'video_while_recording': True,
                           'native_loader_error_recovered': True,
                           'final_capture': True, 'videos': [first_video, second_video],
                           'stopped': json.loads(stop.stdout), 'tested_at': cli.now()})
        finally:
            if child.poll() is None:
                if session:
                    (session / 'STOP').touch()
                try:
                    child.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    child.terminate()
                    child.wait(timeout=10)
            log.close()


if __name__ == '__main__':
    unittest.main()
