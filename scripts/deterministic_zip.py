"""Write a zip whose bytes depend ONLY on the files' paths and contents (Lesson 6B).

The system `zip` compresses with whatever zlib the machine has, so the same files gave a
different zip on the laptop than in CI. Here: sorted paths, fixed timestamp and permissions,
and no compression (ZIP_STORED), so any machine produces the identical archive.
Lambda accepts uncompressed zips; this one is ~10 MB, well under the 50 MB direct-upload limit.

  python scripts/deterministic_zip.py <source_dir> <output.zip>
"""
import sys
import zipfile
from pathlib import Path

src, out = Path(sys.argv[1]), Path(sys.argv[2])
files = sorted(p for p in src.rglob("*") if p.is_file())
with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as zf:
    for p in files:
        info = zipfile.ZipInfo(p.relative_to(src).as_posix(), date_time=(1980, 1, 1, 0, 0, 0))
        info.create_system = 3                      # unix
        info.external_attr = (0o100644 & 0xFFFF) << 16  # regular file, rw-r--r--
        info.compress_type = zipfile.ZIP_STORED
        zf.writestr(info, p.read_bytes())
print(f"{len(files)} files -> {out}")
