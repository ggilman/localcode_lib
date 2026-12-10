# EngineAdapter: the seam between the shared localcode_lib code and a concrete
# inference engine (Basalt, Strata, ...). A project implements this protocol in
# its own module (bc_engine.py / sc_engine.py) and hands the instance to the
# shared phases (server start, setup, sandbox, offline bundle).
#
# Design rules learned from the strata_coder inventory:
#  - The adapter owns everything that differs per engine: install/discovery,
#    the model table and model download, the engine config file (write/read/
#    drift/sandbox-rewrite), the server launch command, health and readiness
#    semantics, process discovery, hardware gates, and the engine assets the
#    isolation containers and the offline bundle need.
#  - Everything else (downloads, hashing, probing, relays, UI) stays shared.
#  - Configs are opaque per engine: the shared code passes the path around and
#    asks the adapter to interpret/rewrite it; it never assumes a schema.


class EngineAdapter:
    # --- identity ----------------------------------------------------------
    # (brand comes from localcode_lib.brand.configure; the adapter may assume
    #  brand.get() is its own engine's Brand.)

    engine_repo = ""        # GitHub repo of the engine, e.g. "jesdga95/basalt"
    pinned_version = ""     # version installed/pinned on first setup, "v0.7.2"

    def latest_engine_version(self, util):
        """Return the newest release tag string (e.g. "v0.7.3") or None."""
        raise NotImplementedError

    # --- model table -------------------------------------------------------

    def model_table(self):
        """List of variant dicts for the setup UI and grading (project data)."""
        raise NotImplementedError

    def variant_tag(self, variant):
        """Short slug identifying the configured model (config/state naming)."""
        raise NotImplementedError

    def trained_context(self, variant):
        """Context the model was trained on (tokens), for context clashing."""
        raise NotImplementedError

    def context_choices(self):
        """(value, label) ladder offered by the setup menu."""
        raise NotImplementedError

    def kv_choices(self, variant):
        """(value, label) KV-quant choices for this variant; first is default."""
        raise NotImplementedError

    def default_kv(self, variant):
        raise NotImplementedError

    def default_context(self):
        """0 means 'engine default' (the engine picks)."""
        raise NotImplementedError

    def default_port(self):
        """The project's default server port: the setup form and apply_setup
        fall back to it when no port was chosen or the chosen one is invalid."""
        raise NotImplementedError

    # --- model files -------------------------------------------------------

    def download_model(self, variant, data_dir, console, util):
        """Fetch the model pack into data_dir; return the pack path."""
        raise NotImplementedError

    def model_present(self, variant, data_dir):
        """True when the model's files are already on this PC."""
        raise NotImplementedError

    def variant_present(self, variant, data_dir=None, saved=None):
        """True when the model is ready where setup points: the data_dir the
        caller passes plus the saved/last-used folder. Drives the setup menu's
        present markers (cli.prompt_setup_params, setup_ui)."""
        raise NotImplementedError

    def find_local_model_files(self, variant, data_dir):
        """Existing model files for integrity fingerprinting."""
        raise NotImplementedError

    def disk_footprint_gb(self, variant):
        """(download_gb, extra_on_disk_gb) for disk-space checks."""
        raise NotImplementedError

    def engine_settings_reader(self):
        """Optional callable returning the engine's own settings dict (or None):
        Strata's settings.json records its last data_dir, which the shared
        default_model_folder honours as a fallback. Return None when the engine
        has no such file (Basalt)."""
        return None

    # --- engine install ----------------------------------------------------

    def install(self, version, console, util, paths):
        """Install the engine into paths.APP_DIR/<engine>-<version>; return an
        EngineInstall (see below). Idempotent."""
        raise NotImplementedError

    def discover_install(self):
        """Locate an already-installed engine (state.json / conventional dirs);
        return EngineInstall or None."""
        raise NotImplementedError

    def engine_binaries(self):
        """Executable file names the engine ships (presence probe, sandbox,
        offline bundle): e.g. ["basalt", "basalt-bench", ...]."""
        raise NotImplementedError

    # --- engine config -----------------------------------------------------

    def write_config(self, install, answers):
        """Write the engine config for the setup answers; return its path.
        `answers`: dict with data_dir, context, kv, port (project-normalized)."""
        raise NotImplementedError

    def config_drift(self, config_path, answers):
        """True when the written config no longer matches the answers
        (engine-relevant change -> reconfigure)."""
        raise NotImplementedError

    def config_valid(self, config_path):
        """Structural validation of the config (files it references exist)."""
        raise NotImplementedError

    def config_path_targets(self, config_path):
        """Absolute filesystem paths the config references (for sandbox mounts
        and the offline bundle)."""
        raise NotImplementedError

    # --- server ------------------------------------------------------------

    def launch_command(self, install, config_path, port, host_bind_args, api_key_path):
        """argv to start the server (list of str)."""
        raise NotImplementedError

    def launch_env(self, config_path, extra=None):
        """Extra environment for the server process (dict), or {}."""
        raise NotImplementedError

    def health_is_ours(self, health):
        """True when a GET /health payload belongs to this engine (Strata says
        {"service": "strata"}; Basalt's server carries its own marker)."""
        raise NotImplementedError

    def health_ready(self, health):
        """Readiness verdict for a /health payload health_is_ours() accepted:
        True = the server can serve requests now, False = it is still
        loading/booting, None = no opinion (server.engine_ready's generic
        heuristic applies: loaded, or models listed). Optional: engines whose
        health payload speaks the load state implement this instead of
        falling back - e.g. Basalt, whose /v1/models lists every configured
        model whether loaded or not, so a listing says nothing about the
        load."""
        return None

    def server_process_names(self):
        """Windows image names (and POSIX exe basenames) to enumerate when
        hunting the server process, e.g. ["python.exe", "pythonw.exe"] or
        ["basalt.exe"]; on POSIX the list is advisory (all pids are scanned)."""
        raise NotImplementedError

    def server_process_matches(self, cmdline):
        """Process-discovery predicate: is this command line our server?"""
        raise NotImplementedError

    def find_server_processes(self):
        """Override for engines whose server is not a host process (e.g. a
        container): return [{pid, command, port?}] or None to fall back to the
        generic name+predicate enumeration."""
        return None

    def stop_servers(self, port=None):
        """Stop this engine's server(s) for a session - host processes,
        containers, WSL, whatever the engine runs - and return the count
        stopped. port=None means the session's port is unknown (stop all)."""
        raise NotImplementedError

    # --- hardware ----------------------------------------------------------

    def hardware_gates(self, spec):
        """List of (ok, message, hint) tuples checked before install."""
        raise NotImplementedError

    def smart_app_control_hint(self):
        """User-facing hint shown when Smart App Control blocks the engine
        (names the engine's unsigned binary)."""
        raise NotImplementedError

    def extra_block_watch_dirs(self):
        """Extra directories the Smart App Control block scan should watch
        besides APP_DIR (Strata: its components dir; Basalt: none)."""
        return []

    # --- isolation & offline ----------------------------------------------

    def sandbox_engine_image(self):
        """Docker image reference for the isolated engine container, or None
        to build one from sandbox_dockerfile()."""
        raise NotImplementedError

    def sandbox_dockerfile(self):
        """Dockerfile text for the engine image (engine build deps), or None."""
        raise NotImplementedError

    def stage_linux_engine(self, dest_dir, console, util):
        """Fetch/stage the Linux engine build used inside isolation containers
        and WSL; return the staged directory. None when the host platform is
        already the container's."""
        raise NotImplementedError

    def offline_engine_assets(self, install):
        """Paths/dirs the offline bundle must carry for this engine."""
        raise NotImplementedError
