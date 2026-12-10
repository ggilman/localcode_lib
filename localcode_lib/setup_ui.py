# The setup GUI framework (Tkinter): one window, text and model data injected
# from the project's menu module and EngineAdapter. The console menu in
# localcode_lib.cli asks the same questions; this window is the graphical face
# of the same parameter set.
#
# Flow (mirrors the projects' entry points):
#   - entry -Setup  -> spawn_detached_gui("python setup.py", CHILD_ENV=overrides)
#   - setup.py main -> run_setup_gui(entry, overrides) -> on OK, spawn
#     "python <entry> -Setup -Family ... -NoGui ..." in a new console window
#     (the installer runs there, the GUI process exits)
import ctypes
import json
import os
import shutil
import subprocess
import sys

from localcode_lib import brand as _brand
from localcode_lib import console
from localcode_lib import paths
from localcode_lib import system
from localcode_lib import util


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
    for name in (cli.SESSION_HOLD_ENV, getattr(sys.modules.get("setup", None), "CHILD_ENV", None)):
        if name:
            env.pop(name, None)
    return env


def _spawn_cli_in_terminal(entry, command, env=None):
    """Spawn the entry script in a console/terminal window (the installer
    window: it has its own progress output)."""
    from localcode_lib import cli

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


def _spawn_cli_or_report(entry, command, what):
    try:
        _spawn_cli_in_terminal(entry, command)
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
    data_dir = os.path.abspath(os.path.expanduser(str(result["dataDir"])))
    context = max(0, util.get_int_setting(result.get("context"), 0))
    kv = str(result.get("kv") or "").strip().lower()
    port = util.get_int_setting(result.get("port"), 0)

    command = [
        sys.executable, paths.SCRIPT_PATH, "-Setup",
        "-Family", str(result["family"]),
        "-Model", str(result["model"]),
        "-DataDir", data_dir,
        "-Context", str(context),
        "-Kv", kv,
        "-Port", str(port),
        "-Isolation", str(result.get("isolation") or "none"),
        "-EngineIsolation", str(result.get("engineIsolation") or "none"),
        "-StartOpencode" if result.get("startOpencode", True) else "-NoOpencode",
        "-NoAlias",
        "-NoGui",
    ]

    _spawn_cli_or_report(entry, command, "installer")


def run_setup_gui(entry, menu, overrides=None):
    """Show the setup window; returns the chosen settings dict, or None on
    Cancel. `overrides` carries parameters already given on the command line
    (they pre-fill the form over the saved setup.json values). The alias is
    not part of the result: its button acts the moment it is pressed."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    from localcode_lib import cli

    adapter = entry.ADAPTER
    _enable_dpi_awareness()

    overrides = overrides if isinstance(overrides, dict) else {}
    saved_raw = util.read_json(paths.SETUP_PATH)
    saved = saved_raw if isinstance(saved_raw, dict) else {}

    spec = system.get_system_spec()
    ram_gb = spec.get("ram_gb") or 0
    try:
        vram_mib = system.spec_vram_mib(spec)
    except Exception:
        vram_mib = None

    variants = sorted(adapter.model_table(), key=lambda v: -v.get("quality", 0))
    if not variants:
        raise SystemExit("no model variants are configured")

    # pre-selection: -Family/-Model overrides, else saved, else best this PC runs
    if overrides.get("variant"):
        fam, mod = overrides["variant"]
        selected = next((v for v in variants
                         if v["family"] == fam and str(v["model"]).upper() == str(mod).upper()),
                        None)
    elif saved.get("family") and saved.get("model"):
        selected = next((v for v in variants
                         if v["family"] == saved["family"] and v["model"] == saved["model"]),
                        None)
    else:
        selected = system.pick_best_variant(variants, ram_gb, vram_mib) or variants[0]

    fitting = [v for v in variants
               if ram_gb >= v.get("min_ram_gb", 0) and v.get("speed_tok_s")
               and not (vram_mib and v.get("min_vram_mib") and vram_mib < v["min_vram_mib"])]
    fastest = max(fitting, key=lambda v: v["speed_tok_s"]) if fitting else None

    star = "\u2605"
    fastest_icon = "\u26a1"
    present_icon = "\U0001f4c4"

    default_data_dir = (overrides.get("dataDir") or saved.get("dataDir")
                        or util.default_model_folder(saved))
    default_context = util.get_int_setting(
        overrides.get("context", saved.get("context")), 0)
    default_kv = str(overrides.get("kv") or saved.get("kv") or adapter.default_kv(selected))
    default_port = util.get_int_setting(overrides.get("port", saved.get("port")),
                                        entry.bc_data.DEFAULT_PORT)
    default_isolation = util.saved_isolation(saved) if "isolation" not in overrides \
        else overrides["isolation"]
    default_engine_isolation = util.saved_engine_isolation(saved) if "engineIsolation" not in overrides \
        else overrides["engineIsolation"]
    default_start_opencode = (not overrides["startOpencode"]) if "startOpencode" in overrides \
        else (saved.get("startOpencode") is not False)

    root = tk.Tk()
    root.title("%s setup" % _brand.get().product.replace("-", " ").title())
    root.resizable(False, False)

    body = ttk.Frame(root, padding=14)
    body.grid(sticky="nsew")

    grade_colors = {"green": "#0a7d28", "yellow": "#a06b00", "red": "#c00000"}

    # ------------------------------------------------------------------ variant
    ttk.Label(body, text=menu.QUESTIONS["variant"], font=("Segoe UI", 9, "bold")
              if paths.IS_WINDOWS else None).grid(row=0, column=0, sticky="w")

    list_frame = ttk.Frame(body)
    list_frame.grid(row=1, column=0, columnspan=3, sticky="nsew", pady=(2, 4))

    # a scrollable radio list: Listbox cannot color rows, so each variant is a
    # radiobutton whose text color carries its grade
    canvas = tk.Canvas(list_frame, height=250, highlightthickness=0, width=640)
    scroll = ttk.Scrollbar(list_frame, orient="vertical", command=canvas.yview)
    inner = ttk.Frame(canvas)
    inner_id = canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.configure(yscrollcommand=scroll.set)

    def _sync_scrollregion(_event=None):
        canvas.configure(scrollregion=canvas.bbox("all"))
        canvas.itemconfigure(inner_id, width=canvas.winfo_width())

    inner.bind("<Configure>", _sync_scrollregion)
    canvas.bind("<Configure>", _sync_scrollregion)

    def _on_wheel(event):
        try:
            canvas.yview_scroll(int(-event.delta / 120), "units")
        except Exception:
            pass

    canvas.bind("<MouseWheel>", _on_wheel)

    canvas.pack(side="left", fill="both", expand=True)
    scroll.pack(side="left", fill="y")

    data_dir_default = default_data_dir
    present_cache = {}

    def _present(v):
        key = (v.get("family"), v.get("model"))
        if key not in present_cache:
            try:
                present_cache[key] = adapter.variant_present(v, data_dir_default, saved)
            except Exception:
                present_cache[key] = False
        return present_cache[key]

    labels = []
    for index, v in enumerate(variants):
        grade, _note = system.grade_variant(v, ram_gb, vram_mib)
        label = menu.variant_label(v, grade, v is fastest, star, fastest_icon,
                                   present=_present(v), present_icon=present_icon)
        labels.append((label, grade))

    var_index = tk.IntVar(value=variants.index(selected))

    def _on_pick():
        refresh_kv()

    for index, (label, grade) in enumerate(labels):
        tk.Radiobutton(inner, text=label, variable=var_index, value=index,
                       command=_on_pick, anchor="w", justify="left",
                       wraplength=560, padx=4, pady=1,
                       fg=grade_colors.get(grade, "black")).pack(anchor="w", fill="x")

    def current_variant():
        return variants[var_index.get()]

    def variant_info():
        v = current_variant()
        grade, note = system.grade_variant(v, ram_gb, vram_mib)
        text = menu.variant_info_text(adapter, v, grade, note, ram_gb,
                                      v is selected, v is fastest, variants,
                                      present=_present(v))
        _show_info_popup(root, "Model details", text)

    info_btn = ttk.Button(body, text="\u24d8", width=3, command=variant_info)
    info_btn.grid(row=1, column=3, sticky="ns", padx=(4, 0))

    # ------------------------------------------------------------------ model folder
    ttk.Label(body, text=menu.QUESTIONS["dataDir"]).grid(row=2, column=0, sticky="w", pady=(8, 0))
    dir_row = ttk.Frame(body)
    dir_row.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(2, 4))
    dir_var = tk.StringVar(value=str(default_data_dir))
    ttk.Entry(dir_row, textvariable=dir_var, width=52).pack(side="left", fill="x", expand=True)

    def browse_dir():
        chosen = filedialog.askdirectory(initialdir=dir_var.get() or os.path.expanduser("~"))
        if chosen:
            dir_var.set(chosen)

    ttk.Button(dir_row, text="Browse...", command=browse_dir).pack(side="left", padx=(6, 0))

    # ------------------------------------------------------------------ context / kv / port
    mid = ttk.Frame(body)
    mid.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(8, 0))

    ttk.Label(mid, text=menu.QUESTIONS["context"]).grid(row=0, column=0, sticky="w")
    trained = adapter.trained_context(current_variant())
    context_options = menu.context_options(trained)
    context_var = tk.StringVar()
    context_combo = ttk.Combobox(mid, textvariable=context_var, state="readonly", width=18)
    context_combo["values"] = [o["label"] for o in context_options]
    context_combo.grid(row=1, column=0, sticky="w", padx=(0, 12))

    def _context_default():
        for index, o in enumerate(context_options):
            if o["value"] == default_context:
                return o["label"]
        return context_options[0]["label"]

    context_combo.set(_context_default())

    ttk.Label(mid, text=menu.QUESTIONS["kv"]).grid(row=0, column=1, sticky="w")
    kv_var = tk.StringVar()
    kv_combo = ttk.Combobox(mid, textvariable=kv_var, state="readonly", width=22)

    def refresh_kv(*_args):
        choices = menu.kv_options(adapter, current_variant())
        kv_combo["values"] = [o["label"] for o in choices]
        want = str(overrides.get("kv") or saved.get("kv") or adapter.default_kv(current_variant()))
        label = next((o["label"] for o in choices if o["value"] == want),
                     choices[0]["label"] if choices else "")
        kv_combo.set(label)
        kv_combo._bc_choices = choices

    refresh_kv()
    kv_combo.grid(row=1, column=1, sticky="w", padx=(0, 12))

    ttk.Label(mid, text=menu.QUESTIONS["port"]).grid(row=0, column=2, sticky="w")
    port_var = tk.StringVar(value=str(default_port))
    ttk.Entry(mid, textvariable=port_var, width=8).grid(row=1, column=2, sticky="w")

    def context_info():
        _show_info_popup(root, "Context", menu.context_info_text(adapter.trained_context(current_variant())))

    def kv_info():
        _show_info_popup(root, "KV cache", menu.kv_info_text(adapter, current_variant()))

    info_row = ttk.Frame(body)
    info_row.grid(row=5, column=0, columnspan=4, sticky="w", pady=(2, 0))
    ttk.Button(info_row, text="\u24d8 context", width=12, command=context_info).pack(side="left", padx=(0, 6))
    ttk.Button(info_row, text="\u24d8 KV cache", width=12, command=kv_info).pack(side="left")

    # ------------------------------------------------------------------ isolation columns
    iso_frame = ttk.Frame(body)
    iso_frame.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(10, 0))

    iso_vars = {}
    iso_cols = (("isolation", menu.QUESTIONS["isolation"]),
                ("engineIsolation", menu.QUESTIONS["engineIsolation"]))

    for col, (key, question) in enumerate(iso_cols):
        ttk.Label(iso_frame, text=question).grid(row=0, column=col, sticky="w", padx=(0, 18))
        current = default_isolation if key == "isolation" else default_engine_isolation
        var = tk.StringVar(value=current)
        iso_vars[key] = var
        options = menu.isolation_options() if key == "isolation" else menu.engine_isolation_options()
        for row, option in enumerate(options, 1):
            ttk.Radiobutton(iso_frame, text=option["label"], value=option["value"],
                            variable=var).grid(row=row, column=col, sticky="w")

    def isolation_info_popup(key):
        current = iso_vars[key].get()
        _show_info_popup(root, "Isolation", menu.isolation_info(current))

    ttk.Button(iso_frame, text="\u24d8", width=3,
               command=lambda: isolation_info_popup("isolation")).grid(row=1, column=0, sticky="nw", padx=(6, 0))
    ttk.Button(iso_frame, text="\u24d8", width=3,
               command=lambda: isolation_info_popup("engineIsolation")).grid(row=1, column=1, sticky="nw", padx=(6, 0))

    # ------------------------------------------------------------------ start opencode + alias
    bottom = ttk.Frame(body)
    bottom.grid(row=7, column=0, columnspan=4, sticky="ew", pady=(12, 0))

    start_var = tk.BooleanVar(value=default_start_opencode)
    ttk.Checkbutton(bottom, text=menu.QUESTIONS["startOpencode"],
                    variable=start_var).pack(side="left")
    ttk.Button(bottom, text="\u24d8", width=3,
               command=lambda: _show_info_popup(root, "Start OpenCode",
                                                menu.start_opencode_info_text())).pack(side="left", padx=(6, 0))

    def install_alias_now():
        shell = cli.get_calling_shell()
        ok, reason = cli.install_alias(shell)
        if ok:
            messagebox.showinfo("Shortcut", "The %s shortcut was added to %s.\n"
                                               "Open a new shell window to pick it up."
                                % (_brand.get().alias, shell))
        else:
            messagebox.showwarning("Shortcut", "The shortcut was not added: %s" % reason)

    ttk.Button(bottom, text="Add %s shortcut" % _brand.get().alias,
               command=install_alias_now).pack(side="left", padx=(18, 0))
    ttk.Button(bottom, text="\u24d8", width=3,
               command=lambda: _show_info_popup(root, "The shortcut",
                                                menu.alias_info_text())).pack(side="left", padx=(6, 0))

    # ------------------------------------------------------------------ OK / Cancel
    buttons = ttk.Frame(body)
    buttons.grid(row=8, column=0, columnspan=4, sticky="e", pady=(14, 0))

    result_box = {}

    def on_ok():
        v = current_variant()
        context_value = 0
        for o in context_options:
            if o["label"] == context_var.get():
                context_value = o["value"]
                break
        kv_value = adapter.default_kv(v)
        for o in getattr(kv_combo, "_bc_choices", []):
            if o["label"] == kv_var.get():
                kv_value = o["value"]
                break
        result_box["result"] = {
            "family": v["family"],
            "model": v["model"],
            "dataDir": dir_var.get().strip(),
            "context": context_value,
            "kv": kv_value,
            "port": util.get_int_setting(port_var.get(), entry.bc_data.DEFAULT_PORT),
            "isolation": iso_vars["isolation"].get(),
            "engineIsolation": iso_vars["engineIsolation"].get(),
            "startOpencode": bool(start_var.get()),
        }
        root.destroy()

    def on_cancel():
        result_box["result"] = None
        root.destroy()

    ttk.Button(buttons, text="OK", width=12, command=on_ok).pack(side="right")
    ttk.Button(buttons, text="Cancel", width=12, command=on_cancel).pack(side="right", padx=(0, 8))

    root.protocol("WM_DELETE_WINDOW", on_cancel)
    root.mainloop()

    return result_box.get("result")
