"""Read-only Git identities, worktree inputs, and finding locations."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(value).hexdigest()


def git(root, *args, no_index=False, data=None):
    # check-ignore rejects --literal-pathspecs, even with NUL-delimited stdin.
    flags = [] if args[0] == "check-ignore" else ["--literal-pathspecs"]
    cmd = ["git", "--no-optional-locks", *flags, "-C", str(root), *args]
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_EXTERNAL_DIFF"):
        env.pop(name, None)
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    result = subprocess.run(cmd, env=env, input=data or b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0 and not ((no_index or args[0] == "check-ignore") and result.returncode == 1):
        raise ValueError(result.stderr.decode(errors="replace") or "Git failed")
    return result.stdout


def revision(root, ref):
    if not ref.strip():
        raise ValueError("empty revision")
    oid = git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{}").decode().strip()
    if git(root, "cat-file", "-t", oid).strip() not in (b"commit", b"tree"):
        raise ValueError("expected a commit or a tree")
    return oid


def relative(name):
    p = Path(name)
    if (not p.parts or p.is_absolute() or ".." in p.parts or any(part.casefold() == ".git" for part in p.parts)
            or p.as_posix() != name or "\0" in name):
        raise ValueError(f"expected a canonical repository-relative file: {name!r}")
    return p


def content_id(path):
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return "link", digest(os.fsencode(os.readlink(path)))
    if stat.S_ISDIR(mode):
        raise IsADirectoryError(path)
    if not stat.S_ISREG(mode):
        raise ValueError(f"expected a file: {path}")
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return mode, h.hexdigest()


class Snapshot:
    def __init__(self, root):
        self.root = root.resolve(strict=True)
        self.work_ids = {}
        self.index_ids = {}

    def work_file(self, name):
        file = self.root / relative(name)
        if file.parent.resolve() != file.parent:
            raise ValueError(f"indirect worktree parent; verify separately: {name}")
        return file

    def bind(self, version, inputs, delta):
        common = git(self.root, "rev-parse", "--git-common-dir").decode().rstrip("\n")
        version["project"] = digest(str((self.root / common).resolve()))
        names = set(inputs)
        if version["head"] in ("INDEX", "WORKTREE"):
            # Freeze identities when computing the plan, not later when saving evidence.
            index = git(self.root, "ls-files", "--stage", "-z")
            version["index_sha256"] = digest(index)
            for record in index.split(b"\0")[:-1]:
                meta, name = record.split(b"\t", 1)
                if meta.startswith(b"100"):
                    self.index_ids[name.decode()] = meta.decode()
                if version["head"] == "WORKTREE" and not meta.startswith(b"160000 "):
                    names.add(name.decode())
        if version["head"] == "WORKTREE":
            names.update(delta["untracked"])
        if names:
            contents = {}
            for name in sorted(names):
                try:
                    contents[name] = content_id(self.work_file(name))
                    if name in inputs and contents[name][0] == "link":
                        raise ValueError(f"--input requires a real file, not a symlink: {name}")
                except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
                    if name in inputs:
                        raise ValueError(f"missing explicit input: {name}")
                    contents[name] = None  # staged path deleted in working copy
            self.work_ids = {p: digest([value, self.index_ids.get(p)]) for p, value in contents.items()
                             if value is not None and value[0] != "link"}
            version["input_sha256"] = digest(contents)
            version["input_count"] = len(contents)
        if inputs:
            version["inputs"] = sorted(set(inputs))
            version["extra_sha256"] = digest({p: contents[p] for p in version["inputs"]})

    def verify_index(self, version):
        expected = version.get("index_sha256")
        if expected and expected != digest(git(self.root, "ls-files", "--stage", "-z")):
            raise ValueError("index changed during review; refresh the snapshot")

    @lru_cache(maxsize=512)
    def lines(self, ref, name):
        relative(name)
        if ref == "WORKTREE":
            file = self.work_file(name)
            if file.is_symlink() or file.is_dir():
                if not file.is_symlink() and not git(self.root, "ls-files", "--stage", "-z", "--", name).startswith(b"160000 "):
                    raise ValueError(f"not a source file: {name}")
                return None
            if not file.is_file():
                raise ValueError(f"no file in worktree: {name}")
            data = file.read_bytes()
        else:
            if ref == "INDEX":
                listing = git(self.root, "ls-files", "--stage", "-z", "--", name)
            else:
                listing = git(self.root, "ls-tree", "-z", ref, "--", name)
            meta, _, path = listing.partition(b"\t")
            if path != name.encode() + b"\0" or meta.startswith(b"040000 "):
                raise ValueError(f"no file at {ref}: {name}")
            if meta.startswith((b"160000 ", b"120000 ")):
                return None
            blob = meta.split()[1 if ref == "INDEX" else 2]
            data = git(self.root, "cat-file", "blob", blob.decode())
        if not data or b"\0" in data:
            return None
        return data.count(b"\n") + int(not data.endswith(b"\n"))

    def locate(self, item, version):
        side = item.get("side", "candidate")
        refs = {"base": version["base"], "candidate": version["head"]}
        if version["head"] == "WORKTREE":
            refs["index"] = "INDEX"
        if side not in refs:
            raise ValueError("invalid finding side")
        name = item["path"]
        relative(name)
        if refs[side] == "WORKTREE" and name not in version.get("inputs", []):
            if not os.path.lexists(self.work_file(name)):
                raise ValueError(f"no file in worktree: {name}")
            visible = git(self.root, "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", name)
            if name.encode() not in visible.split(b"\0"):
                raise ValueError(f"unbound worktree location {name}: include it with --input")
        size = self.lines(refs[side], name)
        line = item["line"]
        if size is None:
            if line is not None:
                raise ValueError("empty, binary, symlink or submodule location requires line: null")
        elif type(line) is not int or not 1 <= line <= size:
            raise ValueError(f"invalid {side} line for {item['path']} (1..{size})")
