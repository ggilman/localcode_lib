# OpenCode wiring (shared): the generated opencode.json that points OpenCode
# at a project's local OpenAI-compatible endpoint, and the launch of OpenCode
# with it. The provider key, the display names and the model id are the
# caller's; everything else - schema, context/output limits, the config env,
# the --standalone flag - is the same in every project.

import json
import os
import subprocess

from localcode_lib import console
from localcode_lib import server as server_mod
from localcode_lib import util

OPENCODE_REPO = "anomalyco/opencode"
CONFIG_SCHEMA_URL = "https://opencode.ai/config.json"

# OpenCode context/output limits (identical across projects)
DEFAULT_CONTEXT_LIMIT = 131072
MAX_OUTPUT_LIMIT = 32768
MIN_OUTPUT_LIMIT = 256

# model display names longer than this are truncated with an ellipsis
_DISPLAY_NAME_MAX = 60


def output_limit_for(context_limit):
    """The output cap that goes with a context limit: a quarter of it, clamped."""
    return max(MIN_OUTPUT_LIMIT, min(MAX_OUTPUT_LIMIT, int(context_limit) // 4))


def served_model_ids(port):
    """The model ids the server's /v1/models reports (empty when unreachable)."""
    ids = []
    for model in server_mod.engine_models(port) or []:
        model_id = str((model or {}).get("id") or "").strip()
        if model_id:
            ids.append(model_id)
    return ids


def first_served_model_id(port):
    """The first model id /v1/models reports, or "" when none is served."""
    ids = served_model_ids(port)
    return ids[0] if ids else ""


def build_opencode_config(provider_key, provider_name, model_id, display_name,
                          port, api_key=None, context_limit=DEFAULT_CONTEXT_LIMIT,
                          permission_block=None):
    """The opencode.json dict: one local provider, one model, sharing disabled.
    Raises ValueError when the model id is empty."""
    model_id = str(model_id or "").strip()
    if not model_id:
        raise ValueError("the OpenCode model id must not be empty")

    display = str(display_name or model_id).strip() or model_id
    if len(display) > _DISPLAY_NAME_MAX:
        display = display[:_DISPLAY_NAME_MAX - 3] + "..."

    config = {
        "$schema": CONFIG_SCHEMA_URL,
        "provider": {
            provider_key: {
                "npm": "@ai-sdk/openai-compatible",
                "name": provider_name,
                "options": {
                    "baseURL": "http://127.0.0.1:%d/v1" % int(port),
                    "apiKey": api_key or "local",
                },
                "models": {
                    model_id: {
                        "name": display,
                        "limit": {
                            "context": int(context_limit),
                            "output": output_limit_for(context_limit),
                        },
                    },
                },
            },
        },
        "model": "%s/%s" % (provider_key, model_id),
        "small_model": "%s/%s" % (provider_key, model_id),
        "enabled_providers": [provider_key],
        "share": "disabled",
        "autoupdate": False,
    }
    if permission_block:
        config["permission"] = permission_block
    return config


def write_config_file(path, config):
    """Write the config dict as opencode.json with owner-only protection (the
    config carries the API key). Raises OSError when the file cannot be written."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    util.write_text_file(path, json.dumps(config, indent=2))
    server_mod.protect_private_file(path)


def launch_opencode(project_dir, exe_path, config_path, config_dir,
                    rg_exe=None, fail_hint=None):
    """Run OpenCode in the project folder with the generated config; returns
    when it exits. Exits via console.fail when OpenCode cannot be started."""
    env = dict(os.environ)
    env["OPENCODE_CONFIG"] = config_path
    # point OpenCode's config directory at the project's own app dir:
    # otherwise OpenCode also reads the user's global ~/.config/opencode
    # config, and its provider/model settings win over the generated one
    # (the first-run 503 on 2026-12-10 went to the user's Ollama instead)
    env["OPENCODE_CONFIG_DIR"] = config_dir
    cfg = util.read_json(config_path)
    if cfg is not None:
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(cfg)
    if rg_exe and os.path.isfile(rg_exe):
        env["PATH"] = os.path.dirname(rg_exe) + os.pathsep + env.get("PATH", "")

    console.write_step("Starting OpenCode in %s" % project_dir)
    try:
        proc = subprocess.Popen([exe_path, "--standalone", project_dir], env=env)
    except OSError as exc:
        console.fail("could not start OpenCode (%s)" % exc, fail_hint)
    try:
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except Exception:
            pass
