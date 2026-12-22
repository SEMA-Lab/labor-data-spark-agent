# -*- coding: utf-8 -*-
"""Extracts the ministry's .7z archives of provenance/raw into one folder of text files.
  pip install py7zr
  python provenance/extract.py provenance/raw provenance/extracted
"""
import sys
from pathlib import Path

import py7zr

source, target = Path(sys.argv[1]), Path(sys.argv[2])
target.mkdir(parents=True, exist_ok=True)
for archive in sorted(source.rglob("*.7z")):
    with py7zr.SevenZipFile(archive) as z:
        names = z.getnames()
        z.extractall(target)
    print(archive.name, "->", ", ".join(names), flush=True)
print("DONE")
