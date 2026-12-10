# The setup GUI: a port of the strata_coder setup window, shared by every
# project through localcode_lib. The layout, the info-button placements and
# the handoff are the strata ones; the model table, the texts and the KV
# choices come from the project (its menu module and EngineAdapter).
#
# The one structural difference from strata's window: Basalt's KV cache
# choices are per model family, so the KV combo rebuilds when the picked
# variant changes (strata's global KV list stays valid across variants).
#
# Flow:
#   - entry -Setup  -> spawn_detached_gui("python setup.py", CHILD_ENV=overrides)
#   - setup.py main -> run_setup_gui(entry, menu, overrides) -> on OK, spawn
#     "python <entry> -Setup -Family ... -NoGui ..." in a new console window
#     (the installer runs there, the GUI process exits)
import ctypes
import os
import shutil
import subprocess
import sys

from localcode_lib import brand as _brand
from localcode_lib import constants
from localcode_lib import paths
from localcode_lib import system
from localcode_lib import util

GUI_GRADE_COLORS = {"green": "#0a7d28", "yellow": "#a06b00", "red": "#c00000"}


def _enable_dpi_awareness():
    if not paths.IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _show_info_popup(parent, title, text, color="black"):
    """Info popup transient to parent; closes any prior info popup first."""
    import tkinter as tk
    from tkinter import ttk

    existing = getattr(parent, "_active_info_popup", None)
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.destroy()
        except tk.TclError:
            pass

    popup = tk.Toplevel(parent)
    popup.title(title)
    popup.resizable(False, False)
    popup.transient(parent)

    ttk.Label(popup, text=text, foreground=color, wraplength=560,
              justify="left").pack(padx=14, pady=(12, 4))
    close_btn = ttk.Button(popup, text="Close", command=popup.destroy)
    close_btn.pack(padx=14, pady=(4, 12))

    popup.bind("<Escape>", lambda _event: popup.destroy)
    popup.bind("<Return>", lambda _event: popup.destroy)

    try:
        parent.update_idletasks()
        popup.geometry("+%d+%d" % (parent.winfo_rootx() + 40, parent.winfo_rooty() + 40))
    except tk.TclError:
        pass

    close_btn.focus_set()
    parent._active_info_popup = popup
    return popup


def _clean_child_env(base_env=None):
    """An environment copy without the GUI child-process markers."""
    from localcode_lib import cli

    env = dict(os.environ if base_env is None else base_env)
    for name in (cli.SESSION_HOLD_ENV,
                 getattr(sys.modules.get("setup"), "CHILD_ENV", None)):
        if name:
            env.pop(name, None)
    return env


def _spawn_cli_in_terminal(entry, command, env=None):
    """Spawn the entry script in a console/terminal window (the installer
    window: it has its own progress output)."""
    options = {"env": _clean_child_env(env)}

    if paths.IS_WINDOWS:
        if ctypes.windll.kernel32.GetConsoleWindow() == 0:
            options["creationflags"] = subprocess.CREATE_NEW_CONSOLE
    else:
        has_tty = False
        try:
            has_tty = bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty())
        except (ValueError, AttributeError, OSError):
            has_tty = False

        if not has_tty:
            for terminal in ("x-terminal-emulator", "xterm"):
                found = shutil.which(terminal)
                if found:
                    command = [found, "-e"] + list(command)
                    break

            options["start_new_session"] = True

    subprocess.Popen(command, **options)


def _spawn_cli_or_report(entry, command, what, env=None):
    try:
        _spawn_cli_in_terminal(entry, command, env=env)
    except Exception as exc:
        try:
            import tkinter as tk
            from tkinter import messagebox
            err_root = tk.Tk()
            err_root.withdraw()
            messagebox.showerror(
                _brand.get().product,
                "could not open the %s window (%s).\n\n"
                "Run it from a terminal instead: python %s" % (what, exc, paths.SCRIPT_PATH))
            err_root.destroy()
        except Exception:
            pass
        raise SystemExit(1)


def apply_setup(entry, result):
    """OK pressed: hand the chosen parameters to the entry's -Setup in a new
    console window (the alias, if any, was already installed by its button)."""
    br = _brand.get()
    data_dir = os.path.abspath(os.path.expanduser(str(result["dataDir"])))
    context = max(0, util.get_int_setting(result.get("context"), 0))
    kv = str(result.get("kv") or "").strip().lower()
    default_port = entry.ADAPTER.default_port()
    port = util.get_int_setting(result.get("port"), default_port)
    if not (constants.PORT_MIN <= port <= constants.PORT_MAX):
        port = default_port

    command = [
        sys.executable, paths.SCRIPT_PATH, "-Setup",
        "-Family", str(result["family"]),
        "-Model", str(result["model"]),
        "-DataDir", data_dir,
        "-Context", str(context),
        "-Kv", kv,
        "-Port", str(port),
        "-Isolation", str(result.get("isolation") or "none"),
        "-%s" % br.engine_isolation_flag, str(result.get("engineIsolation") or "none"),
        "-StartOpencode" if result.get("startOpencode", True) else "-NoOpencode",
        "-NoAlias",
        "-NoGui",
    ]

    _spawn_cli_or_report(entry, command, "installer")


def _coerce_bool(val, default=True):
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "yes", "y", "on"):
            return True
        if low in ("0", "false", "no", "n", "off"):
            return False
    return default


def run_setup_gui(entry, menu, overrides=None):
    """Show the setup window; returns the chosen settings dict, or None on
    Cancel. `overrides` carries parameters already given on the command line
    (they pre-fill the form over the saved setup.json values). The alias is
    not part of the result: its button acts the moment it is pressed."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    from localcode_lib import cli

    br = _brand.get()
    adapter = entry.ADAPTER
    _enable_dpi_awareness()

    overrides = overrides if isinstance(overrides, dict) else {}
    saved_raw = util.read_json(paths.SETUP_PATH)
    saved = saved_raw if isinstance(saved_raw, dict) else {}

    try:
        spec = system.get_system_spec()
        ram_gb = spec.get("ram_gb") or 0
        vram_mib = system.spec_vram_mib(spec)
    except Exception:                                  # a probe that fails just loses the grading
        ram_gb, vram_mib = 0, None

    variants = sorted(adapter.model_table(), key=lambda v: -v.get("quality", 0))
    if not variants:
        raise SystemExit("no model variants are configured")

    # ------------------------------------------------------------------ defaults

    override_data_dir = overrides.get("dataDir")
    default_data_dir = (
        override_data_dir.strip()
        if isinstance(override_data_dir, str) and override_data_dir.strip()
        else util.default_model_folder(saved, adapter.engine_settings_reader())
    )

    raw_context = overrides.get("context")
    if raw_context is None:
        default_context = max(0, util.get_int_setting(saved.get("context"), 0))
    else:
        default_context = max(0, util.get_int_setting(raw_context, 0))

    default_port = adapter.default_port()
    raw_port = overrides.get("port")
    if raw_port is not None:
        candidate = util.get_int_setting(raw_port, 0)
        if constants.PORT_MIN <= candidate <= constants.PORT_MAX:
            default_port = candidate
    else:
        saved_port = util.get_int_setting(saved.get("port"), 0)
        if constants.PORT_MIN <= saved_port <= constants.PORT_MAX:
            default_port = saved_port

    valid_isolations = tuple(r["value"] for r in menu.isolation_rows_here())
    default_isolation = util.saved_isolation(saved)
    if "isolation" in overrides and isinstance(overrides["isolation"], str):
        default_isolation = overrides["isolation"].strip().lower()
    if default_isolation not in valid_isolations:
        default_isolation = "none"

    valid_engine_isolations = tuple(r["value"] for r in menu.isolation_rows_here()
                                    if r.get("allow_engine"))
    default_engine_isolation = util.saved_engine_isolation(saved)
    if "engineIsolation" in overrides and isinstance(overrides["engineIsolation"], str):
        default_engine_isolation = overrides["engineIsolation"].strip().lower()
    if default_engine_isolation not in valid_engine_isolations:
        default_engine_isolation = "none"

    raw_start_opencode = overrides.get("startOpencode")
    if raw_start_opencode is None:
        raw_start_opencode = saved.get("startOpencode")
    default_start_opencode = _coerce_bool(raw_start_opencode, True)

    variant_override = overrides.get("variant")
    if isinstance(variant_override, (list, tuple)) and len(variant_override) == 2:
        family = str(variant_override[0] or "")
        model = str(variant_override[1] or "")
    else:
        family, model = ("", "")

    default_variant = system.pick_variant_default(family, model, saved, ram_gb, vram_mib) \
        or system.pick_best_variant(variants, ram_gb, vram_mib) or variants[0]

    # the context ladder: 0 = the engine's default, then the project's
    # choices. The menu may carry the ladder itself (a list of token values,
    # 0 optional); without it the entry's data module supplies one (the
    # basalt layout: (tokens, label) tuples, whose labels this does not use).
    ladder = getattr(menu, "CONTEXT_CHOICES", None)
    if ladder is None:
        ladder = [tokens for tokens, _label in entry.bc_data.CONTEXT_CHOICES]
    ladder = list(ladder)
    if not ladder or ladder[0] != 0:
        ladder.insert(0, 0)

    context_values = {}
    context_labels = []
    context_tokens = []

    for tokens in ladder:
        label = menu.context_label(tokens)
        context_values[label] = tokens
        context_labels.append(label)
        context_tokens.append(tokens)

    if default_context not in context_values.values():
        label = "%d (saved custom value)" % default_context
        context_values[label] = default_context
        context_labels.insert(0, label)
        context_tokens.insert(0, default_context)

    default_context_label = next(
        (l for l in context_labels if context_values[l] == default_context), context_labels[0])

    variant_rows = variants
    best_variant = system.pick_best_variant(variant_rows, ram_gb, vram_mib)
    grades = {i: system.grade_variant(v, ram_gb, vram_mib) for i, v in enumerate(variant_rows)}
    default_index = next((i for i, v in enumerate(variant_rows) if v is default_variant), 0)

    fitting = [v for v in variant_rows
               if ram_gb >= v.get("min_ram_gb", 0) and v.get("speed_tok_s")
               and not (vram_mib and v.get("min_vram_mib") and vram_mib < v["min_vram_mib"])]
    fastest_variant = max(fitting, key=lambda v: v["speed_tok_s"]) if fitting else None

    alias_shells = ("auto", "cmd", "powershell") if paths.IS_WINDOWS else ("auto", "bash", "zsh")
    shell_names = {"cmd": "Command Prompt", "powershell": "PowerShell",
                   "bash": "Bash", "zsh": "zsh"}

    # ------------------------------------------------------------------ window

    root = tk.Tk()
    root.title("%s setup - %s" % (br.product.replace("-", " ").title(),
                                  "Windows" if paths.IS_WINDOWS else "Linux"))

    body = ttk.Frame(root, padding=12)
    body.grid(sticky="nsew")

    fits_any = ram_gb >= min(v.get("min_ram_gb", 0) for v in variants)
    info_text = "This PC has %s GB RAM." % ram_gb

    if best_variant:
        info_text += "  Best it can run: %s%s." % (
            menu.short_name(best_variant),
            " (~%d tok/s)" % best_variant["speed_tok_s"]
            if best_variant.get("speed_tok_s") else "")

    if not fits_any:
        info_text += "  WARNING: not enough RAM for any variant - setup will refuse to install."

    ttk.Label(body, text=info_text,
              foreground="red" if not fits_any
              else GUI_GRADE_COLORS["green"] if best_variant else "black"
              ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))

    def add_label(text, line):
        ttk.Label(body, text=text).grid(row=line, column=0, sticky="w", padx=(0, 8), pady=3)

    add_label("Model variant:", 1)

    variant_frame = ttk.Frame(body)
    variant_frame.grid(row=1, column=1, columnspan=2, sticky="w")

    variant_list = tk.Listbox(variant_frame, width=86, height=min(len(variant_rows), 10),
                              activestyle="dotbox", exportselection=False)
    variant_scroll = ttk.Scrollbar(variant_frame, orient="vertical", command=variant_list.yview)
    variant_list.configure(yscrollcommand=variant_scroll.set)
    variant_list.pack(side="left", fill="both")
    variant_scroll.pack(side="left", fill="y")

    data_dir_var = tk.StringVar(value=default_data_dir)
    present_map = {}

    def refresh_variants(*_args):
        raw_dir = data_dir_var.get().strip()
        cur_dir = os.path.normpath(os.path.expanduser(raw_dir)) if raw_dir else default_data_dir
        selection = variant_list.curselection()
        picked_idx = selection[0] if selection else default_index
        yview = variant_list.yview()
        variant_list.delete(0, tk.END)

        for index, v in enumerate(variant_rows):
            grade, _note = grades[index]
            try:
                is_present = adapter.variant_present(v, cur_dir, saved)
            except Exception:
                is_present = False
            present_map[index] = is_present
            variant_list.insert(
                tk.END,
                menu.variant_label(v, grade, v is fastest_variant, present=is_present))
            variant_list.itemconfig(index, foreground=GUI_GRADE_COLORS.get(grade, "black"))

        if variant_rows:
            variant_list.selection_set(min(max(0, picked_idx), len(variant_rows) - 1))
        if yview:
            variant_list.yview_moveto(yview[0])

    refresh_variants()
    variant_list.see(default_index)

    ttk.Label(body, text="\n".join(menu.grade_legend()), foreground="#666666",
              justify="left").grid(row=2, column=1, columnspan=3, sticky="w", pady=(2, 4))

    def selected_index():
        selection = variant_list.curselection()

        if not selection:
            variant_list.selection_set(default_index)
            selection = variant_list.curselection()

        return selection[0] if selection else 0

    def info_popup(title, text, color="black"):
        return _show_info_popup(root, title, text, color)

    def show_variant_info():
        index = selected_index()
        v = variant_rows[index]
        grade, note = grades[index]

        info_popup(menu.short_name(v),
                   menu.variant_info_text(adapter, v, grade, note, ram_gb,
                                          v is best_variant, v is fastest_variant,
                                          variant_rows, present=present_map.get(index, False)),
                   GUI_GRADE_COLORS.get(grade, "black"))

    ttk.Button(body, text="\u24d8", width=4, command=show_variant_info).grid(
        row=1, column=3, sticky="nw", padx=(6, 0))

    add_label("Model folder:", 3)
    data_dir_entry = ttk.Entry(body, textvariable=data_dir_var, width=72)
    data_dir_entry.grid(row=3, column=1, sticky="w")
    data_dir_entry.bind("<FocusOut>", refresh_variants)

    def browse():
        raw_cur = data_dir_var.get().strip()
        init_dir = os.path.expanduser(raw_cur) if raw_cur else os.path.expanduser("~")
        picked = filedialog.askdirectory(title="Model folder", initialdir=init_dir)
        if picked:
            data_dir_var.set(os.path.abspath(os.path.expanduser(picked)))
            refresh_variants()

    ttk.Button(body, text="Browse...", width=10, command=browse).grid(row=3, column=2,
                                                                      sticky="w", padx=(6, 0))

    add_label("Context:", 4)
    context_var = tk.StringVar(value=default_context_label)
    context_row = ttk.Frame(body)
    context_row.grid(row=4, column=1, sticky="w")
    context_combo = ttk.Combobox(context_row, textvariable=context_var,
                                 values=context_labels, state="readonly", width=34)
    context_combo.pack(side="left")

    def selected_trained_context():
        """the trained context of the currently picked variant (per-model)."""
        try:
            return adapter.trained_context(variant_rows[selected_index()])
        except Exception:
            return 0

    def update_context_labels(*_args):
        """the '(past trained, YaRN)' notes depend on the picked variant's model."""
        trained = selected_trained_context()
        new_labels = []

        for index, tokens in enumerate(context_tokens):
            if "(saved custom value)" in context_labels[index]:
                new_labels.append(context_labels[index])
            else:
                new_labels.append(menu.context_label(tokens, trained))

        if new_labels == context_labels:
            return

        current = context_var.get()
        context_combo.configure(values=new_labels)

        if current in context_labels:
            context_var.set(new_labels[context_labels.index(current)])

        context_labels[:] = new_labels

        # keep the label -> token map in sync, or on_ok() no longer finds the
        # changed labels (e.g. the YaRN suffix drops when a bigger-context
        # variant is picked) and OK rejects a perfectly good pick
        context_values.clear()
        context_values.update(dict(zip(context_labels, context_tokens)))

    ttk.Button(context_row, text="\u24d8", width=4,
               command=lambda: info_popup("Context size",
                                          menu.context_info_text(selected_trained_context()))).pack(
        side="left", padx=(6, 0))

    variant_list.bind("<<ListboxSelect>>", update_context_labels)
    update_context_labels()

    # ------------------------------------------------------------------ KV (per selected variant)

    add_label("KV cache:", 5)
    kv_var = tk.StringVar()
    kv_row = ttk.Frame(body)
    kv_row.grid(row=5, column=1, sticky="w")
    kv_combo = ttk.Combobox(kv_row, textvariable=kv_var, state="readonly", width=34)
    kv_combo.pack(side="left")

    kv_state = {"values": {}, "labels": []}

    def refresh_kv(*_args):
        """Basalt's KV choices are per model family: rebuild the combo for the
        picked variant and keep the pick when it stays valid."""
        variant = variant_rows[selected_index()]
        choices = menu.kv_options(adapter, variant)
        values = {}
        labels = []
        for option in choices:
            values[option["label"]] = option["value"]
            labels.append(option["label"])

        current_value = kv_state["values"].get(kv_var.get())
        if current_value is None:
            current_value = str(saved.get("kv") or adapter.default_kv(variant))

        if current_value not in values.values():
            current_value = adapter.default_kv(variant)

        kv_state["values"] = values
        kv_state["labels"] = labels
        kv_combo.configure(values=labels)
        kv_var.set(next((l for l, v in values.items() if v == current_value),
                        labels[0] if labels else ""))

    refresh_kv()
    variant_list.bind("<<ListboxSelect>>", refresh_kv)

    ttk.Button(kv_row, text="\u24d8", width=4,
               command=lambda: info_popup("KV cache",
                                          menu.kv_info_text(adapter,
                                                            variant_rows[selected_index()]))
               ).pack(side="left", padx=(6, 0))

    add_label("Server port:", 6)
    port_var = tk.StringVar(value=str(default_port))
    port_row = ttk.Frame(body)
    port_row.grid(row=6, column=1, sticky="w")
    ttk.Entry(port_row, textvariable=port_var, width=10).pack(side="left")
    ttk.Label(port_row, foreground="#777777",
              text="default %d" % entry.bc_data.DEFAULT_PORT).pack(side="left", padx=(8, 0))

    add_label("Start OpenCode:", 7)
    start_opencode_var = tk.StringVar(value="1" if default_start_opencode else "0")
    start_opencode_cb = ttk.Checkbutton(
        body, text="Start OpenCode (on by default)",
        variable=start_opencode_var, onvalue="1", offvalue="0")
    start_opencode_cb.grid(row=7, column=1, sticky="w")
    ttk.Button(body, text="\u24d8", width=4,
               command=lambda: info_popup("Start OpenCode",
                                          menu.start_opencode_info_text())).grid(
        row=7, column=2, sticky="w", padx=(6, 0))

    # ------------------------------------------------------------------ isolation columns

    add_label("Isolation:", 8)
    isolation_var = tk.StringVar(value=default_isolation if default_start_opencode else "none")
    engine_isolation_var = tk.StringVar(value=default_engine_isolation)
    last_opencode_isolation = [default_isolation if default_isolation != "none" else "none"]

    iso_frame = ttk.Frame(body)
    iso_frame.grid(row=8, column=1, columnspan=2, rowspan=5, sticky="w", pady=(2, 2))

    oc_header = ttk.Label(iso_frame, text="OpenCode", font=("TkDefaultFont", 9, "bold"))
    oc_header.grid(row=0, column=0, sticky="w", padx=(0, 28), pady=(0, 2))
    engine_header = ttk.Label(iso_frame, text="%s Server" % br.engine_display,
                              font=("TkDefaultFont", 9, "bold"))
    engine_header.grid(row=0, column=1, sticky="w", padx=(0, 14), pady=(0, 2))

    isolation_rows = [(r["value"], r["gui"], r.get("allow_engine", True))
                      for r in menu.isolation_rows_here()]

    opencode_radios = []
    engine_radios = []

    def on_opencode_iso_select():
        if start_opencode_var.get() != "0":
            last_opencode_isolation[0] = isolation_var.get()

    for offset, (value, label, allow_engine) in enumerate(isolation_rows, start=1):
        oc_radio = ttk.Radiobutton(
            iso_frame, text=label, variable=isolation_var, value=value,
            command=on_opencode_iso_select)
        oc_radio.grid(row=offset, column=0, sticky="w", padx=(0, 28), pady=1)
        opencode_radios.append(oc_radio)

        if allow_engine:
            st_radio = ttk.Radiobutton(
                iso_frame, text=label, variable=engine_isolation_var, value=value)
            st_radio.grid(row=offset, column=1, sticky="w", padx=(0, 14), pady=1)
            engine_radios.append(st_radio)
        else:
            ttk.Label(iso_frame, text="\u2014 (OpenCode only)",
                      foreground="#777777").grid(row=offset, column=1, sticky="w",
                                                 padx=(0, 14), pady=1)

        ttk.Button(iso_frame, text="\u24d8", width=4,
                   command=lambda which=value, lbl=label: info_popup(
                       lbl, menu.isolation_info(which))).grid(
            row=offset, column=2, sticky="w", padx=(6, 0), pady=1)

    def sync_opencode_isolation_state(*_args):
        enabled = start_opencode_var.get() != "0"
        if enabled:
            for rb in opencode_radios:
                rb.configure(state="normal")
            if isolation_var.get() == "none" and last_opencode_isolation[0] != "none":
                isolation_var.set(last_opencode_isolation[0])
            oc_header.configure(text="OpenCode", foreground="")
        else:
            if isolation_var.get() != "none":
                last_opencode_isolation[0] = isolation_var.get()
            isolation_var.set("none")
            for rb in opencode_radios:
                rb.configure(state="disabled")
            oc_header.configure(text="OpenCode (off)", foreground="#777777")

    start_opencode_cb.configure(command=sync_opencode_isolation_state)
    sync_opencode_isolation_state()

    # ------------------------------------------------------------------ alias

    add_label("%s shortcut:" % br.alias, 13)
    shell_var = tk.StringVar(value="auto")
    ttk.Combobox(body, textvariable=shell_var, values=alias_shells,
                 state="readonly", width=12).grid(row=13, column=1, sticky="w")

    alias_status = ttk.Label(body, text="", foreground="#666666", wraplength=240, justify="left")
    alias_status.grid(row=14, column=1, sticky="w", padx=(12, 0))

    alias_btn = None

    def do_alias():
        # shell detection can take tens of seconds (a chain of PowerShell
        # probes); show a busy state so the button does not look dead
        auto_detect = shell_var.get() == "auto"

        if alias_btn is not None:
            alias_btn.configure(state="disabled")

        alias_status.configure(
            foreground="#666666",
            text="detecting the shell..." if auto_detect else "adding the shortcut...")
        root.update_idletasks()

        try:
            shell = cli.get_calling_shell() if auto_detect else shell_var.get()
            alias_ok, alias_reason = cli.install_alias(shell)
        except Exception as exc:
            detail = str(exc).strip()
            msg = "could not add the %s shortcut" % br.alias

            if detail and detail != "1":
                msg += " (%s)" % detail

            alias_status.configure(foreground="red", text=msg)
            return
        finally:
            if alias_btn is not None:
                alias_btn.configure(state="normal")

        if not alias_ok:
            alias_status.configure(
                foreground="red",
                text="the %s shortcut was not added: %s"
                     % (br.alias, alias_reason or "unknown reason"))
            return

        alias_status.configure(
            foreground="green",
            text="%s shortcut added to %s - open a new shell window to use it"
                 % (br.alias, shell_names.get(shell, shell)))

    alias_row = ttk.Frame(body)
    alias_row.grid(row=14, column=0, sticky="w")
    alias_btn = ttk.Button(alias_row, text="Set Alias", width=10, command=do_alias)
    alias_btn.pack(side="left")
    ttk.Button(alias_row, text="\u24d8", width=4,
               command=lambda: info_popup("The %s shortcut" % br.alias,
                                          menu.alias_info_text())).pack(
        side="left", padx=(6, 0))

    # ------------------------------------------------------------------ OK / Cancel

    outcome = {}

    def on_ok():
        selection = variant_list.curselection()

        if not selection:
            messagebox.showerror("%s setup" % br.product.title(), "Pick a model variant.")
            return

        variant = variant_rows[selection[0]]

        data_dir, folder_error = cli.validate_folder(data_dir_var.get())

        if folder_error:
            messagebox.showerror("%s setup" % br.product.title(), folder_error)
            return

        # a folder that runs out of space mid-download fails after the wait;
        # compare against the chosen variant's own download size here instead
        needed_gb = variant.get("download_gb")

        if needed_gb:
            free_gb = system.get_free_gb(data_dir)

            if free_gb is not None and free_gb < needed_gb:
                proceed = messagebox.askyesno(
                    "%s setup" % br.product.title(),
                    "Only %s GB are free at %s, but %s needs about %s GB.\n"
                    "The download would fail partway through.\n\n"
                    "Choose another folder or free space (No), or continue anyway (Yes)?"
                    % (int(free_gb), data_dir, variant.get("title") or variant["model"],
                       int(needed_gb)))

                if not proceed:
                    return

        context = context_values.get(context_var.get())

        if context is None:
            messagebox.showerror("%s setup" % br.product.title(), "Pick a context size.")
            return

        kv = kv_state["values"].get(kv_var.get())

        if kv is None:
            messagebox.showerror("%s setup" % br.product.title(),
                                 "Pick a KV cache quantization.")
            return

        port_text = port_var.get().strip()

        if (not port_text.isascii() or not port_text.isdecimal()
                or not constants.PORT_MIN <= int(port_text) <= constants.PORT_MAX):
            messagebox.showerror("%s setup" % br.product.title(),
                                 "Port must be a number from %d through %d."
                                 % (constants.PORT_MIN, constants.PORT_MAX))
            return

        start_oc = start_opencode_var.get() != "0"
        outcome["result"] = {
            "family": variant["family"],
            "model": variant["model"],
            "dataDir": data_dir,
            "context": context,
            "kv": kv,
            "port": int(port_text),
            # with Start OpenCode off the isolation choice is ignored at run time,
            # so the remembered choice is persisted instead of "none" - re-enabling
            # OpenCode later must not silently drop the Docker/WSL selection
            "isolation": isolation_var.get() if start_oc else last_opencode_isolation[0],
            "engineIsolation": engine_isolation_var.get(),
            "startOpencode": start_oc,
        }

        root.destroy()

    variant_list.bind("<Double-Button-1>", lambda _event: on_ok())

    def _return_submits(_event):
        # a root-level Return binding fires for any focused widget that does not
        # consume the key (a focused Browse button, a combobox); only a text
        # field pressing Enter should submit the form
        if isinstance(root.focus_get(), tk.Entry):
            on_ok()

    root.bind("<Return>", _return_submits)
    root.bind("<Escape>", lambda _event: root.destroy())

    buttons = ttk.Frame(body)
    buttons.grid(row=16, column=0, columnspan=4, sticky="e", pady=(14, 0))
    ttk.Button(buttons, text="Cancel", command=root.destroy).pack(side="right", padx=(8, 0))
    ttk.Button(buttons, text="OK", command=on_ok).pack(side="right")

    root.resizable(False, False)
    root.mainloop()

    return outcome.get("result")
