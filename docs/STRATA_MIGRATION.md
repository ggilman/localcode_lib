# Strata migration plan — adopting localcode_lib

Status: **complete** — the strata side ran through all nine §11 steps on
2026-12-10 (strata_coder master; every step verified before the next).
Written 2026-12-10 from the basalt_coder side; every mapping below was
verified against the code as it stood that day. Updated the same day for the
C1/C2 library-side extractions (§13, §14): `sandbox.py`, `offline.py` and
`offline_ui.py` now exist in the library. Strata's own code is the source of
truth where the two disagree.

Two findings after the plan was written, both landed strata-side:

- the offline bundle carries the library now (`build_offline_bundle` adds the
  `localcode_lib` package as a `scripts/localcode_lib/localcode_lib` tree;
  reconstruct.py already restored nested `scripts/` paths), and
- a release zip built with a plain `git archive` leaves the submodule out —
  the release build has to add `localcode_lib/` (the README says so).

Deferred: the §13.4 isolated docker/WSL live runs (the sandbox image and the
WSL rootfs are first-time builds on the verification machine; the name-fidelity
diff and every console/GUI gate were green).

Goal: `strata_coder` stops carrying mirror copies of the shared modules and
consumes `localcode_lib` the way `basalt_coder` does — one implementation,
engine differences behind the `Brand` + `EngineAdapter` seams. Basalt is the
reference implementation throughout; its files are named as templates below.

---

## 1. Why: the mirror copies are drifting

These Strata modules are near-duplicates of library modules. The library is
ahead on every one, so each library fix currently needs double-porting:

| Strata copy | Library twin | Drift (ins/del) | What the library has that Strata lacks |
|---|---|---|---|
| `sc_util.py` (696) | `util.py` | 295/147 | resume-capable downloader (`7e814d4`), `install_ripgrep`/`install_opencode` (`1ff2cb3`), process/path helpers (`62c4986`), `self_update_code(tag, entry_script)` |
| `sc_cli.py` (1008) | `cli.py` | 315/209 | brand-driven alias install (`install_alias` + legacy cleanup), `show_help(extra_help)`, `configure_session_env()` |
| `sc_server.py` (360) | `server.py` | 101/57 | `health_ready` readiness verdict + `engine_load_percent` (`d10fbf5`), `ensure_api_key` (`2c95203`), adapter-driven process discovery |
| `sc_paths.py` (52) | `paths.py` | 42/26 | brand-derived APP_DIR/unpack names, entry-set SCRIPT/MENU/STATUS paths |
| `sc_console.py` (420) | `console.py` | 8/5 | nothing — near-identical (imports + brand lock message) |
| `sc_system.py` shared half | `system.py` | — | GGUF metadata readers + KV weight math (`440c9ed`), `ram_stability_report` |
| `setup.py` GUI half | `setup_ui.py` (609) | — | the GUI framework, ported faithfully (`30db7b3`) |
| `status.py` (904) | `status_ui.py` (900) | — | the panel ported faithfully (`3323545`) |

Also missing on the Strata side entirely: `opencode.py` (`f5d55e0`),
`integrity.py` (`c2b4035`), `context.py`, `engine.py` (the adapter protocol),
`constants.py`, `brand.py`.

---

## 2. Target layout

```
strata_coder/
  localcode_lib/            <- git submodule (same repo basalt_coder uses)
  strata-coder.py           <- entry: bootstrap + phases (rewired, thinner)
  setup.py                  <- project menu text + option builders (kept), GUI removed
  status.py                 <- thin seam delegating to localcode_lib.status_ui
  sc_data.py                <- KEPT: VARIANTS table, embedded script texts, KV byte table
  sc_engine.py              <- NEW: StrataAdapter (the EngineAdapter implementation)
  sc_paths.py               <- SHRUNK to a shim: re-export library paths + STRATA_SETTINGS_PATH
  sc_sandbox.py             <- SHRUNK by C1 (§13): the generic half moves to
                               library sandbox.py; the strata tail (engine
                               staging, isolated-config rewrite, engine-in-
                               isolation servers, strata-named stop functions)
                               stays
  sc_offline.py             <- SHRUNK by C2 (§14): the generic pieces move to
                               library offline.py / offline_ui.py;
                               build_offline_bundle stays as the project-side
                               build(selection)
  sc_install.py             <- SHRUNK: strata engine install helpers stay; the generic
                               half moves to library util (already there)
  sc_system.py              <- SHRUNK: strata-specific discovery/diagnostics stay;
                               the shared half + GGUF math move to library system (already there)
  sc_util.py                <- DELETED
  sc_cli.py                 <- DELETED
  sc_console.py             <- DELETED
  sc_server.py              <- DELETED
```

Deleted mirrors go last (step 6 in §11) — while the migration proceeds, both
copies exist and either can run.

---

## 3. Prerequisites

1. **The library needs a remote.** `localcode_lib` has no GitHub repo yet and
   `basalt_coder/.gitmodules` records the local path
   `C:/Developer/basalt_coder/localcode_lib` as the submodule URL. Before
   strata can add the submodule, the library needs a real repo (a plain one —
   create it empty, no README) and the URL fixed on the parent side.
2. **Strata adds the submodule:**
   `git submodule add <library-url> localcode_lib` (branch `main`).
3. **No behavior changes ride along.** This migration is structural: every
   step must leave `scode` behaving identically. Functional gaps (the sha256
   integrity flow, §7.3) are called out where they need a decision.

---

## 4. Brand and bootstrap

### 4.1 The Strata Brand

Decision (2026-12-10): a `BRAND_STRATA` preset in `brand.py`, next to
`BRAND_BASALT` (landed) — strata's bootstrap configures it in one line.
The values, all verified against Strata's code:

```python
BRAND_STRATA = Brand(
    product="strata-coder",        # APP_DIR name: %LOCALAPPDATA%\strata-coder (unchanged)
    engine_key="strata",           # state/engine naming; env prefix STRATA_
    engine_display="Strata",       # user-facing prose
    alias="scode",
    legacy_aliases=("s2code",),    # sc_cli strips "s2code" profile blocks today
    coder_repo="ggilman/strata_coder",   # sc_data.CODER_REPO
    engine_repo="Niko1221/Strata",       # sc_data.STRATA_REPO
    engine_org="Niko1221",         # verify: basalt uses its repo owner for display
)
```

The derived env names then match what Strata already uses everywhere, so
spawned GUI children and running servers keep working:

| Env var | Brand call | Current Strata definition |
|---|---|---|
| `STRATA_SESSION_HOLD` | `env("SESSION_HOLD")` | `sc_cli.py:523` |
| `STRATA_SETUP_GUI_CHILD` | `env("SETUP_GUI_CHILD")` | `setup.py:1195` |
| `STRATA_STATUS_GUI_CHILD` | `env("STATUS_GUI_CHILD")` | `status.py:1045` |
| `STRATA_OFFLINE_GUI_CHILD` | `env("OFFLINE_GUI_CHILD")` | `setup.py:571` (default string) |
| `STRATA_API_KEY` | — (engine-read, not brand) | `strata-coder.py:1224-1232` |

### 4.2 Bootstrap order in `strata-coder.py`

Mirror `basalt-coder.py:25-60` exactly — brand first, then paths, then the
adapter, then everything else:

```python
_SELF_DIR = os.path.dirname(os.path.abspath(__file__))
_LIB_DIR = os.path.join(_SELF_DIR, "localcode_lib")
for _p in (_SELF_DIR, _LIB_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from localcode_lib import brand
brand.configure(<STRATA_BRAND>)

from localcode_lib import paths
paths.PROJECT_SCRIPTS_DIR = _SELF_DIR
paths.SCRIPT_PATH = os.path.join(_SELF_DIR, "strata-coder.py")
paths.MENU_PATH = os.path.join(_SELF_DIR, "setup.py")
paths.STATUS_PATH = os.path.join(_SELF_DIR, "status.py")

import sc_data
from sc_engine import StrataAdapter
from localcode_lib import context
ADAPTER = StrataAdapter()
context.configure(ADAPTER)

from localcode_lib import cli, console, ...   # everything else
cli.configure_session_env()                    # sets SESSION_HOLD_ENV from brand
```

Note `sc_data` stays importable by path (setup.py/status.py load the entry by
path today — same mechanism as basalt's).

---

## 5. Module-by-module mapping

### 5.1 `sc_paths.py` → `localcode_lib.paths` + tiny shim

The library `paths` covers everything except `STRATA_SETTINGS_PATH` (Strata's
engine settings json in `%APPDATA%\Strata`). Keep `sc_paths.py` as a shim:

```python
from localcode_lib.paths import *   # IS_WINDOWS, PROJECT_DIR, APP_DIR, OPENCODE_*, ...
STRATA_SETTINGS_PATH = ...          # the one strata-specific location
```

Differences to know:
- `SCRIPT_PATH`/`MENU_PATH`/`STATUS_PATH` are no longer module constants —
  the entry sets them (§4.2). Code reading them before the entry runs gets
  `None`.
- `UNPACK_DIR` changes: today `strata-unpack`, library gives
  `brand.unpack_dir_name` = `strata-coder-unpack`. Old staging dirs are
  orphaned (harmless; recreated on demand). Decision: accept the new name;
  no override.

### 5.2 `sc_console.py` → `localcode_lib.console` (drop-in)

The only diffs are the import lines and the lock message
("waiting for the other strata-coder process" — the library emits
`brand.get().product`, which is `strata-coder`, so the text is identical).
Replace every `import sc_console` with the library console;
`sc_console._is_symlink_or_reparse` / `._console_safe` / `._emit` etc. all
exist in the library console.

### 5.3 `sc_util.py` → `localcode_lib.util` (delete; adjust call sites)

Function-level diffs (from the tree diff):

| Strata | Library | Migration note |
|---|---|---|
| `saved_strata_isolation(saved)` | `saved_engine_isolation(saved)` | library already falls back to the legacy `strataIsolation` key (`util.py:124-136`) — old setup.json files load untouched |
| `default_model_folder(saved)` | `default_model_folder(saved, engine_settings_reader=None)` | strata passes `lambda: read_json(STRATA_SETTINGS_PATH)` to keep reading the engine's last data_dir |
| `saved_setup_port(saved=None)` | `saved_setup_port(saved=None, default_port=8080)` | same default; strata may pass `sc_data.DEFAULT_PORT` (also 8080) |
| `self_update_code(tag)` | `self_update_code(tag, entry_script)` | pass `paths.SCRIPT_PATH` |
| `get_release_by_tag(repo, tag)` | `+ timeout=30` param | call sites unchanged |
| — | `get_release_assets`, `install_ripgrep`, `install_opencode`, `opencode_asset_name` | new (§7.4) |
| — | `clean_process_line`, `terminate_process_tree`, `norm_compare_path`, `safe_cli_path` | new (§7.4); replace `sc_install._clean_process_line`/`_terminate_process_tree`/`_norm_compare_path`/`_safe_cli_path` |
| `download_file` (no resume) | resume-capable (`Range` + 206 check + prefix hashing, keeps partial on curl failure) | library is strictly better; adopt as-is |

`check_repo_update`, `get_latest_release`, `is_safe_version`,
`sanitize_version_tag`, `same_release_version`, `run_native`,
`existing_ancestor`, `http_head_size`, `sha256_of`, `asset_digest_sha256`,
`extract_archive`, `get_downloaded_file`, `find_matching_file`,
`install_tool_from_release`, `show_log_tail`, `read_json`,
`write_text_file`, `update_profile_block`, `get_int_setting`, `save_state`,
`no_window_flags`, `default_bundle_folder`: identical names/semantics —
mechanical import swap.

### 5.4 `sc_cli.py` → `localcode_lib.cli` (delete; adjust call sites)

| Strata | Library | Migration note |
|---|---|---|
| `install_scode_alias(shell)` | `install_alias(shell)` | alias name + legacy cleanup come from the Brand (`_legacy_names()` strips the `s2code` blocks — same markers `sc_cli.py:242,271`) |
| `show_help()` | `show_help(extra_help="")` | pass Strata's extra flags text (`-MakeOffline`, `-Tune`, `-StrataIsolation`, ...) |
| `SESSION_HOLD_ENV` constant | `cli.configure_session_env()` sets it from brand | call it once at entry import (basalt does, `basalt-coder.py:61`) |
| `get_calling_shell`, `_bash_block`, `_ps_quote`, `_strip_legacy_block`, `_oem_encoding`, `_enable_dpi_awareness`, `is_available`, `spawn_detached_gui`, `session_hold_gui`, `_interactive_available`, `_encodable`, `_wait_for_key_ms`, `_read_key`, `_interactive_choice`, `_legend_lines`, `prompt_choice`, `select_ordered_default`, `prompt_text`, `prompt_port`, `prompt_yes_no`, `prompt_setup_params`, `validate_folder`, `load_companion`, `load_setup`, `load_status`, `_COMPANION_MODS` | same names in library `cli.py` | mechanical; verify `load_setup`/`load_status` still resolve `setup.py`/`status.py` next to the entry after the mirror deletion |

### 5.5 `sc_server.py` → `localcode_lib.server` (delete; adapter takes the engine parts)

| Strata | Library | Adapter piece |
|---|---|---|
| `strata_health(port)` | `engine_health(port)` | `health_is_ours(h)`: `h.get("service") == "strata"` |
| `strata_models(port)` | `engine_models(port)` | none (identical body) |
| `strata_ready(port)` | `engine_ready(port)` | `health_ready(h)`: return `None` — the generic heuristic (loaded, or models listed) *is* `strata_ready`'s logic |
| `strata_chat_completion(port, model_id)` | `engine_chat_completion(...)` | none (identical body) |
| `strata_server_processes()` | `server_processes()` | `server_process_names()` → `["python.exe", "pythonw.exe", "python3.exe"]` (today's CIM filter); `server_process_matches(cmdline)` → the `_looks_like_strata_server` regex (`server.py` + `--engine strata`, keep the function in `sc_engine.py`) |
| `wait_strata_ready(...)` | `wait_server_ready(...)` | none; heartbeat gains the optional load percent |
| `_process_command`, `_process_exists_win` | library-private | call sites use `server_processes()`/`server_port()` |
| `port_in_use`, `server_port`, `protect_private_file`, all api-key primitives | same names | — |
| — | `ensure_api_key(force=False)`, `engine_load_percent` | new (§7.2) |

Constants: `sc_data.PORT_MIN/PORT_MAX/DEFAULT_PORT/LOAD_MINUTES` (1/65535/8080/15)
are identical to library `constants.py` — verified. `server_port`'s fallback
default matches too.

### 5.6 `sc_system.py` → library `system.py` + strata remainder

Already mirrored (delete from `sc_system.py`, import from library):
`spec_vram_mib`, `grade_variant`, `pick_best_variant`, `variants_for`,
`pick_variant_default`, `get_free_gb`, `get_folder_gb`, `get_candidates`,
`get_smart_app_control_state`, `get_smart_app_control_blocks`,
`assert_not_blocked_by_smart_app_control`, `_ram_gb`, `_cpu_spec`,
`get_system_spec`, `path_is_under`.

Moved to library `system.py` (`440c9ed`): `_read_exact`, `read_gguf_string`,
`GGUF_VALUE_SIZES`, `read_gguf_value`, `read_gguf_meta`, `get_gguf_arch`,
`get_kv_weights_per_token`, `get_gguf_trained_context` (the `sc_util.get_int_setting`
references became `util.get_int_setting`).

Stays in `sc_system.py` (strata-specific): `resolve_strata_root`,
`find_strata_roots`, `variant_tag`, `variant_present`, `find_local_models`,
`venv_python`, `strata_components_dir`, `is_component_package_intact`,
`prune_broken_strata_components`, `resolve_strata_config_exe`,
`test_strata_model_files`, `test_strata_config`, `test_strata_engine_missing`,
`get_config_arg_value`, `get_configured_context`, `model_shard_filter`,
`variant_shard_prefix`, `count_matching`, `find_model_shard`,
`get_kv_bytes`, `get_kv_cache_gb` (they read `sc_data.KV_BYTES_PER_WEIGHT` —
the project's table), `show_ram_stability` (the GGUF-measuring wrapper; it
delegates the report to library `system.ram_stability_report(spec, model_name,
min_ram_gb, configured, kv_quant, kv_gb, kv_baseline_gb)` — the same pattern
as basalt's `ram_stability_summary`), `SMART_APP_CONTROL_HINT` (becomes the
adapter's `smart_app_control_hint()`).

### 5.7 `setup.py` — keep the text, drop the GUI framework

`setup_ui.run_setup_gui(entry, menu, overrides)` (`30db7b3`) consumes the
menu module's contract; Strata's `setup.py` already defines most of the names:
`CHILD_ENV`, `isolation_rows_here`, `strata_isolation_options`,
`context_options`, `kv_options`, `context_label`, `trained_context_text`,
`short_name`, `variant_label`, `quality_stars`, `grade_legend`,
`variant_info_text(adapter, variant, grade, note, ram_gb, ...)`,
`variant_info`/`isolation_info`/`context_info_text`/`kv_info_text`/
`start_opencode_info_text`/`offline_info_text`/`scode_info_text`,
`speed_nudge`... Keep all of it (project prose), delete the GUI framework
(`_show_info_popup`, `_clean_child_env`, `_spawn_cli_in_terminal`, the window
code, the child-env handling at the bottom). Template: basalt's `setup.py`
(365 lines) + basalt's `run_setup_menu` seam in `basalt-coder.py`.

The KV combo rebuilds per selected variant inside `setup_ui` — Strata's
per-family KV choices work as-is. `CHILD_ENV` can stay the literal
`"STRATA_SETUP_GUI_CHILD"` (equals `brand.env("SETUP_GUI_CHILD")`).

### 5.8 `status.py` → thin seam (904 → ~75 lines)

Template: basalt's `status.py` (72 lines) — `_load_entry()` by path,
`run_status(entry, port, no_gui)` delegating to `status_ui.run_status`, and a
`main()` for direct runs. Strata-specific additions:

- the entry (`strata-coder.py`) must expose the optional discovery hook
  `isolated_server_ports` = `sc_sandbox.isolated_strata_ports` (status_ui
  reads it via `getattr(entry, "isolated_server_ports", None)`,
  `status_ui.py:181-184`);
- port default: `util.saved_setup_port(None, sc_data.DEFAULT_PORT)`;
- the field differences (live speed from `/status` `tokens_per_s`, lifetime
  output from `totals.output_tokens`) are already absorbed in
  `status_ui.get_status_display` — nothing to do.

---

## 6. The entry script (`strata-coder.py`)

The `_Run`/phase architecture stays (basalt's flat `main` is a different
shape; unifying them is explicitly out of scope). What changes inside:

1. **Bootstrap** per §4.2; the `sc_*` import blocks shrink to the kept
   modules; imports switch to `localcode_lib.*` names.
2. **Constants**: `ISOLATION_CHOICES`/`STRATA_ISOLATION_CHOICES` →
   `util.ISOLATION_CHOICES`/`util.ENGINE_ISOLATION_CHOICES` (identical
   values: `none|local|docker|podman|wsl` / `none|docker|podman|wsl`).
   `STRATA_REPO`/`CODER_REPO` → `brand.get().engine_repo`/`.coder_repo`
   (or keep the `sc_data` constants — brand is the source of truth).
3. **`_phase_launch` OpenCode section** (§7.1), **API-key phase** (§7.2),
   **integrity** (§7.3), **installers** (§7.4). The sandbox/WSL launch
   branches, the sinkhole and the debug-config step stay as they are until
   the C1 extraction.
4. **Self-update**: `util.self_update_code(tag, paths.SCRIPT_PATH)`.
5. **Alias**: `cli.install_alias(shell)`; **help**: `cli.show_help(extra)`.

---

## 7. Feature adoptions (the B-item leftovers)

### 7.1 OpenCode config + launch → `localcode_lib.opencode` (`f5d55e0`)

`_phase_verify_and_config` builds the config dict (`strata-coder.py:1030-1056`)
and `_phase_launch` writes/launches with it. Migration:

```python
config = opencode.build_opencode_config(
    "strata", "Strata (local)", run.model_id, display_name,
    run.port, run.api_key, context_limit,
    permission_block=offline_permission_block() if run.isolation != "none" else None)
```

- Keep Strata's write-if-changed comparison (`:1066-1081`): read the old
  file, compare stripped JSON, then `opencode.write_config_file(OPENCODE_CFG,
  config)` (owner-only protection included).
- Host (non-sandbox) launch: `opencode.launch_opencode(PROJECT_DIR,
  OPENCODE_EXE, OPENCODE_CFG, APP_DIR, rg_exe=RG_EXE, fail_hint=...)`.
  Behavior notes vs today: the library launcher copies `os.environ` (so the
  sinkhole vars set before the call still flow to OpenCode) and never mutates
  the parent env — Strata's `finally` pops of `OPENCODE_*` become unnecessary
  on the host path (keep them if the sandbox paths still set them). The
  `OPENCODE_CONFIG_DIR` pin (the 2026-12-10 503 fix) is in the library.
- The `--standalone debug config` verification step (`:911-934`) is
  Strata-specific diagnostics — keep it in the entry.
- The sandbox/WSL branches (`run_opencode_sandbox`/`run_opencode_wsl`) stay
  until C1 moves `sc_sandbox.py` into the library.

### 7.2 API-key policy → `server.ensure_api_key` (`2c95203`)

`server.ensure_api_key(force=False)` implements the shared core: generate on
first use (records `useApiKey=True` + `createdAt`), honour `useApiKey=False`
(returns None), rotate past the recorded `rotateDays` window, `force` for
`-RotateApiKey`. Strata's `_phase_server` extras stay in the entry: the
first-run `prompt_yes_no` for `useApiKey`/`rotateDays` (`:1096-1117`) and the
"stop the running server so it picks up the new key" restart (`:1138-1144`).
Recommended shape: keep the prompts, then let `ensure_api_key` make the
generate/rotate decision; accept the library's unified messages (they differ
slightly from Strata's current prose). The key keeps going to the server via
`STRATA_API_KEY` env (`:1224-1232`) — that's the adapter's `launch_env` (§8).

### 7.3 Model integrity → `localcode_lib.integrity` (`c2b4035`) — needs a decision

The library module is per-tag: `{tag: {"files": {abspath: {size, mtime[, sha256]}}}}`,
with `record_fingerprints(tag, paths, sha256=False)` and
`verify_fingerprints(tag, paths)` (size+mtime trust only, never hashes).

Strata's `check_model_integrity` (`:574-707`) additionally: hashes every
changed file, **fails the run on a sha256 mismatch**, prunes records of gone
files, and narrates progress (heartbeat every 5 s). Decision (2026-12-10): extend the library — landed as
`integrity.check_sha256(tag, file_paths)`, a faithful port of Strata's
`:638-707` loop (1e-6 mtime trust, 5 s heartbeat, fail-closed sha256 mismatch
via `console.fail`, pruning of gone records, kept existing stale entries,
Strata's exact message wording). The migration step is then a pure call-site
swap.

Format note: Strata's current manifest (`{"files": {...}}`, top level, no tag
key) is **not** read by the library's per-tag reader — the first run after
migration re-hashes once (minutes for a large pack) and rewrites per-tag.
`_model_shard_paths` (`:580-597`) stays in the entry (project shard naming);
it feeds the library call.

### 7.4 Installers → `util.install_ripgrep` / `util.install_opencode` (`1ff2cb3`)

- `_phase_ripgrep_install` / `sc_install.install_ripgrep(release)` (`:74-89`)
  → `util.install_ripgrep(release)` (records `RipgrepVersion`; note the
  Strata version guards the tag with `is_safe_version` first — the library
  records unconditionally, trivial difference). Keep Strata's step/skip
  wording around the call.
- `_phase_opencode_install` (`:1452-1552`) is a hand-rolled installer
  (baseline asset pick, `.old` backup, custom failures).
  `util.install_opencode(baseline=run.spec["avx2"] is False)` does the same
  job via `install_tool_from_release` (atomic `os.replace`, staging cleanup,
  symlink/refuse checks). Decision (2026-12-10): adopt `util.install_opencode`;
  the `.old` backup goes (the replace is atomic; the backup predates the
  shared installer).
- `sc_install`'s generic helpers (`_clean_process_line`,
  `_terminate_process_tree`, `_norm_compare_path`, `_safe_cli_path`) →
  library `util.clean_process_line` / `terminate_process_tree` /
  `norm_compare_path` / `safe_cli_path` (`62c4986`). Call sites: `:186-189`,
  `:296`, `:369-425`, `:441`, `:456`, `:503-510`.

---

## 8. `sc_engine.py` — the StrataAdapter

New module implementing `localcode_lib.engine.EngineAdapter` (the protocol is
documented in that file; `bc_engine.py` is the worked example — same method
order). Mapping from Strata's current code:

| Adapter method | Strata source |
|---|---|
| `engine_repo` / `pinned_version` | `sc_data.STRATA_REPO`; the installed/pinned version from state (`get_strata_version`) |
| `latest_engine_version(util)` | `util.get_latest_release("Niko1221/Strata")` (as `_phase_discover` does today) |
| `model_table()` | `sc_data.VARIANTS` |
| `variant_tag(v)` | `sc_system.variant_tag` |
| `trained_context(v)` | `sc_data.variant_trained_context` / `TRAINED_CONTEXT_BY_FAMILY` |
| `context_choices()` / `kv_choices(v)` / `default_kv(v)` / `default_context()` | `sc_data` tables (the setup menu's ladders; `setup.py`'s `context_options`/`kv_options` are the label layer) |
| `download_model(v, data_dir, console, util)` | the download half of `invoke_model_setup` (`sc_install.py:519`) — Strata's engine setup script does the resumable download; `run.gguf_dir` reuse path (`:1580-1585`) stays entry-side or moves in as a guard |
| `model_present(v, data_dir)` | `sc_system.variant_present` |
| `find_local_model_files(v, data_dir)` | the entry's `_model_shard_paths` |
| `disk_footprint_gb(v)` | `variant["download_gb"]` + extras (today's disk-phase math) |
| `install(version, console, util, paths)` / `discover_install()` | `sc_install.install_strata_code` / `strata_install_dir` / `get_strata_version` / `strata_setup_script` |
| `engine_binaries()` | the engine's exe names (today's presence probes) |
| `write_config(install, answers)` / `config_drift` / `config_valid` / `config_path_targets` | `sc_install.get_setup_args` + `invoke_strata_setup`, `sc_install.test_setup_drift`, `sc_system.test_strata_config` / `get_configured_context` / `resolve_strata_config_exe`, `sc_sandbox.STRATA_CONFIG_PATH_FLAGS` |
| `launch_command(install, config_path, port, host_bind_args, api_key_path)` | the argv `_phase_server` builds (`venv_python(root)` + `strata-<tag>.json` + port; `:1180-1254`) — **not** the key: Strata reads `STRATA_API_KEY` from env, not the CLI (deliberate: keeps it out of process listings, `:1224-1228`) |
| `launch_env(config_path, extra)` | `PYTHONUNBUFFERED=1`, `PYTHONIOENCODING=utf-8`, `STRATA_API_KEY` (pop when none), `STRATA_ALLOWED_HOSTS` in sandbox mode; Windows `CREATE_NO_WINDOW` (not DETACHED — the comment at `:1250-1253` explains why) |
| `health_is_ours(h)` | `h.get("service") == "strata"` |
| `health_ready(h)` | `None` (generic heuristic = `strata_ready`'s logic) |
| `server_process_names()` | `["python.exe", "pythonw.exe", "python3.exe"]` |
| `server_process_matches(cmdline)` | the `_looks_like_strata_server` regex |
| `hardware_gates(spec)` | today's gate checks in the run phases |
| `smart_app_control_hint()` | `sc_system.SMART_APP_CONTROL_HINT` |
| `extra_block_watch_dirs()` | `[strata_components_dir()]` |
| `sandbox_engine_image()` / `sandbox_dockerfile()` / `stage_linux_engine()` / `offline_engine_assets()` | implement on the C1/C2 building blocks (§13/§14): `strata_sandbox_image_tag` + `ensure_strata_sandbox_image` around library `sandbox.ensure_image` with `STRATA_SANDBOX_DOCKERFILE`; `stage_linux_engine` = the engine-staging half of `ensure_linux_strata_engine`; `offline_engine_assets` = `[archive_dir]` as today |

The sandbox/WSL server variants (`start_strata_container_server`,
`start_strata_wsl_server`, relays) stay in `sc_sandbox.py` and the entry —
C1 keeps them project-side by design (§13); the adapter only covers the host
path.

---

## 9. Data and state compatibility

Unchanged by the migration (verify, don't assume):
- `APP_DIR` = `%LOCALAPPDATA%\strata-coder` (brand product name matches today's
  literal) — `api_key`, `api_key_setting.json`, `state.json`, `setup.json`,
  `model_integrity.json`, logs, downloads all stay where they are.
- State keys: `StrataRoot`, `Model`, `DataDir`, `StrataVersion`,
  `OpenCodeVersion`, `RipgrepVersion`, `BasaltVersion`-analogues; setup.json
  `dataDir`/`port`/`isolation`/`strataIsolation` — the library's
  `saved_engine_isolation` reads `engineIsolation` **with fallback to
  `strataIsolation`**, so no state rewrite is needed. Decision (2026-12-10):
  keep `strataIsolation`; the fallback reads it.
- Changed: `UNPACK_DIR` name (§5.1) and the integrity manifest format (§7.3,
  one-time re-hash).

---

## 10. What stays project-local

- `sc_data.py` — the VARIANTS table, `KV_BYTES_PER_WEIGHT`, and the strata-only
  texts: `OFFLINE_RECONSTRUCT_TEXT`, `STRATA_SANDBOX_DOCKERFILE`, the
  `WSL_STRATA_*` scripts. The generic embedded assets moved to the library
  with C1 (§13): `SANDBOX_APT_PACKAGES`, `SANDBOX_DOCKERFILE`, `WSL_RELAY_PY`,
  `WSL_NSPAWN_WRAPPER`, `WSL_LAUNCHER_SH`, `WSL_PROBE_SH`.
- `sc_sandbox.py` — the strata tail only (§13); `sc_offline.py` — the engine
  half of `build_offline_bundle` only (§14).
- Menu/info prose, Strata diagnostics (`test_strata_*`), engine-install
  helpers (`strata_install_dir`, `invoke_strata_setup`, model tuning),
  `_model_shard_paths`, the incident bundle (`write_incident_bundle`).

---

## 11. Suggested order and verification

Each step ends green before the next; commit style as usual (focused,
lowercase, `component: description`; library changes go to the `localcode_lib`
submodule first, then the strata parent with the gitlink bump):

1. Submodule add + Brand + bootstrap + `sc_paths` shim (§3-5.1). *Verify:*
   `python -m py_compile` everything; `scode -CheckOnly` identical output.
2. Mechanical swaps: console, util, cli, server (§5.2-5.5) + adapter
   skeleton `sc_engine.py` (§8). *Verify:* `-CheckOnly`, `-Status` (console),
   setup menu (console), `-Stop` on a scratch server.
3. `status.py` seam (§5.8). *Verify:* `scode -Status` window + `-NoGui`,
   isolated-ports discovery with a sandbox server running.
4. `setup.py` GUI removal (§5.7). *Verify:* setup GUI + console, every info
   popup, alias button, OK→installer handoff.
5. Entry rewiring (§6-7): opencode, key policy, installers, integrity.
   *Verify:* a full `scode` run in a scratch project dir against a scratch
   server (never against the live one); `-RotateApiKey`; OpenCode opens with
   the right provider/model.
6. C1 sandbox rewiring (§13): `sc_sandbox.py` shrinks onto library
   `sandbox`; the strata tail keeps its names. *Verify:* the name-fidelity
   diff (§13.4) plus one isolated docker and one WSL run in a scratch
   project — never while a session is live.
7. C2 offline rewiring (§14): `sc_offline.py` and the setup.py offline GUI
   shrink onto library `offline`/`offline_ui`. *Verify:* `-MakeOffline`
   through the console menu and the GUI window against a scratch dest with
   one small model.
8. Delete the mirrors (`sc_util`, `sc_cli`, `sc_console`, `sc_server`),
   shrink `sc_system`/`sc_install`. *Verify:* the whole checklist above once
   more, plus `git grep` for stray `sc_util|sc_cli|sc_console|sc_server`
   references.
9. README/docs pass.

Safety notes for verification: Strata's server may be running during this
work — prefer `-CheckOnly`/`-NoLaunch`/scratch dirs; do not run anything
that stops containers by fixed name while a session is live (the same rule
basalt's `test_server_plumbing.py` follows).

---

## 12. Decisions (taken 2026-12-10)

1. **Integrity sha256 flow** (§7.3): extend library `integrity` — landed as
   `check_sha256`; Strata's migration step is a call-site swap.
2. **OpenCode installer** (§7.4): adopt `util.install_opencode`; the `.old`
   backup goes.
3. **`UNPACK_DIR`** (§5.1): accept `strata-coder-unpack`; no override.
4. **Brand placement** (§4.1): `BRAND_STRATA` preset in library `brand.py`
   (landed), next to `BRAND_BASALT`.
5. **`engine_org`** (§4.1): `Niko1221` (repo owner; the field is reserved —
   nothing reads it yet).
6. **Isolation state key** (§9): keep `strataIsolation`; the library's
   `saved_engine_isolation` fallback reads it.
7. **C1/C2 land library-side first** (2026-12-10): `sandbox.py`, `offline.py`
   and `offline_ui.py` were extracted from strata's sources with brand-derived
   names (verified name-for-name against `sc_data`); `strata_coder` stays
   untouched until the basalt-side changes are tested. See §13/§14.

---

## 13. C1 — `sc_sandbox.py` → `localcode_lib.sandbox` (library side landed 2026-12-10)

`localcode_lib/sandbox.py` (1445 lines, sectioned: brand-derived names,
sinkhole, container backends, mounts + internal network, sandbox image
lifecycle, relays, `run_opencode_sandbox`, WSL runtime, teardown) carries the
generic half of `sc_sandbox.py`. Strata is untouched; the extraction is
verified by a name-for-name smoke test against `sc_data` (2026-12-10).

### 13.1 Name fidelity (all verified with `BRAND_STRATA`)

Every name is derived from the Brand at import (the paths.py pattern —
configure the brand first). The derivations are NOT uniform: strata's actual
naming mixes product- and engine-key-based names, and the library reproduces
the mix exactly:

| Derived as | Names (strata values) |
|---|---|
| `product` (`strata-coder`) | `SANDBOX_NETWORK` (`strata-coder-sandbox`), `SANDBOX_IMAGE`/`SANDBOX_CONTAINER` (`strata-coder-opencode`), `SANDBOX_HOME_VOLUME` (`...-home`), `SANDBOX_RELAY` (`strata-coder-relay`), `WSL_ROOTFS` (`/var/lib/machines/strata-coder`), `WSL_HOME`, `WSL_RELAY_DIR` (`/run/strata-coder-wsl`), `WSL_RELAY_UNIT` (`strata-coder-wsl-relay`), the nspawn `--machine` |
| `engine_key` (`strata`) | `SANDBOX_HOSTNAME` (`strata-sandbox`), `SANDBOX_CONFIG_DIR` (`/tmp/strata-opencode-config`), `WSL_STAMP_NAME` (`.strata-stamp`), `WSL_SCRIPT_DIR` (`/usr/local/lib/strata-wsl`), the relay script (`strata-wsl-relay.py` inside it), the stale-scratch tuple (`extras.txt`, `strata-extras.txt`) |
| fixed | `SANDBOX_RELAY_IMAGE` (`alpine/socat:latest`), `SANDBOX_RELAY_PORT` (8080), `WSL_SANDBOX_USER`, `WSL_DEBIAN_SUITE`/`WSL_DEBIAN_MIRROR` |

The stamp name and the script dir are fidelity-critical: a renamed stamp makes
the first isolated run rebuild the whole WSL rootfs for nothing; a renamed
script dir orphans the pushed runtime files. `SANDBOX_IMAGE_REVISION = "r2"`
is a library constant now (the recipe is unchanged, so already-built images
stay valid). `WSL_DISTRO_ENV` = `brand.env("WSL_DISTRO")` = `STRATA_WSL_DISTRO`.

Embedded assets moved verbatim: `SANDBOX_APT_PACKAGES`, `SANDBOX_DOCKERFILE`,
`WSL_RELAY_PY`, `WSL_LAUNCHER_SH`, `WSL_PROBE_SH`, `WSL_NSPAWN_WRAPPER`
(templated — `%(machine)s` renders to the product). `OFFLINE_DENY_COMMANDS`
is a library default; `offline_permission_block(deny_commands=...)` takes an
override.

### 13.2 What stays in `sc_sandbox.py` (the strata tail)

- the strata-named stop/discovery functions at the top of the file
  (`stop_strata_servers`, `stop_strata_containers`, `stop_strata_wsl`,
  `isolated_strata_ports`, `_detected_container_port`, `_safe_wsl_distro_args`,
  `_wsl_extract_strata_port`) — they call library building blocks;
- `SANDBOX_RESERVED_MOUNTS` (the library base set + `strata`, `strata-engine`,
  `strata-engine-bin`, `strata-run`) — passed through the `reserved`/
  `reserved_mounts` parameters;
- everything from `strata_sandbox_image_tag` down (`ensure_strata_sandbox_image`,
  `find_linux_strata_engine_dir`, `ensure_linux_strata_engine`,
  `prepare_isolated_strata_config`, `STRATA_CONFIG_PATH_FLAGS`,
  `start_strata_host_relay`, `start_strata_container_server`,
  `ensure_wsl_strata_rootfs`, `wsl_push_strata_runtime_files`,
  `wsl_stop_strata_relay`, `wsl_start_strata_relay`, `start_strata_wsl_server`,
  the path helpers) — engine staging, the isolated-config rewrite and the
  engine-in-isolation servers are project-side by design;
- `STRATA_SANDBOX_DOCKERFILE` and the `WSL_STRATA_*` scripts stay in
  `sc_data.py`.

### 13.3 Seams the tail builds on

`ensure_image(backend, tool, tag, repo, cache_tar, noun, prepare_build,
build_note, reuse_existing=False)` — the whole image lifecycle (inspect →
cached tar → reuse → build → prune); `ensure_sandbox_image` is the
opencode-specific composition of it. `start_relay_container(tool, name,
run_options, socat_args)` — the socat skeleton both relays use.
`container_ready`, `fail_no_container`, `ensure_sandbox_network(tool,
owned_extra=())` — `owned_extra` lets strata add its engine container + host
relay to the "never tear down a running product container" guard. WSL:
`wsl_distro_args`, `wsl_run_script`, `wsl_tail`, `wsl_ready`,
`ensure_wsl_packages`, `ensure_wsl_rootfs`, `wsl_push_runtime_files`,
`wsl_start_relay`/`wsl_stop_relay`/`wsl_relay_active`, `wsl_nspawn_base`,
`wsl_write_extras`. Sessions: `run_opencode_sandbox(isolation, tag, port,
open_code_json, engine_container=None, reserved_mounts=None, hostname=None)`
and `run_opencode_wsl(handle, port, open_code_json, reserved_mounts=None)`.
`extract_port(text, patterns=(...))` for port discovery from unit/container
command lines. Teardown: `cleanup_sandbox_containers`,
`cleanup_stale_scratch(min_age_seconds=120, names=None)`.
`sandbox_config_content(open_code_json, base_url, port, provider_key=None)`
defaults the provider key to `brand.engine_key` — strata's current hardcode.

### 13.4 Migration step and verification

Replace the generic bodies in `sc_sandbox.py` with imports/re-exports from
`localcode_lib.sandbox`; keep the tail. User-visible strings were ported
verbatim (the brand substitutions render the same text for strata — the
literal "scode" in hints is `_BRAND.alias`). Verify non-invasively first: a
scratch script that imports both modules and diffs every constant above (the
smoke-test pattern), then one isolated docker and one WSL run in a scratch
project — never while a session is live (§11 safety notes).

---

## 14. C2 — `sc_offline.py` + the setup GUI → `localcode_lib.offline` / `offline_ui` (library side landed 2026-12-10)

Two new library modules plus one framework change:

- `localcode_lib/offline.py` (569 lines): the helpers (`is_safe_single_name`,
  `sanitize_log_text`, `same_or_under`), release staging (`stage_release_asset`,
  `stage_host_or_download`, `cleanup_staged`), the console menu
  (`prompt_selection(questions, item_keys, found_models, dest_arg=None)`), the
  `-MakeOffline` dispatch (`make_bundle(state, ask, build)` — GUI child when a
  display exists, the selection JSON comes back through `SELECTION_ENV` from
  the window's console child, an unreadable env falls back to the console
  menu), and the build pieces (`ensure_dest` with the overlap guard,
  `copy_chosen_models` + `copy_model_folder` — resume, dangling-symlink
  tolerance, untrusted-path rejection, `pick_container_backend`,
  `export_images`, `check_free_space`, `write_bundle_zip` — `.tar` entries
  STORED, temp name + `os.replace`, `_write_tree` exclusions,
  `write_reconstruct`, `write_readme`).
- `localcode_lib/offline_ui.py` (216 lines): `run_offline_gui(menu,
  found_models, prefill=None)` — a faithful port of strata's bundle window
  (layout, info buttons, Select/Deselect All, dest browse, Return submits
  only from a text field); `apply_offline_selection(result, cli_path=None)` —
  respawns the entry with `-MakeOffline -NoGui [-Dest ...]` in a new console
  window, the selection through `SELECTION_ENV`, GUI-child markers cleaned.
- `setup_ui._spawn_cli_or_report(entry, command, what, env=None)` now
  forwards `env` (strata's offline handoff passes the selection env through
  it; it was dropped before).

Env-name fidelity (verified): `offline.SELECTION_ENV` / `GUI_CHILD_ENV` are
brand-derived → `STRATA_OFFLINE_SELECTION` / `STRATA_OFFLINE_GUI_CHILD`,
exactly `sc_offline.py:20-21`.

### 14.1 Menu contract + dispatch prerequisite

`run_offline_gui` reads from the menu module: `OFFLINE_TITLE`, `OFFLINE_ITEMS`
(ordered `(key, box label, popup title)` rows), `offline_info_text(key)`,
optional `OFFLINE_INTRO`. Strata maps its current `OFFLINE_QUESTIONS`
(`setup.py:366-410`) + `offline_info_text` onto that contract.

The setup.py offline child must load the entry BEFORE calling the GUI —
basalt's `_load_entry()` pattern (`setup.py:409-424`) — because
`apply_offline_selection` falls back to `paths.SCRIPT_PATH`, which the
entry's import sets. Passing `cli_path=CLI_PATH` explicitly works without
the load.

### 14.2 What stays project-side

- `build_offline_bundle(selection)` in `sc_offline.py` — the composition:
  engine staging (the adapter hooks `offline_engine_assets`/
  `stage_linux_engine`/`sandbox_engine_image`), the manifest's engine fields,
  the engine archive, the README lines, and the model discovery that feeds
  `found_models` (`sc_system.find_local_models`).
- `OFFLINE_RECONSTRUCT_TEXT` (`sc_data.py:410+`) — deeply strata-specific,
  passed to `offline.write_reconstruct(dest, text)`.
- The entry's `-MakeOffline`/`-Dest` arg handling → `state["make_offline"]`/
  `state["dest"]` → `offline.make_bundle(state, ask_offline_selection, build)`.

### 14.3 Pre-existing basalt gap (note, do not fix here)

The shared `cli.show_help` promises `-MakeOffline` (cli.py:429) and `-Dest`
(cli.py:439) for every project, but `basalt-coder.py` implements neither —
basalt has no sandbox/offline feature at all. This predates C2 and is not a
regression from it; whether basalt trims its help or grows the feature is a
separate basalt-side decision.
