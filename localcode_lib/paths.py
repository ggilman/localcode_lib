# filesystem locations shared by every project module.
#
# APP_DIR and friends are computed at import time from the configured Brand,
# so localcode_lib.brand.configure() must run before this import (the entry
# script's first library imports are brand, then paths).
import os

from localcode_lib import brand as _brand

BRAND = _brand.get()

IS_WINDOWS = os.name == "nt"
# the library folder itself; the project's own folder is its parent's parent
# when imported as <project>/localcode_lib/localcode_lib, so never rely on it
# for product files - SCRIPT_PATH/MENU_PATH/STATUS_PATH are set by the project.
LIB_DIR = os.path.dirname(os.path.abspath(__file__))


def _resolve_env_dir(env_name, fallback_tilde):
    value = (os.environ.get(env_name) or "").strip()
    if value and os.path.isabs(value):
        return os.path.normpath(value)
    try:
        expanded = os.path.expanduser(fallback_tilde)
        return os.path.abspath(expanded)
    except OSError:
        return os.path.abspath(os.path.expanduser("~"))


def _resolve_project_dir():
    try:
        return os.getcwd()
    except OSError:
        return os.path.abspath(os.path.expanduser("~"))


PROJECT_DIR = _resolve_project_dir()
if IS_WINDOWS:
    APP_DIR = os.path.join(_resolve_env_dir("LOCALAPPDATA", "~\\AppData\\Local"), BRAND.product)
else:
    APP_DIR = os.path.join(_resolve_env_dir("XDG_DATA_HOME", "~/.local/share"), BRAND.product)

OPENCODE_DIR = os.path.join(APP_DIR, "opencode")
OPENCODE_EXE = os.path.join(OPENCODE_DIR, "opencode.exe" if IS_WINDOWS else "opencode")
OPENCODE_CFG = os.path.join(APP_DIR, "opencode.json")
# the server API key: stored in APP_DIR (never in the repository, so it can never
# be committed); OpenCode and every probe send it as a Bearer key. The recorded
# yes/no choice from the first-run prompt sits next to it in a small JSON setting.
API_KEY_PATH = os.path.join(APP_DIR, "api_key")
API_KEY_SETTING_PATH = os.path.join(APP_DIR, "api_key_setting.json")
# sha256 fingerprints of the configured model file(s), recorded once after setup
# and re-checked on later runs (size+mtime unchanged means no re-hash needed)
MODEL_INTEGRITY_PATH = os.path.join(APP_DIR, "model_integrity.json")
STATE_PATH = os.path.join(APP_DIR, "state.json")
SETUP_PATH = os.path.join(APP_DIR, "setup.json")
DOWNLOAD_DIR = os.path.join(APP_DIR, "downloads")
LOG_DIR = os.path.join(APP_DIR, "logs")
UNPACK_DIR = os.path.join(APP_DIR, BRAND.unpack_dir_name)
RG_DIR = os.path.join(APP_DIR, "ripgrep")
RG_EXE = os.path.join(RG_DIR, "rg.exe" if IS_WINDOWS else "rg")
SANDBOX_DIR = os.path.join(APP_DIR, "sandbox")
WSL_DIR = os.path.join(APP_DIR, "wsl")
RG_ASSET_FILTER = ("ripgrep-*x86_64-pc-windows-msvc.zip" if IS_WINDOWS
                   else "ripgrep-*-x86_64-unknown-linux-musl.tar.gz")

# The project's own scripts folder (the directory holding the entry script,
# setup.py, status.py and the project's data/adapter modules). The entry sets
# this right after importing localcode_lib.paths; until then it points at the
# library's parent, which is only correct for the in-repo layout.
PROJECT_SCRIPTS_DIR = os.path.dirname(LIB_DIR)

# The project's three product files, set by the entry script at startup:
SCRIPT_PATH = None    # the entry script itself, e.g. basalt-coder.py
MENU_PATH = None      # the setup menu module (setup.py)
STATUS_PATH = None    # the status panel module (status.py)
