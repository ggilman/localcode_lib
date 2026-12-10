# The offline bundle: stage the release assets and pack a self-reconstructing
# bundle that survives an air-gapped transfer.
#
# Ported from strata_coder's sc_offline.py (the engine-agnostic half) plus the
# generic pieces of its build_offline_bundle flow. What stays project-side:
# the engine staging (discovering/installing the engine tree, its engine
# binaries, the engine sandbox image), the engine's reconstruct.py text, the
# README notes, the manifest's engine fields and the companion file list - the
# build function composes this module's pieces (ensure_dest, stage_host_or_
# download, pick_container_backend, export_images, copy_chosen_models,
# write_bundle_zip, write_reconstruct, write_readme) around those.
#
# The window itself lives in localcode_lib.offline_ui.
#
# Import order: brand.configure() first (the env names are Brand-derived).

import fnmatch
import json
import os
import shutil
import subprocess
import time
import zipfile

from localcode_lib import brand as _brand
from localcode_lib import cli
from localcode_lib import console
from localcode_lib import paths
from localcode_lib import sandbox
from localcode_lib import system
from localcode_lib import util

_BRAND = _brand.get()

SELECTION_ENV = _BRAND.env("OFFLINE_SELECTION")      # "STRATA_OFFLINE_SELECTION"
GUI_CHILD_ENV = _BRAND.env("OFFLINE_GUI_CHILD")      # "STRATA_OFFLINE_GUI_CHILD"
BUNDLE_ZIP_NAME = "offline-bundle.zip"


# --- small helpers --------------------------------------------------------------

def is_safe_single_name(value):
    return (isinstance(value, str)
            and value not in ("", ".", "..")
            and os.path.basename(value) == value
            and not any(sep in value for sep in ("/", "\\"))
            and "\x00" not in value)


def sanitize_log_text(text):
    if not isinstance(text, str):
        text = str(text or "")
    # the shared control-character filter first, then the printable-ASCII mapping
    # this log format requires
    cleaned = console.sanitize_text(text)
    return "".join(ch if (ch == " " or (33 <= ord(ch) <= 126)) else " " for ch in cleaned).strip()


def same_or_under(path, parent):
    norm_path = os.path.normcase(os.path.abspath(path))
    norm_parent = os.path.normcase(os.path.abspath(parent))
    return norm_path == norm_parent or system.path_is_under(norm_path, norm_parent)


# --- staging --------------------------------------------------------------------

def stage_release_asset(repo, asset_name, exe_name, stage_name):
    """Download a release asset and stage its executable (kept out of the installs)."""
    if not is_safe_single_name(stage_name):
        console.write_warn("could not stage %s: invalid stage directory name" % exe_name)
        return None

    release = util.get_latest_release(repo)
    assets = (release or {}).get("assets") if isinstance(release, dict) else None
    if not isinstance(assets, list):
        assets = []
    asset = next(
        (a for a in assets
         if isinstance(a, dict) and fnmatch.fnmatch(str(a.get("name") or ""), asset_name)),
        None)

    if not asset:
        console.write_warn("could not stage %s: %s release has no %s" % (exe_name, repo, asset_name))
        return None

    safe_asset_name = os.path.basename(str(asset.get("name") or ""))
    if not is_safe_single_name(safe_asset_name):
        console.write_warn("could not stage %s: unsafe release asset name" % exe_name)
        return None

    download_url = asset.get("browser_download_url")
    if not isinstance(download_url, str) or not download_url.startswith("https://"):
        console.write_warn("could not stage %s: release asset has no valid HTTPS download URL" % exe_name)
        return None

    stage = os.path.join(paths.APP_DIR, stage_name)
    zip_path = os.path.join(paths.DOWNLOAD_DIR, safe_asset_name)
    if not system.path_is_under(stage, paths.APP_DIR) or not system.path_is_under(zip_path, paths.DOWNLOAD_DIR):
        console.write_warn("could not stage %s: staging path is outside allowed directory" % exe_name)
        return None

    os.makedirs(paths.DOWNLOAD_DIR, exist_ok=True)

    try:
        staged = util.get_downloaded_file(download_url, zip_path, stage, exe_name,
                                          util.asset_digest_sha256(asset))
    except Exception as exc:
        console.write_warn("could not stage %s (%s)" % (exe_name, exc))
        staged = None
    finally:
        if os.path.isfile(zip_path) or os.path.islink(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass

    return staged


def stage_host_or_download(exe_path, repo, asset_pattern, exe_name, stage_name):
    """The tool's executable already on this PC, or a freshly staged download of
    it. Returns (source_path_or_None, staged_dir_or_None); the staged dir (when
    not None) is cleaned up by cleanup_staged after the bundle is written."""
    if os.path.isfile(exe_path):
        return exe_path, None

    staged = stage_release_asset(repo, asset_pattern, exe_name, stage_name)

    if not staged:
        return None, None

    return staged, os.path.join(paths.APP_DIR, stage_name)


def cleanup_staged(staged_dirs):
    for stage in staged_dirs:
        shutil.rmtree(stage, ignore_errors=True)


# --- the console selection menu ----------------------------------------------------

def prompt_selection(questions, item_keys, found_models, dest_arg=None):
    """The console bundle menu: destination, the packable pieces and each found
    model. questions is the project's OFFLINE_QUESTIONS text dict, item_keys the
    piece keys to ask about (the engine's first), found_models the
    [(name, path, gb)] discovery list. Returns the selection dict."""
    if dest_arg:
        dest = dest_arg
    else:
        dest = cli.prompt_text(questions["dest"], util.default_bundle_folder())

    items = {}

    for key in item_keys:
        items[key] = cli.prompt_yes_no(questions[key], True)

    models = {}

    for name, path, gb in found_models:
        models[name] = {"path": path,
                        "include": cli.prompt_yes_no(questions["model"] % (name, gb), True)}

    return {"dest": dest, "items": items, "models": models}


def make_bundle(state, ask, build):
    """The -MakeOffline dispatch: the GUI window when the machine can display
    one (spawned detached; the selection comes back through SELECTION_ENV from
    the window's console child), the console menu otherwise. ask(dest_arg) ->
    selection dict; build(selection) does the packing."""
    console.write_step("Offline installer bundle")

    if not state["no_gui"] and not os.environ.get(SELECTION_ENV):
        if cli.is_available():
            prefill = {}

            if state["dest"]:
                prefill["dest"] = state["dest"]

            cli.spawn_detached_gui(paths.MENU_PATH, {GUI_CHILD_ENV: json.dumps({"prefill": prefill})})

            console.write_step("Bundle window opened in the background - this command finished; press OK in the window "
                               "and the bundle builds in its own console window")
            return

        console.write_warn("no display available - the console bundle menu runs instead")

    selection = None

    if os.environ.get(SELECTION_ENV):
        try:
            selection = json.loads(os.environ[SELECTION_ENV])
            if not isinstance(selection, dict):
                selection = None
                console.write_warn("the bundle selection was unreadable; the console menu will ask instead")
        except (ValueError, TypeError):
            selection = None
            console.write_warn("the bundle selection was unreadable; the console menu will ask instead")

    if not selection:
        selection = ask(state["dest"])

    build(selection)


# --- the bundle build pieces ---------------------------------------------------------

def ensure_dest(selection, forbidden_dirs=()):
    """Resolve the bundle folder from the selection (or the default), refuse any
    overlap with application/script/engine folders, create it and note a
    replaced previous zip. Returns the absolute dest."""
    raw_dest = selection.get("dest") if isinstance(selection, dict) else None
    if not isinstance(raw_dest, str) or not raw_dest.strip():
        raw_dest = util.default_bundle_folder()
    dest = os.path.abspath(os.path.normpath(raw_dest))

    for forbidden_dir in forbidden_dirs:
        if same_or_under(dest, forbidden_dir) or same_or_under(forbidden_dir, dest):
            console.fail("the bundle folder cannot overlap with an application or script folder: %s" % dest)

    try:
        os.makedirs(dest, exist_ok=True)
    except OSError as exc:
        console.fail("the bundle folder cannot be created: %s (%s)" % (dest, exc.strerror or exc))

    if os.path.isfile(os.path.join(dest, BUNDLE_ZIP_NAME)):
        console.write_info("the previous bundle zip at %s will be replaced" % dest)

    return dest


def copy_chosen_models(found_models, models_choice, dest, configured_model_dir,
                       model_noun="GGUF files"):
    """Copy the chosen model folders loose into <dest>/models (never zipped),
    with per-file progress and resume semantics. Returns
    (model_reports, model_gb, copied_models); model_reports is the
    [{name, path, size_gb, included}] list for the manifest."""
    models_out = os.path.abspath(os.path.join(dest, "models"))
    os.makedirs(models_out, exist_ok=True)

    found_models_by_name = {}
    model_reports = []
    model_gb = 0.0

    for name, path, gb in found_models:
        if not is_safe_single_name(name):
            console.write_warn("skipping model with unsafe folder name: %r" % (name,))
            continue

        found_models_by_name[name] = path
        entry = models_choice.get(name) if isinstance(models_choice, dict) else None

        if isinstance(entry, dict):
            include = bool(entry.get("include", True))
        else:
            include = True if entry is None else bool(entry)

        model_reports.append({"name": name, "path": path, "size_gb": gb, "included": include})

        if include:
            model_gb += gb

    copied_models = 0

    for report in model_reports:
        if not report["included"]:
            continue

        model_name = report["name"]
        if not is_safe_single_name(model_name):
            console.write_warn("skipping model with invalid name: %r" % (model_name,))
            continue

        target = os.path.abspath(os.path.normpath(os.path.join(models_out, model_name)))
        if (not system.path_is_under(target, models_out)
                or os.path.normcase(target) == os.path.normcase(models_out)):
            console.write_warn("skipping model %s: target path is outside bundle models folder" % model_name)
            continue

        discovered_src = found_models_by_name.get(model_name)
        entry = models_choice.get(model_name) if isinstance(models_choice, dict) else None
        candidate_src = entry.get("path") if isinstance(entry, dict) else None
        src = discovered_src

        if isinstance(candidate_src, str) and candidate_src.strip():
            norm_cand = os.path.abspath(os.path.normpath(candidate_src))
            if (discovered_src
                    and os.path.normcase(norm_cand) == os.path.normcase(os.path.abspath(discovered_src))):
                src = norm_cand
            elif (os.path.isdir(norm_cand)
                    and not os.path.islink(norm_cand)
                    and system.path_is_under(norm_cand, configured_model_dir)
                    and not same_or_under(norm_cand, dest)
                    and not same_or_under(dest, norm_cand)):
                src = norm_cand
            else:
                console.write_warn("ignoring untrusted model path for %s; using discovered model folder"
                                   % model_name)

        if not src or not os.path.isdir(src) or os.path.islink(src):
            console.write_warn("model folder for %s is gone; nothing copied" % model_name)
            continue

        src = os.path.abspath(os.path.normpath(src))
        if os.path.normcase(src) == os.path.normcase(target):
            copied_models += 1
            continue

        if same_or_under(dest, src) or same_or_under(src, dest):
            console.write_warn("skipping model %s: source folder overlaps with bundle destination" % model_name)
            continue

        if os.path.islink(target) or os.path.isfile(target):
            console.write_warn("a model folder named %s already exists in the bundle - it will be replaced"
                               % model_name)
            try:
                os.remove(target)
            except OSError:
                pass
        elif os.path.isdir(target):
            console.write_info("an existing bundle copy of %s was found - resuming into it "
                               "(files already copied at the right size are skipped)" % model_name)

        console.write_step("Copying model %s (%.1f GB) into the bundle - this can take a long time"
                           % (model_name, report["size_gb"]))

        try:
            copy_model_folder(src, target, model_name)
            copied_models += 1
        except Exception as exc:
            console.write_warn("the model folder copy failed (%s)" % exc)
            console.write_warn("the partial copy at %s was kept; running -MakeOffline again "
                               "resumes it instead of starting over" % target)

    if not model_reports:
        console.write_info("the models folder in the bundle is empty and kept: drop %s into it by hand "
                           "before the offline machine runs reconstruct.py" % model_noun)

    return model_reports, model_gb, copied_models


def copy_model_folder(src, target, label):
    """Copy a model folder into the bundle with per-file progress.

    Unlike shutil.copytree this (a) never deletes a partial result, so an
    interrupted build resumes instead of losing hours of copying (files already
    present at the right size are skipped), (b) shows what it is doing - a
    multi-GB copy is otherwise silent for the whole operation, and (c) tolerates
    dangling symlinks (HF-cache-style model folders can contain them) instead of
    failing the entire model."""
    os.makedirs(target, exist_ok=True)

    files = []
    total_bytes = 0

    # follow symlinked directories the way the old shutil.copytree did (an
    # HF-cache-style model folder can link whole snapshot directories); the
    # visited set makes a link cycle terminate instead of recursing forever
    visited = {os.path.realpath(src)}

    for current, dirs, names in os.walk(src, followlinks=True):
        keep = []
        for d in dirs:
            real = os.path.realpath(os.path.join(current, d))
            if real not in visited:
                visited.add(real)
                keep.append(d)
        dirs[:] = keep

        for name in names:
            full = os.path.join(current, name)
            if not os.path.isfile(full) and not os.path.islink(full):
                continue
            files.append(full)
            try:
                total_bytes += os.path.getsize(full)
            except OSError:
                pass

    done_files = 0
    done_bytes = 0
    last_beat = 0.0

    for full in files:
        rel = os.path.relpath(full, src)
        dest_file = os.path.join(target, rel)
        dest_dir = os.path.dirname(dest_file)

        try:
            if dest_dir and not os.path.isdir(dest_dir):
                os.makedirs(dest_dir, exist_ok=True)

            if os.path.isfile(dest_file):
                try:
                    full_size = os.path.getsize(full)
                    if os.path.getsize(dest_file) == full_size:
                        done_files += 1
                        done_bytes += full_size
                        continue
                except OSError:
                    pass

            shutil.copy2(full, dest_file)
        except OSError as exc:
            if os.path.islink(full):
                console.write_warn("  skipped the symlink %s (its target is not readable)" % rel)
                done_files += 1
                continue
            raise RuntimeError("could not copy %s (%s)" % (rel, exc))

        done_files += 1
        try:
            done_bytes += os.path.getsize(dest_file)
        except OSError:
            pass

        now = time.time()
        if now - last_beat >= 0.5:
            last_beat = now
            pct = (done_bytes * 100.0 / total_bytes) if total_bytes else 0.0
            console.write_info("  %s: %d%% copied (%.1f/%.1f GB, %d/%d files)"
                               % (label, min(100, int(pct)),
                                  done_bytes / (1024.0 ** 3), total_bytes / (1024.0 ** 3),
                                  done_files, len(files)))


def pick_container_backend(preferred_names):
    """The first ready container backend among preferred_names (the saved
    isolation choices, then "docker", "podman"), as (name, backend, tool) -
    or (None, None, None) when nothing is running."""
    for name in preferred_names:
        backend = sandbox.CONTAINER_BACKENDS.get(name)

        if not backend:
            continue

        tool, _detail = sandbox.container_ready(backend)
        if tool:
            return name, backend, tool

    return None, None, None


def export_images(tool, images, stage_dir):
    """docker/podman save each (tar_name, tag) pair into stage_dir. Returns the
    [{arcname, file, tag, path}] list of the tars that made it; failures are
    narrated (sanitized) and skipped, partial tars removed."""
    exported = []

    for tar_name, img_tag in images:
        tar_path = os.path.join(stage_dir, tar_name)
        console.write_info("exporting container image %s -> %s" % (img_tag, tar_name))
        try:
            proc = subprocess.run([tool, "save", "-o", tar_path, img_tag],
                                  capture_output=True, text=True, errors="replace", timeout=600)
        except (OSError, subprocess.SubprocessError) as exc:
            if os.path.isfile(tar_path) or os.path.islink(tar_path):
                try:
                    os.remove(tar_path)
                except OSError:
                    pass
            console.write_warn("could not export container image %s (%s)"
                               % (img_tag, sanitize_log_text(exc) or "save failed"))
            continue

        if proc.returncode == 0 and os.path.isfile(tar_path):
            exported.append({"arcname": "containers/" + tar_name,
                             "file": tar_name,
                             "tag": img_tag,
                             "path": tar_path})
        else:
            if os.path.isfile(tar_path) or os.path.islink(tar_path):
                try:
                    os.remove(tar_path)
                except OSError:
                    pass
            raw_lines = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-2:]
            detail = [sanitize_log_text(line) for line in raw_lines if sanitize_log_text(line)]
            console.write_warn("could not export container image %s (%s)"
                               % (img_tag, " | ".join(detail) if detail else "save failed"))

    return exported


def check_free_space(dest, need_gb):
    if system.get_free_gb(dest) < need_gb:
        console.fail("not enough free space on the bundle drive: about %s GB needed at %s." % (need_gb, dest),
                     "Pick another -Dest folder with room, or uncheck the models.")


# --- the zip, the trees and the tail ---------------------------------------------------

def _write_tree(handle, tree, dest):
    """One directory tree into the zip: symlinked dirs and files are skipped,
    exclude_dirs/exclude_files names are skipped at any level, and anything
    under the bundle destination is skipped (a bundle never carries itself)."""
    root = tree.get("root")
    if not root or not os.path.isdir(root) or os.path.islink(root):
        return

    arc_root = tree.get("arc") or os.path.basename(root)
    exclude_dirs = frozenset(tree.get("exclude_dirs") or ())
    exclude_files = frozenset(tree.get("exclude_files") or ())

    for current, dirs, files in os.walk(root):
        dirs[:] = [
            d for d in dirs
            if d not in exclude_dirs
            and not os.path.islink(os.path.join(current, d))
            and not same_or_under(os.path.join(current, d), dest)
        ]
        rel = os.path.relpath(current, root)
        arc = arc_root if rel == "." else arc_root + "/" + rel.replace(os.sep, "/")

        for name in files:
            if name in exclude_files:
                continue
            full_path = os.path.join(current, name)
            if not os.path.islink(full_path) and os.path.isfile(full_path):
                handle.write(full_path, arc + "/" + name)


def write_bundle_zip(dest, file_entries, manifest, trees=()):
    """One offline-bundle.zip in dest: file_entries [(arcname, src)] (.tar
    entries stored, not deflated - docker save tars are already compressed
    layers), then the directory trees, then manifest.json. Written to a temp
    name and os.replace'd over the previous zip; a failed write removes the
    temp and stops the run."""
    zip_path = os.path.join(dest, BUNDLE_ZIP_NAME)
    tmp_zip_path = "%s.tmp.%d" % (zip_path, os.getpid())
    console.write_step("Writing the bundle zip (everything except the models)")

    try:
        with zipfile.ZipFile(tmp_zip_path, "w", zipfile.ZIP_DEFLATED) as handle:
            for arcname, src in file_entries:
                if os.path.isfile(src):
                    handle.write(src, arcname,
                                 compress_type=(zipfile.ZIP_STORED if arcname.lower().endswith(".tar")
                                                else zipfile.ZIP_DEFLATED))

            for tree in trees:
                _write_tree(handle, tree, dest)

            handle.writestr("manifest.json", json.dumps(manifest, indent=2))

        os.replace(tmp_zip_path, zip_path)
    except BaseException as exc:
        if os.path.isfile(tmp_zip_path) or os.path.islink(tmp_zip_path):
            try:
                os.remove(tmp_zip_path)
            except OSError:
                pass
        if isinstance(exc, Exception):
            console.fail("the bundle zip could not be written (%s)" % exc)
        raise


def write_reconstruct(dest, reconstruct_text):
    util.write_text_file(os.path.join(dest, "reconstruct.py"), reconstruct_text)

    if not paths.IS_WINDOWS:
        try:
            os.chmod(os.path.join(dest, "reconstruct.py"), 0o755)
        except OSError:
            pass


def write_readme(dest, readme_lines):
    util.write_text_file(os.path.join(dest, "README-offline.txt"), "\n".join(readme_lines) + "\n")
