"""File protection tests using a disposable Git repository, no CAD edits."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from publish_cad import publish, safe_path


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "test")
        self.git("config", "user.email", "test@example.invalid")
        (self.repo / "cad").mkdir()
        (self.repo / "cad/a.kicad_pro").write_text("project")
        (self.repo / "cad/a.kicad_pcb").write_text("board")
        (self.repo / "cad/reports").mkdir()
        (self.repo / "cad/reports/daily.txt").write_text("excluded")
        self.sha = self.commit()
        self.dest = self.root / "review"

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], stderr=subprocess.STDOUT).decode().strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "snapshot")
        return self.git("rev-parse", "HEAD")

    def run_publish(self, **kw):
        return publish(self.repo, kw.pop("commit", self.sha), "cad", self.dest, **kw)

    def test_committed_bytes_not_dirty_source(self):
        (self.repo / "cad/a.kicad_pcb").write_text("dirty")
        self.run_publish()
        self.assertEqual((self.dest / "a.kicad_pcb").read_text(), "board")
        self.assertFalse((self.dest / "reports").exists())

    def test_edited_deleted_added_files_block(self):
        self.run_publish()
        target = self.dest / "a.kicad_pcb"
        for mode in ("edit", "delete", "add"):
            if mode == "edit": target.write_text("human")
            elif mode == "delete": target.unlink()
            else: (self.dest / "extra.kicad_sch").write_text("human")
            with self.assertRaisesRegex(ValueError, "Unincorporated"):
                self.run_publish()
            target.write_text("board")
        self.assertTrue((self.dest / "extra.kicad_sch").exists())

    def test_unknown_folder_and_worktree_block(self):
        self.dest.mkdir()
        (self.dest / "note.txt").write_text("keep")
        with self.assertRaises(ValueError): self.run_publish()
        (self.dest / ".git").write_text("gitdir: elsewhere")
        with self.assertRaises(ValueError): self.run_publish()

    def test_update_removes_only_old_unmodified_file(self):
        self.run_publish()
        (self.dest / ".history").mkdir()
        (self.dest / ".history/old.zip").write_bytes(b"keep")
        (self.repo / "cad/a.kicad_pcb").unlink()
        sha = self.commit()
        self.run_publish(commit=sha)
        self.assertFalse((self.dest / "a.kicad_pcb").exists())
        self.assertEqual((self.dest / ".history/old.zip").read_bytes(), b"keep")

    def test_adopt_only_after_committed_match(self):
        self.run_publish()
        (self.dest / "a.kicad_pcb").write_text("human")
        with self.assertRaises(ValueError): self.run_publish(adopt=True)
        (self.repo / "cad/a.kicad_pcb").write_text("human")
        sha = self.commit()
        self.run_publish(commit=sha, adopt=True)
        self.assertEqual(json.loads((self.dest / "source.json").read_text())["source_commit"], sha)

    def test_local_model_protection(self):
        model = self.root / "models"
        model.mkdir()
        (model / "usb.step").write_bytes(b"model")
        self.run_publish(local_models=model)
        with self.assertRaises(ValueError): self.run_publish()
        (self.dest / "models/vendor/usb.step").write_bytes(b"human")
        with self.assertRaises(ValueError): self.run_publish(local_models=model)

    def test_paths_and_locks(self):
        for name in ("../outside", "C:/escape", "/absolute", ".git/config", "x\\..\\outside"):
            with self.assertRaises(ValueError): safe_path(self.dest, name)
        self.run_publish()
        (self.dest / "a.lck").write_text("locked")
        with self.assertRaises(ValueError): self.run_publish()


if __name__ == "__main__":
    unittest.main()
