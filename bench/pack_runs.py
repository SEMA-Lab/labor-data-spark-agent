"""Copies the battery output into runs/, one archive per arm, without what identifies the machine.

  python bench/pack_runs.py out/battery runs/2026-12-23-battery [<folder of another system> ...]

- The Windows user name is replaced by "user" in every file, and each text given in the
  environment variable PACK_HIDE (old=new pairs separated by ";") is replaced too.
- Arms whose name starts with "noskill-open" are stored reduced: the model had a shell there, and
  the output of its commands can list folders of the machine. For those runs the archive keeps the
  question, the outcome, the time, the written answer, the count of tool calls and every request
  the runner judged (the command or file asked for, the decision and its reason), not the outputs.
"""
import getpass
import io
import json
import os
import re
import sys
import tarfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
from score_runs import parts  # noqa: E402

source, target = Path(sys.argv[1]), Path(sys.argv[2])
swaps = [(re.compile(re.escape(getpass.getuser()), re.I), "user")]
for pair in filter(None, os.environ.get("PACK_HIDE", "").split(";")):
    old, new = pair.split("=", 1)
    # A path is hidden however its slashes are written, also doubled inside JSON text.
    swaps.append((re.compile(r"[\\/]+".join(re.escape(piece) for piece in re.split(r"[\\/]+", old)), re.I), new))
target.mkdir(parents=True, exist_ok=True)


def clean(text):
    for pattern, new in swaps:
        text = pattern.sub(lambda _: new, text)
    return text.encode("utf-8")


def reduced(path):
    run = json.loads(path.read_text(encoding="utf-8"))
    asked = {e["interaction"]["id"]: e["interaction"] for e in run["events"] if e.get("type") == "interaction.requested"}
    requests = []
    for decision in run.get("approvals", []):
        try:
            details = json.loads(asked[decision["id"]].get("details") or "{}")
        except (KeyError, json.JSONDecodeError):
            details = {}
        requests.append({"asked": details.get("command") or details.get("path") or details.get("targets") or details, "answer": decision["answer"], "why": decision["why"]})
    all_parts = parts(run)
    texts = [p.get("text") or "" for p in all_parts if p.get("type") == "text" and (p.get("text") or "").strip()]
    return json.dumps({"id": run["id"], "question": run["question"], "outcome": run["outcome"], "seconds": run["seconds"],
                       "answer": texts[-1] if texts and run["outcome"] == "done" else "",
                       "tool_calls": dict(Counter(p.get("name") for p in all_parts if p.get("type") == "tool")),
                       "requests": requests}, ensure_ascii=False, indent=1)


for item in sorted(source.iterdir()):
    if item.is_file():
        (target / item.name).write_bytes(clean(item.read_text(encoding="utf-8")))
for folder in [p for p in sorted(source.iterdir()) if p.is_dir()] + [Path(p) for p in sys.argv[3:]]:
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    with tarfile.open(target / (folder.name + ".tar.gz"), "w:gz") as archive:
        for file in files:
            small = folder.name.startswith("noskill-open") and file.suffix == ".json"
            data = clean(reduced(file) if small else file.read_text(encoding="utf-8"))
            info = tarfile.TarInfo((Path(folder.name) / file.relative_to(folder)).as_posix())
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    print(folder.name, len(files), "files", round((target / (folder.name + ".tar.gz")).stat().st_size / 1e6, 2), "MB")
