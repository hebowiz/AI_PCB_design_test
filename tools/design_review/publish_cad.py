"""Publish committed KiCad projects to ordinary human folders; never discard edits."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path, PurePosixPath

MARKER = "source.json"
CAD_SUFFIXES = {".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_dru", ".kicad_sym", ".kicad_mod", ".sch", ".pro", ".lib", ".dcm"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def safe_path(root, name):
    rel = PurePosixPath(name)
    if rel.is_absolute() or not rel.parts or any(p in ("..", ".git") or ":" in p or "\\" in p for p in rel.parts):
        raise ValueError(f"Unsafe relative path: {name}")
    target = root.joinpath(*rel.parts)
    for item in [root, *target.parents, target]:
        if item.exists() and (item.is_symlink() or getattr(item, "is_junction", lambda: False)()):
            raise ValueError(f"Linked path is not supported: {item}")
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Path escapes destination: {name}")
    return target


def selected(name):
    p = PurePosixPath(name)
    return p.parts[0] in ("libraries", "models") or (len(p.parts) == 1 and (p.suffix in CAD_SUFFIXES or p.name in ("fp-lib-table", "sym-lib-table")))


def runtime(name):
    p = PurePosixPath(name)
    return ".history" in p.parts or any(x.endswith("-backups") for x in p.parts) or p.suffix in (".kicad_prl", ".lck")


def current_files(dest):
    result = {}
    if dest.exists():
        for p in dest.rglob("*"):
            name = p.relative_to(dest).as_posix()
            safe_path(dest, name)
            if p.is_file() and name != MARKER and not runtime(name):
                result[name] = digest(p.read_bytes())
    return result


def publish(repo, commit, project, dest, local_models=None, adopt=False):
    repo, dest = Path(repo).resolve(), Path(dest).absolute()
    project = PurePosixPath(project).as_posix().strip("/")
    source_dir = safe_path(repo, project)
    if dest.resolve() == repo or dest.resolve().is_relative_to(source_dir.resolve()) or source_dir.resolve().is_relative_to(dest.resolve()):
        raise ValueError("Destination overlaps repository or source project")
    safe_path(dest.parent, dest.name)
    if (dest / ".git").exists():
        raise ValueError("Destination must be an ordinary folder, not a Git worktree")
    sha = git(repo, "rev-parse", "--verify", commit + "^{commit}").decode().strip()
    payload = {}
    prefix = project + "/"
    for entry in git(repo, "ls-tree", "-r", "-z", sha, "--", project).split(b"\0"):
        if not entry:
            continue
        meta, raw_name = entry.split(b"\t", 1)
        mode, kind, oid = meta.decode().split()
        full = raw_name.decode("utf-8")
        if not full.startswith(prefix):
            continue
        name = full[len(prefix):]
        if not selected(name):
            continue
        if mode not in ("100644", "100755") or kind != "blob":
            raise ValueError(f"Unsupported source entry: {full}")
        safe_path(dest, name)
        payload[name] = git(repo, "cat-file", "blob", oid)
    if not any(n.endswith(".kicad_pro") for n in payload):
        raise ValueError("No KiCad project in committed source")
    local = {}
    if local_models is not None:
        local_root = Path(local_models).absolute()
        if not local_root.is_dir():
            raise ValueError("Local model directory does not exist")
        for p in local_root.rglob("*"):
            rel = p.relative_to(local_root).as_posix()
            safe_path(local_root, rel)
            if not p.is_file() or p.name == ".gitignore":
                continue
            name = "models/vendor/" + rel
            if name in payload:
                if payload[name] != p.read_bytes():
                    raise ValueError(f"Local model conflicts with Git: {name}")
                continue
            payload[name] = p.read_bytes()
            local[name] = {"path": str(p), "sha256": digest(payload[name])}
    wanted = {n: digest(data) for n, data in payload.items()}
    marker = dest / MARKER
    before = current_files(dest)
    old = None
    if marker.exists():
        old = json.loads(marker.read_text(encoding="utf-8"))
        if old.get("schema") != 1 or old.get("project") != project:
            raise ValueError("Unknown or incompatible source record")
        for n in old["files"]:
            safe_path(dest, n)
        if set(old.get("local_models", {})) - set(local):
            raise ValueError("Previously supplied local models must be supplied again")
        if not adopt and before != old["files"]:
            changed = sorted(n for n in before.keys() | old["files"].keys() if before.get(n) != old["files"].get(n))
            raise ValueError("Unincorporated edits; refusing overwrite: " + ", ".join(changed))
    elif dest.exists() and any(dest.iterdir()):
        raise ValueError("Existing nonempty folder has no source record; inspect manually")
    if dest.exists() and list(dest.rglob("*.lck")):
        raise ValueError("CAD lock file exists; close editor and inspect before update")
    if adopt:
        if old is None or before != wanted:
            raise ValueError("Adopt requires an existing copy identical to the committed source")
    else:
        # All preflight checks and source reads finish before touching the copy.
        dest.mkdir(parents=True, exist_ok=True)
        for name, data in payload.items():
            target = safe_path(dest, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        for name in set(before) - set(wanted):
            safe_path(dest, name).unlink()  # only unchanged files from the old manifest
    if current_files(dest) != wanted:
        raise ValueError("Copy verification failed; source record was not advanced")
    record = {"schema": 1, "source_commit": sha, "project": project, "files": wanted, "local_models": local}
    marker.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"source_commit": sha, "destination": str(dest), "files": len(wanted), "local_models": len(local), "adopted": adopt}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "commit", "project", "dest"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--local-models")
    p.add_argument("--adopt", action="store_true")
    args = p.parse_args()
    try:
        print(json.dumps(publish(**vars(args)), ensure_ascii=False, indent=2))
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        p.exit(2, str(exc) + "\n")


if __name__ == "__main__":
    main()
