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
import time

from localcode_lib import console
from localcode_lib import paths
from localcode_lib import util


def read_manifest():
    """The recorded manifest, {} when missing or unreadable."""
    manifest = util.read_json(paths.MODEL_INTEGRITY_PATH)
    return manifest if isinstance(manifest, dict) else {}


def save_manifest(manifest, warn=False):
    """Write the manifest back; True when it was saved. With warn, a failed
    save narrates why (the run-stopping flows want the user to know)."""
    try:
        os.makedirs(paths.APP_DIR, exist_ok=True)
        util.write_text_file(paths.MODEL_INTEGRITY_PATH, json.dumps(manifest, indent=2))
        return True
    except OSError as exc:
        if warn:
            console.write_warn("could not save the model fingerprints (%s)" % exc)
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


def check_sha256(tag, file_paths):
    """The fail-closed sha256 policy: trust files whose size+mtime still match
    their record (no re-hash), re-hash everything else, and stop the run with
    console.fail when a re-hash does not match the recorded sha256. Records of
    files gone from disk are pruned so a fresh download re-baselines from a
    clean slate; records of files that still exist but are not part of the
    current set (another model's files under the same tag) are kept - pruning
    those would re-baseline altered files without comparison. Saves what
    changed. Returns how many files the set covers."""
    manifest = read_manifest()
    recorded = _recorded_files(manifest.get(tag))
    had_entries = bool(recorded)

    current = {os.path.abspath(path): path for path in file_paths}

    if not current:
        # every file of this model is gone: drop their fingerprints so a fresh
        # download re-baselines instead of failing against the old files
        gone = [key for key in recorded if not os.path.exists(key)]
        if gone:
            for key in gone:
                recorded.pop(key, None)
            manifest[tag] = {"files": recorded}
            save_manifest(manifest, warn=True)
        return 0

    pruned = False
    for stale in [key for key in recorded if key not in current]:
        if os.path.exists(stale):
            continue
        recorded.pop(stale, None)
        pruned = True

    to_hash = []
    trusted = 0

    for key, path in sorted(current.items()):
        entry = recorded.get(key)

        try:
            stat = os.stat(path)
        except OSError:
            stat = None

        if (isinstance(entry, dict) and stat is not None
                and entry.get("size") == stat.st_size
                and abs(float(entry.get("mtime") or 0) - stat.st_mtime) < 1e-6):
            trusted += 1
            continue

        to_hash.append((key, path, entry))

    changed = False

    if to_hash:
        console.write_info("fingerprinting %d model file%s with sha256%s"
                           % (len(to_hash), "" if len(to_hash) == 1 else "s",
                              " (first run only; large models can take several minutes)"
                              if not had_entries else " (changed files are re-checked)"))

    last_beat = 0.0

    for count, (key, path, entry) in enumerate(to_hash, 1):
        now = time.time()
        if now - last_beat >= 5:
            last_beat = now
            console.write_info("  hashed %d of %d files" % (count - 1, len(to_hash)))

        try:
            digest = util.sha256_of(path)
        except OSError as exc:
            console.write_warn("could not fingerprint the model file %s (%s)" % (path, exc))
            continue

        if isinstance(entry, dict) and entry.get("sha256") and entry["sha256"] != digest:
            console.fail("the model file %s does not match the sha256 fingerprint "
                         "recorded when it was downloaded; it may be corrupted or altered." % path,
                         "Delete the file and run again to download it afresh.")

        try:
            stat = os.stat(path)
        except OSError:
            stat = None

        recorded[key] = {"size": stat.st_size if stat else 0,
                         "mtime": stat.st_mtime if stat else 0,
                         "sha256": digest}
        changed = True

    if not had_entries:
        console.write_ok("recorded sha256 fingerprints of %d model files in %s"
                         % (len(recorded), paths.MODEL_INTEGRITY_PATH))
    elif not to_hash:
        console.write_ok("model files match their recorded sha256 fingerprints (%d files)"
                         % trusted)
    else:
        console.write_ok("model files re-verified: sha256 fingerprints match (%d files)"
                         % len(current))

    if changed or pruned or len(recorded) != len(current):
        manifest[tag] = {"files": recorded}
        save_manifest(manifest, warn=True)

    return len(current)
