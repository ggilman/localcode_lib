# The offline bundle window: a port of the strata_coder setup.py bundle GUI,
# shared by every project through localcode_lib. The layout, the info buttons
# and the handoff are the strata ones; the window title, the item rows and the
# info texts come from the project's menu module, and the found-model list is
# discovered by the caller (the project's model discovery is its own).
#
# Flow:
#   - entry -MakeOffline -> offline.make_bundle spawns "python setup.py" with
#     GUI_CHILD_ENV={"prefill": ...}
#   - setup.py main -> run_offline_gui(menu, found_models, prefill) -> on OK,
#     apply_offline_selection spawns "python <entry> -MakeOffline -NoGui
#     [-Dest ...]" in a new console window carrying the selection through
#     offline.SELECTION_ENV (the installer runs there, the GUI process exits)
import json
import os
import sys

from localcode_lib import cli
from localcode_lib import offline
from localcode_lib import paths
from localcode_lib import setup_ui
from localcode_lib import util


def run_offline_gui(menu, found_models, prefill=None):
    """The offline bundle window: check boxes for the packable pieces and every
    model folder found on this PC, all checked by default - plus the output
    folder. The menu module provides OFFLINE_TITLE, OFFLINE_ITEMS (ordered
    (key, box label, popup title) rows), offline_info_text(key), and may
    override OFFLINE_INTRO. Returns the selection dict, or None when the
    window is closed without pressing OK."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    setup_ui._enable_dpi_awareness()

    prefill = prefill if isinstance(prefill, dict) else {}
    prefill_items = prefill.get("items") if isinstance(prefill.get("items"), dict) else {}
    prefill_models = prefill.get("models") if isinstance(prefill.get("models"), dict) else {}

    prefill_dest = prefill.get("dest")
    default_dest = (
        prefill_dest.strip()
        if isinstance(prefill_dest, str) and prefill_dest.strip()
        else util.default_bundle_folder()
    )

    title = getattr(menu, "OFFLINE_TITLE", None) or "%s offline bundle" % offline._BRAND.engine_display

    root = tk.Tk()
    root.title(title)

    body = ttk.Frame(root, padding=12)
    body.grid(sticky="nsew")

    intro = getattr(menu, "OFFLINE_INTRO", None) or (
        "Checked items go into the bundle: copied from this PC, or downloaded if they are "
        "not here. Models stay loose beside the zip because they are too big; the models "
        "folder is kept even when empty, so GGUFs copied off by hand have a home. ")
    intro = intro + ("%d model folder(s) found on this PC." % len(found_models)
                     if found_models else "No model folders found on this PC.")

    ttk.Label(body, text=intro, wraplength=580, justify="left").grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

    def info_popup(info_key, popup_title):
        return setup_ui._show_info_popup(root, popup_title, menu.offline_info_text(info_key))

    def check_row(line, box_text, var, popup_title, info_key, on_change=None):
        cb = ttk.Checkbutton(body, text=box_text, variable=var, onvalue="1", offvalue="0",
                             command=on_change)
        cb.grid(row=line, column=1, sticky="w")
        ttk.Button(body, text="\u24d8", width=4,
                   command=lambda which=info_key, what=popup_title: info_popup(which, what)).grid(
            row=line, column=2, sticky="w", padx=(6, 0))

    item_vars = {}

    for offset, (key, box_text, popup_title) in enumerate(menu.OFFLINE_ITEMS):
        initial_checked = prefill_items.get(key, True)
        var = tk.StringVar(value="1" if initial_checked else "0")
        item_vars[key] = var
        check_row(1 + offset, box_text, var, popup_title, key)

    model_vars = []
    model_summary_var = tk.StringVar(value="")

    def update_model_summary(*_args):
        if not found_models:
            return

        selected_count = 0
        selected_gb = 0.0

        for (_name, _path, gb), var in zip(found_models, model_vars):
            if var.get() != "0":
                selected_count += 1
                selected_gb += gb

        model_summary_var.set("Selected models: %d of %d (%.1f GB to copy)"
                              % (selected_count, len(found_models), selected_gb))

    first_model_line = 1 + len(item_vars)

    for offset, (name, _path, gb) in enumerate(found_models):
        model_pref = prefill_models.get(name)

        if isinstance(model_pref, dict):
            initial_model_checked = model_pref.get("include", True)
        elif model_pref is not None:
            initial_model_checked = bool(model_pref)
        else:
            initial_model_checked = True

        var = tk.StringVar(value="1" if initial_model_checked else "0")
        model_vars.append(var)
        check_row(first_model_line + offset, "%s (%.1f GB) (checked = copy it)" % (name, gb),
                  var, "Model %s" % name, "model", on_change=update_model_summary)

    next_line = first_model_line + len(found_models)

    if found_models:
        update_model_summary()
        summary_row = ttk.Frame(body)
        summary_row.grid(row=next_line, column=1, columnspan=2, sticky="w", pady=(4, 4))
        ttk.Label(summary_row, textvariable=model_summary_var, foreground="#666666").pack(
            side="left", padx=(0, 10))

        def set_all_models(val):
            for var in model_vars:
                var.set(val)
            update_model_summary()

        ttk.Button(summary_row, text="Select All", width=10,
                   command=lambda: set_all_models("1")).pack(side="left", padx=(0, 4))
        ttk.Button(summary_row, text="Deselect All", width=11,
                   command=lambda: set_all_models("0")).pack(side="left")
        next_line += 1

    dest_line = next_line
    ttk.Label(body, text="Save bundle to:").grid(row=dest_line, column=0, sticky="w",
                                                 padx=(0, 8), pady=3)
    dest_var = tk.StringVar(value=default_dest)
    ttk.Entry(body, textvariable=dest_var, width=72).grid(row=dest_line, column=1, sticky="w")

    def browse():
        raw_cur = dest_var.get().strip()
        init_dir = os.path.expanduser(raw_cur) if raw_cur else os.path.expanduser("~")
        picked = filedialog.askdirectory(title="Bundle folder", initialdir=init_dir)

        if picked:
            dest_var.set(os.path.abspath(os.path.expanduser(picked)))

    ttk.Button(body, text="Browse...", width=10, command=browse).grid(
        row=dest_line, column=2, sticky="w", padx=(6, 0))

    outcome = {}

    def on_ok():
        dest, dest_error = cli.validate_folder(dest_var.get())

        if dest_error:
            messagebox.showerror(title, dest_error)
            return

        outcome["result"] = {
            "dest": dest,
            "items": {key: var.get() != "0" for key, var in item_vars.items()},
            "models": {name: {"path": path, "include": var.get() != "0"}
                       for (name, path, gb), var in zip(found_models, model_vars)},
        }

        root.destroy()

    def _return_submits(_event):
        # a root-level Return binding fires for any focused widget that does not
        # consume the key (a focused Browse button, a combobox); only a text
        # field pressing Enter should submit the form
        if isinstance(root.focus_get(), tk.Entry):
            on_ok()

    root.bind("<Return>", _return_submits)
    root.bind("<Escape>", lambda _event: root.destroy())

    buttons = ttk.Frame(body)
    buttons.grid(row=dest_line + 1, column=0, columnspan=3, sticky="e", pady=(14, 0))
    ttk.Button(buttons, text="Cancel", command=root.destroy).pack(side="right", padx=(8, 0))
    ttk.Button(buttons, text="OK", command=on_ok).pack(side="right")

    root.resizable(False, False)
    root.mainloop()

    return outcome.get("result")


def apply_offline_selection(result, cli_path=None):
    """OK pressed: hand the chosen pieces to the entry's -MakeOffline in a new
    console window (the bundle build has its own progress output). The
    selection travels through SELECTION_ENV; the GUI child markers are cleaned
    so the child never re-spawns a window."""
    command = [sys.executable, cli_path or paths.SCRIPT_PATH, "-MakeOffline", "-NoGui"]

    raw_dest = result.get("dest")
    dest = os.path.abspath(os.path.expanduser(str(raw_dest))) if raw_dest else ""
    if dest:
        command += ["-Dest", dest]

    env = setup_ui._clean_child_env()
    env.pop(offline.GUI_CHILD_ENV, None)
    env[offline.SELECTION_ENV] = json.dumps({
        "dest": dest,
        "items": result.get("items") or {},
        "models": result.get("models") or {},
    })

    setup_ui._spawn_cli_or_report(None, command, "bundle build", env=env)
