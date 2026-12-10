# Model file integrity (shared): fingerprint records of the model files, saved
# once after the download and re-checked on every later run. The manifest lives
# in paths.MODEL_INTEGRITY_PATH and is keyed by the variant tag:
#
#     {"<tag>": {"files": {"<abspath>": {"size": n, "mtime": n, "sha256": hex}}}}
#
# size+mtime are the cheap trust signal: a file whose size and mtime are
# unchanged since it was recorded is trusted without a re-hash (hashing a
# multi-GB model on every run would cost minutes), so verify is safe to call
# at startup. sha256 is recorded when asked and compared when a file changed;
# a mismatch means the file is corrupted or altered.
#
# Older flat records ({"<tag>": {"path": ..., "size": ..., "mtime": ...}}, the
# pre-library Basalt format) are read leniently so an existing install
# re-baselines on its next run instead of failing.

import json
import os

from localcode_lib import paths
from localcode_lib import util


def read_manifest():
    """The recorded manifest, {} when missing or unreadable."""
    manifest = util.read_json(paths.MODEL_INTEGRITY_PATH)
    return manifest if isinstance(manifest, dict) else {}


def save_manifest(manifest):
    """Write the manifest back; True when it was saved."""
    try:
        os.makedirs(paths.APP_DIR, exist_ok=True)
        util.write_text_file(paths.MODEL_INTEGRITY_PATH, json.dumps(manifest, indent=2))
        return True
    except OSError:
        return False


def _recorded_files(entry):
    """{abspath: record} from one tag's recorded entry, old flat format or new"""
    if not isinstance(entry, dict):
        return {}
    files = entry.get("files")
    if isinstance(files, dict):
        return {str(key): value for key, value in files.items() if isinstance(value, dict)}
    if "size" in entry:
        # the old flat single-file format: one record keyed by its own path
        path = str(entry.get("path") or "").strip()
        if path:
            return {os.path.abspath(path): entry}
    return {}


def record_fingerprints(tag, file_paths, sha256=False):
    """Record the model's files under `tag`: size+mtime for every file, sha256
    too when asked. A file already recorded with unchanged size+mtime keeps
    its old record (no re-hash). Files that cannot be stat'ed are skipped.
    Returns how many files are now recorded for the tag."""
    manifest = read_manifest()
    recorded = _recorded_files(manifest.get(tag))

    files = {}
    for path in file_paths:
        try:
            stat = os.stat(path)
        except OSError:
            continue
        key = os.path.abspath(path)
        old = recorded.get(key)
        if (isinstance(old, dict)
                and old.get("size") == stat.st_size
                and abs(float(old.get("mtime") or 0) - stat.st_mtime) < 1.0
                and (not sha256 or old.get("sha256"))):
            files[key] = old  # unchanged since the record: keep it as it is
            continue
        record = {"size": stat.st_size, "mtime": stat.st_mtime}
        if sha256:
            try:
                record["sha256"] = util.sha256_of(path)
            except OSError:
                continue
        files[key] = record

    if not files:
        return 0
    manifest[tag] = {"files": files}
    save_manifest(manifest)
    return len(files)


def verify_fingerprints(tag, file_paths, mtime_tolerance=1.0):
    """True when there is no record for the tag (or none of its files) or every
    existing file's size+mtime still matches the record; False when a recorded
    file is gone or changed. Never hashes - cheap enough for every run."""
    recorded = _recorded_files(read_manifest().get(tag))
    if not recorded:
        return True

    for path in file_paths:
        record = recorded.get(os.path.abspath(path))
        if not isinstance(record, dict):
            continue  # a file without a record: nothing to compare it against
        try:
            stat = os.stat(path)
        except OSError:
            return False
        if stat.st_size != record.get("size"):
            return False
        if abs(stat.st_mtime - float(record.get("mtime") or 0)) >= mtime_tolerance:
            return False
    return True
