"""The working directory: where relative paths point and where this server may write.

Writes (saves, exports, plots) are allowed in the working directory and in the folder of any project that was
opened or saved through this server, nowhere else.
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_SUFFIX = ".p2dx"


class PathRefused(ValueError):
    pass


class Workspace:
    def __init__(self, workdir: Path):
        self.workdir = Path(workdir).resolve()
        self._project_folders: set[Path] = set()

    def ensure(self) -> Path:
        self.workdir.mkdir(parents=True, exist_ok=True)
        return self.workdir

    @property
    def exports(self) -> Path:
        return self.workdir / "exports"

    def resolve(self, path: str | os.PathLike) -> Path:
        raw = os.path.expandvars(os.path.expanduser(str(path).strip().strip('"')))
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.workdir / candidate
        return candidate.resolve()

    def project_file(self, path: str | os.PathLike) -> Path:
        resolved = self.resolve(path)
        if resolved.suffix.lower() != PROJECT_SUFFIX:
            resolved = resolved.with_name(resolved.name + PROJECT_SUFFIX)
        return resolved

    def remember_project(self, project_file: str | os.PathLike) -> None:
        self._project_folders.add(Path(project_file).resolve().parent)

    @property
    def writable_roots(self) -> list[Path]:
        return [self.workdir, *sorted(p for p in self._project_folders if p != self.workdir)]

    def check_writable(self, path: Path) -> Path:
        path = Path(path).resolve()
        for root in self.writable_roots:
            if path == root or root in path.parents:
                return path
        raise PathRefused(f"{path} is outside the working directory ({self.workdir}) and the folders of the projects "
                          f"opened here; this server writes only there. Use a path in the working directory, or open "
                          f"the project first.")

    def writable(self, path: str | os.PathLike) -> Path:
        return self.check_writable(self.resolve(path))
