"""Pfad-Sandbox: legt fest, wo der Agent lesen und schreiben darf."""

import os
from pathlib import Path


class PathDenied(Exception):
    """Verbotener Pfad."""


# Löst ".." und Symlinks auf, damit nur der echte Pfad geprüft wird.
def echter_pfad(pfad) -> Path:
    return Path(os.path.realpath(pfad))


# True, wenn kind innerhalb von eltern liegt (relative_to wirft sonst ValueError).
def liegt_in(kind: Path, eltern: Path) -> bool:
    try:
        kind.relative_to(eltern)
        return True
    except ValueError:
        return False


class PathPolicy:
    """Lesen: cwd + read_roots. Schreiben: nur cwd und nicht bei read_only."""

    def __init__(self, cwd, read_roots=(), read_only=False, path_aliases=()):
        self.cwd = echter_pfad(cwd)
        self.read_roots = [echter_pfad(r) for r in read_roots]
        self.read_only = read_only
        self.path_aliases = [(alias.rstrip("/"), echter_pfad(root)) for alias, root in path_aliases]

    # Relativer Pfad -> an cwd hängen, dann echten Pfad bestimmen.
    def _aufloesen(self, pfad) -> Path:
        raw = str(pfad).replace("\\", "/")
        for alias, root in self.path_aliases:
            if raw == alias:
                return root
            if raw.startswith(alias + "/"):
                suffix = raw[len(alias):].lstrip("/")
                return echter_pfad(root / Path(suffix))
        p = Path(pfad)
        if not p.is_absolute():
            p = self.cwd / p
        return echter_pfad(p)

    def agent_path(self, pfad) -> str:
        """Return a container alias for authorized host paths in tool responses."""
        echt = self.readable(pfad)
        for alias, root in self.path_aliases:
            if liegt_in(echt, root):
                suffix = echt.relative_to(root).as_posix()
                return alias if suffix == "." else f"{alias}/{suffix}"
        return str(echt)

    # Gibt den echten Pfad zurück, wenn Lesen erlaubt ist, sonst PathDenied.
    def readable(self, pfad) -> Path:
        echt = self._aufloesen(pfad)
        for wurzel in [self.cwd, *self.read_roots]:
            if liegt_in(echt, wurzel):
                return echt
        raise PathDenied(f"Lesen verboten: {pfad}")

    # Gibt den echten Pfad zurück, wenn Schreiben erlaubt ist, sonst PathDenied.
    def writable(self, pfad) -> Path:
        if self.read_only:
            raise PathDenied("Schreiben verboten: read_only")
        echt = self._aufloesen(pfad)
        if not liegt_in(echt, self.cwd):
            raise PathDenied(f"Schreiben verboten: {pfad}")
        return echt
