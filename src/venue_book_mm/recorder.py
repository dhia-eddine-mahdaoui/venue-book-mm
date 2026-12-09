from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from typing import IO, NamedTuple


class Record(NamedTuple):
    ts: float
    venue: str
    kind: str  # "ws" for websocket frames, "snapshot" for REST snapshots
    raw: str


def _open(path: Path, mode: str) -> IO[str]:
    if path.suffix == ".gz":
        return gzip.open(path, mode + "t", encoding="utf-8")  # type: ignore[return-value]
    return open(path, mode, encoding="utf-8")


class Recorder:
    """Appends every raw venue message as one JSON line: ``{t, venue, kind, raw}``.

    The payload is stored verbatim (as a string) so replays are byte-exact -
    including numeric formatting that venue checksums depend on. ``.gz`` paths
    are compressed transparently.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = _open(self.path, "w")
        self.count = 0

    def write(self, ts: float, venue: str, kind: str, raw: str | bytes) -> None:
        text = raw.decode() if isinstance(raw, bytes) else raw
        self._fh.write(json.dumps({"t": ts, "venue": venue, "kind": kind, "raw": text}, separators=(",", ":")) + "\n")
        self.count += 1

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> Recorder:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def read_records(path: str | Path) -> Iterator[Record]:
    with _open(Path(path), "r") as fh:
        for line in fh:
            if line.strip():
                d = json.loads(line)
                yield Record(d["t"], d["venue"], d["kind"], d["raw"])
