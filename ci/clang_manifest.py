"""Bind the toolchain contents independently of Gitiles archive timestamps."""
import hashlib
import json
import tarfile
from pathlib import PurePosixPath


def manifest(path):
    records = {}
    with tarfile.open(path, "r|gz") as archive:
        for item in archive:
            name = item.name
            p = PurePosixPath(name)
            if name in records or p.is_absolute() or ".." in p.parts or str(p) != name:
                raise ValueError(name)
            if item.isfile():
                with archive.extractfile(item) as stream:
                    value = hashlib.file_digest(stream, "sha256").hexdigest()
            elif item.issym():
                value = item.linkname
            elif item.isdir():
                value = ""
            else:
                raise ValueError(name)
            records[name] = [item.type.decode(), item.mode, value]
    return hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()
