# machine probing (CPU/RAM/disk/GPU), model variant policy, and the parts of
# installation discovery that are engine-agnostic. Engine-specific discovery
# (install roots, model files, config validation) lives in the project's
# EngineAdapter.

import ctypes
import io
import math
import os
import re
import shutil
import struct
import subprocess
import sys

from localcode_lib import brand as _brand
from localcode_lib import constants
from localcode_lib import context
from localcode_lib import console
from localcode_lib import paths
from localcode_lib import util

if sys.platform == "win32":
    import winreg


def spec_vram_mib(spec):
    """The biggest card's MB in a get_system_spec spec, None when the probe found none."""
    if not isinstance(spec, dict):
        return None
    gpu = spec.get("gpu")
    return gpu.get("vram_mib") if isinstance(gpu, dict) else None


def grade_variant(variant, ram_gb, vram_mib=None):
    """('green' | 'yellow' | 'red', the reason) for this PC's RAM (and card, when given):
    green runs at full speed, yellow runs with a cost, red will not run."""
    ram_gb = float(ram_gb or 0)
    min_ram_gb = float(variant.get("min_ram_gb") or 0)

    if ram_gb < min_ram_gb:
        return "red", "not enough RAM on this PC"

    if variant.get("experimental"):
        return "yellow", "experimental"

    if variant.get("budget") and ram_gb < constants.SSD_BUDGET_RAM_GB:
        return "yellow", "part of the experts are read from the SSD (slower)"

    min_vram_mib = variant.get("min_vram_mib")
    if vram_mib and min_vram_mib and vram_mib < min_vram_mib:
        return "yellow", ("the card's %d GB is below this build's %d GB: part of the model is "
                          "streamed from RAM (slower)"
                          % (int(vram_mib // 1024), int(min_vram_mib // 1024)))

    if ram_gb < min_ram_gb + constants.TIGHT_HEADROOM_GB:
        return "yellow", "tight on this PC"

    return "green", ""


def pick_best_variant(candidates, ram_gb, vram_mib=None):
    """The best variant this PC can run: the highest quality one that fits without a warning;
    when every fitting variant carries a warning, the first fitting one in list order."""
    if not candidates:
        return None
    ram_gb = float(ram_gb or 0)
    fitting = [c for c in candidates if ram_gb >= float(c.get("min_ram_gb") or 0)]

    if not fitting:
        return None

    comfortable = [c for c in fitting if grade_variant(c, ram_gb, vram_mib)[0] == "green"]

    if comfortable:
        return max(comfortable, key=lambda c: c.get("quality", 0))

    return fitting[0]


def variants_for(family, model):
    fam = str(family or "").strip().lower()
    mod = str(model or "").strip().upper()
    return [v for v in context.adapter().model_table()
            if (not fam or v["family"] == fam or v["family"].startswith(fam + "-"))
            and (not mod or v["model"].upper() == mod)]


def pick_variant_default(family, model, saved, ram_gb, vram_mib=None):
    """The variant the -Family/-Model overrides point at, else the saved setup.json pair,
    else None: the caller picks its own final fallback."""
    if family or model:
        candidates = variants_for(family, model)

        if candidates:
            return pick_best_variant(candidates, ram_gb, vram_mib) or candidates[0]

    if isinstance(saved, dict) and saved.get("family") and saved.get("model"):
        return next(
            (v for v in context.adapter().model_table()
             if v["family"] == saved["family"] and v["model"] == saved["model"]),
            None)

    return None


def get_free_gb(path):
    try:
        usage = shutil.disk_usage(util.existing_ancestor(path))
        return round(usage.free / (1024 ** 3), 1)
    except (OSError, ValueError, TypeError):
        return 0.0


def get_folder_gb(path):
    if not path or not isinstance(path, str) or not os.path.isdir(path):
        return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return round(total / (1024 ** 3), 1)


def get_candidates(family_filter, model_filter):
    candidates = variants_for(family_filter, model_filter)

    if not candidates:
        known = ", ".join("%s/%s" % (v["family"], v["model"])
                          for v in context.adapter().model_table())
        console.fail("no model variant matches -Family '%s' -Model '%s'" % (family_filter, model_filter),
                     "Choose one of: " + known)

    return candidates


def get_smart_app_control_state():
    if not paths.IS_WINDOWS:
        return None
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r"SYSTEM\CurrentControlSet\Control\CI\Policy")
        try:
            value, _ = winreg.QueryValueEx(key, "VerifiedAndReputablePolicyState")
        finally:
            winreg.CloseKey(key)
        return {0: "off", 1: "on", 2: "evaluation"}.get(int(value))
    except (OSError, TypeError, ValueError):
        return None


def get_smart_app_control_blocks(since_epoch):
    if not paths.IS_WINDOWS:
        return []

    watch_dirs = [paths.APP_DIR]
    for comp_dir in context.adapter().extra_block_watch_dirs():
        if comp_dir and comp_dir not in watch_dirs:
            watch_dirs.append(comp_dir)

    watch_entries = []
    for base_dir in watch_dirs:
        if not base_dir or not isinstance(base_dir, str):
            continue
        tail = re.sub(r"^[A-Za-z]:", "", base_dir).rstrip("\\/").replace("\\", "/")
        if tail and tail != "/":
            watch_entries.append((base_dir, os.path.normcase(os.path.abspath(base_dir)), tail))
    if not watch_entries:
        return []

    try:
        epoch_val = float(since_epoch or 0)
        if not math.isfinite(epoch_val) or epoch_val < 0:
            epoch_val = 0.0
        filetime = int(epoch_val * 10000000 + 116444736000000000)
    except (TypeError, ValueError, OverflowError):
        return []

    script = (
        "Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-CodeIntegrity/Operational';"
        "Id=3077;StartTime=%s} -ErrorAction SilentlyContinue | "
        "ForEach-Object { ($_.Message -replace '\\r?\\n',' ') }"
        % ("[datetime]::FromFileTimeUtc(%d)" % filetime)
    )

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, errors="replace", timeout=15,
            creationflags=util.no_window_flags(),
        )
        lines = (proc.stdout or "").splitlines()
    except (OSError, subprocess.SubprocessError, ValueError):
        return []

    blocks = []
    for line in lines:
        match = re.search(r"attempted to load (.+?) that did not meet", line)
        if not match:
            continue
        file_path = match.group(1).replace("\\", "/")
        for base_dir, base_dir_norm, tail in watch_entries:
            index = file_path.lower().find(tail.lower())
            if index >= 0:
                remainder = file_path[index + len(tail):].strip("/")
                candidate = os.path.normpath(os.path.join(base_dir, remainder)) if remainder else os.path.normpath(base_dir)
                if os.path.normcase(os.path.abspath(candidate)) != base_dir_norm and not path_is_under(candidate, base_dir):
                    continue
                if candidate not in blocks:
                    blocks.append(candidate)

    return blocks


def assert_not_blocked_by_smart_app_control(since_epoch):
    blocked = get_smart_app_control_blocks(since_epoch)

    if blocked:
        console.fail("Windows Smart App Control blocked %s." % ", ".join(blocked),
                     context.adapter().smart_app_control_hint())


def _ram_gb():
    if paths.IS_WINDOWS:

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_uint32),
                ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            ]

        try:
            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return 0
            return max(0.0, round(status.ullTotalPhys / (1024 ** 3), 1))
        except Exception:
            return 0

    try:
        with open("/proc/meminfo") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    return max(0.0, round(int(line.split()[1]) * 1024 / (1024 ** 3), 1))
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _cpu_spec():
    if paths.IS_WINDOWS:
        name = "unknown CPU"
        try:
            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            try:
                name = str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
            finally:
                winreg.CloseKey(key)
        except (OSError, TypeError, ValueError):
            pass
        try:
            avx2 = bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
        except Exception:
            avx2 = None
        return name, os.cpu_count(), avx2

    name = "unknown CPU"
    cores = None
    flags = ""
    try:
        with open("/proc/cpuinfo") as handle:
            for line in handle:
                if ":" not in line:
                    continue
                key, _, value = line.partition(":")
                key = key.strip()
                value = value.strip()
                if key == "model name" and name == "unknown CPU":
                    name = value
                elif key == "cpu cores" and cores is None:
                    cores = util.get_int_setting(value, None)
                elif key == "flags" and not flags:
                    flags = value
                if name != "unknown CPU" and cores is not None and flags:
                    break
    except OSError:
        pass
    avx2 = "avx2" in flags.split() if flags else None
    return name, cores or os.cpu_count(), avx2


def get_system_spec():
    spec = {}

    if paths.IS_WINDOWS:
        try:
            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
            try:
                product = str(winreg.QueryValueEx(key, "ProductName")[0])
                try:
                    display = str(winreg.QueryValueEx(key, "DisplayVersion")[0])
                except OSError:
                    display = ""
            finally:
                winreg.CloseKey(key)
            spec["os"] = (product + (" " + display if display else "")).strip()
        except (OSError, TypeError, ValueError):
            try:
                spec["os"] = "Windows %s" % sys.getwindowsversion().major
            except Exception:
                spec["os"] = "Windows"
    else:
        pretty = ""
        try:
            with open("/etc/os-release") as handle:
                for line in handle:
                    if line.startswith("PRETTY_NAME="):
                        pretty = line.split("=", 1)[1].strip().strip('"')
                        break
        except OSError:
            pass
        try:
            release = " " + os.uname().release
        except Exception:
            release = ""
        spec["os"] = (pretty or "Linux") + release

    spec["ram_gb"] = _ram_gb()
    spec["cpu"], spec["cores"], spec["avx2"] = _cpu_spec()
    spec["gpu"] = None

    smi_path = shutil.which("nvidia-smi.exe" if paths.IS_WINDOWS else "nvidia-smi") \
        or shutil.which("nvidia-smi")

    if paths.IS_WINDOWS and not smi_path:
        candidate = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        if os.path.isfile(candidate):
            smi_path = candidate

    if smi_path:
        rc, rows = util.run_native(smi_path, [
            "--query-gpu=index,name,memory.total,driver_version,compute_cap",
            "--format=csv,noheader,nounits",
        ], timeout=30)

        gpus = []
        for row in (rows or []):
            if not isinstance(row, str):
                continue
            fields = [f.strip() for f in row.split(",")]
            if len(fields) >= 5:
                vram = util.get_int_setting(fields[2], 0) or 0
                try:
                    compute = float(fields[4])
                    if not math.isfinite(compute):
                        compute = 0.0
                except ValueError:
                    compute = 0.0
                if vram > 0:
                    gpus.append({
                        "index": fields[0],
                        "name": fields[1],
                        "vram_mib": vram,
                        "driver": fields[3],
                        "compute_cap": compute,
                    })

        if gpus:
            spec["gpu"] = max(gpus, key=lambda g: g["vram_mib"])

    spec["other_gpus"] = []

    if not spec["gpu"]:
        if paths.IS_WINDOWS:
            _rc, names = util.run_native("powershell.exe", [
                "-NoProfile", "-NonInteractive", "-Command",
                "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"], timeout=30)
            spec["other_gpus"] = [n.strip() for n in (names or []) if isinstance(n, str) and n.strip()]
        else:
            lspci = shutil.which("lspci")
            if lspci:
                _rc, lines = util.run_native(lspci, [], timeout=30)
                for line in (lines or []):
                    if isinstance(line, str) and (" VGA" in line or " 3D" in line or " Display" in line):
                        spec["other_gpus"].append(line.split(": ", 1)[-1].strip())

    return spec


def ram_stability_report(spec, model_name, min_ram_gb, configured, kv_quant,
                         kv_gb=None, kv_baseline_gb=None):
    """The 'Memory stability' summary: the estimated peak RAM for the chosen
    variant, context and KV cache against this PC's RAM. The project supplies
    the measured KV figures (None when it could not measure them); the grading
    and the suggested-fit-context math are shared."""
    console.write_step("Memory stability")

    ram_gb = float((spec or {}).get("ram_gb") or 0)
    min_ram_gb = float(min_ram_gb or 0)
    estimated = min_ram_gb

    if kv_gb is not None and kv_baseline_gb is not None:
        estimated = max(0.0, round(min_ram_gb + kv_gb - kv_baseline_gb, 1))

    console.write_info("this PC has %s GB RAM; %s needs at least %s GB"
                       % (ram_gb, model_name, min_ram_gb))

    if kv_gb is not None:
        console.write_info("the %d-token context at %s KV uses about %s GB of it"
                           % (configured, kv_quant, kv_gb))
    else:
        console.write_info("the KV cache size could not be measured; the estimate uses the published minimum")

    headroom = round(ram_gb - estimated, 1)

    console.write_info("estimated peak use at full context: about %s GB" % estimated)

    if headroom >= constants.COMFORTABLE_HEADROOM_GB:
        console.write_ok("headroom of about %s GB: this setup should run comfortably" % headroom)
    elif headroom >= constants.TIGHT_HEADROOM_GB:
        console.write_warn("headroom of about %s GB: close other large apps while the server runs" % headroom)
    else:
        console._emit(console.RED, "    warn  headroom of about %s GB: the server may run out of RAM and crash" % headroom)
        console._emit(console.RED, "          lower the context, pick a smaller KV cache, or choose a smaller variant")

    if (headroom < constants.COMFORTABLE_HEADROOM_GB
            and kv_gb is not None and configured > 0):
        # KV grows linearly with context: solve for the context whose KV keeps
        # the comfortable headroom above the variant's minimum
        per_token_gb = kv_gb / max(1, configured)
        budget_gb = max(0.0, ram_gb - constants.COMFORTABLE_HEADROOM_GB - min_ram_gb)
        fit_tokens = int(budget_gb / per_token_gb) if per_token_gb > 0 else 0
        fit_tokens = (fit_tokens // 1024) * 1024

        if 0 < fit_tokens < configured:
            console.write_info("a context of %d tokens or less keeps about %d GB of headroom"
                               % (fit_tokens, constants.COMFORTABLE_HEADROOM_GB))


def path_is_under(path, parent):
    if not path or not parent or not isinstance(path, str) or not isinstance(parent, str):
        return False
    path = os.path.normcase(os.path.abspath(path))
    parent = os.path.normcase(os.path.abspath(parent))

    if not parent.endswith(os.sep):
        parent += os.sep

    return path.startswith(parent)


# ----------------------------------------------------------------------------------------------------
# GGUF metadata: the format-level reads every engine-agnostic model tool needs
# (architecture, trained context, KV weight math). The per-project KV byte
# tables stay in the project's data module; get_kv_weights_per_token's result
# is what they multiply.
# ----------------------------------------------------------------------------------------------------

def _read_exact(reader, size):
    if size < 0:
        raise ValueError("negative GGUF read size %d" % size)
    if size == 0:
        return b""
    data = reader.read(size)
    if len(data) != size:
        raise EOFError("unexpected end of GGUF file")
    return data


def read_gguf_string(reader, budget=None):
    (length,) = struct.unpack("<Q", _read_exact(reader, 8))

    if length > 1048576:
        raise ValueError("GGUF string length %d is out of range" % length)

    if budget is not None and len(budget) > 1:
        budget[1] -= length
        if budget[1] < 0:
            raise ValueError("GGUF metadata byte budget exceeded")

    return _read_exact(reader, length).decode("utf-8", "replace")


GGUF_VALUE_SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}


def read_gguf_value(reader, value_type, depth=0, budget=None):
    if depth < 0 or depth > 2:
        raise ValueError("GGUF array nesting is too deep")

    if budget is not None:
        budget[0] -= 1
        if budget[0] < 0:
            raise ValueError("GGUF metadata value budget exceeded")

    if value_type == 0:
        return _read_exact(reader, 1)[0]
    if value_type == 1:
        return struct.unpack("<b", _read_exact(reader, 1))[0]
    if value_type == 2:
        return struct.unpack("<H", _read_exact(reader, 2))[0]
    if value_type == 3:
        return struct.unpack("<h", _read_exact(reader, 2))[0]
    if value_type == 4:
        return struct.unpack("<I", _read_exact(reader, 4))[0]
    if value_type == 5:
        return struct.unpack("<i", _read_exact(reader, 4))[0]
    if value_type == 6:
        return struct.unpack("<f", _read_exact(reader, 4))[0]
    if value_type == 7:
        return _read_exact(reader, 1)[0] != 0
    if value_type == 8:
        return read_gguf_string(reader, budget=budget)
    if value_type == 9:
        (element_type,) = struct.unpack("<I", _read_exact(reader, 4))
        (count,) = struct.unpack("<Q", _read_exact(reader, 8))

        if depth >= 2:
            raise ValueError("GGUF array nesting is too deep")

        if count > 1048576:
            raise ValueError("GGUF array count %d is out of range" % count)

        if element_type not in GGUF_VALUE_SIZES and element_type not in (8, 9):
            raise ValueError("unknown GGUF array element type %d" % element_type)

        element_size = GGUF_VALUE_SIZES.get(element_type, 0)

        if element_size > 0:
            skip = count * element_size
            if budget is not None and len(budget) > 1:
                budget[1] -= skip
                if budget[1] < 0:
                    raise ValueError("GGUF metadata byte budget exceeded")
            if skip > 0:
                reader.seek(skip - 1, 1)
                _read_exact(reader, 1)
        else:
            for _ in range(count):
                read_gguf_value(reader, element_type, depth + 1, budget=budget)

        return None
    if value_type == 10:
        return struct.unpack("<Q", _read_exact(reader, 8))[0]
    if value_type == 11:
        return struct.unpack("<q", _read_exact(reader, 8))[0]
    if value_type == 12:
        return struct.unpack("<d", _read_exact(reader, 8))[0]

    raise ValueError("unknown GGUF value type %d" % value_type)


def read_gguf_meta(path):
    if not path or not isinstance(path, str):
        return None
    meta = {}

    try:
        with open(path, "rb") as raw:
            reader = io.BufferedReader(raw)

            if _read_exact(reader, 4) != b"GGUF":
                return None

            (version,) = struct.unpack("<I", _read_exact(reader, 4))

            if version < 2 or version > 3:
                return None

            (n_tensors,) = struct.unpack("<Q", _read_exact(reader, 8))
            if n_tensors > 1048576:
                return None

            (n_kv,) = struct.unpack("<Q", _read_exact(reader, 8))

            if n_kv > 65536:
                return None

            budget = [2097152, 33554432]

            for _ in range(n_kv):
                key = read_gguf_string(reader, budget=budget)
                (value_type,) = struct.unpack("<I", _read_exact(reader, 4))
                meta[key] = read_gguf_value(reader, value_type, budget=budget)
    except (OSError, EOFError, ValueError, struct.error, OverflowError, MemoryError):
        return None

    return meta


def get_gguf_arch(meta):
    if not isinstance(meta, dict) or not meta:
        return None

    arch = str(meta.get("general.architecture") or "").strip()

    return arch or None


def get_kv_weights_per_token(meta):
    arch = get_gguf_arch(meta)

    if not arch:
        return None

    layers = util.get_int_setting(meta.get("%s.block_count" % arch), 0) or 0
    heads = util.get_int_setting(meta.get("%s.attention.head_count" % arch), 0) or 0
    heads_kv = util.get_int_setting(meta.get("%s.attention.head_count_kv" % arch), 0) or 0
    embd = util.get_int_setting(meta.get("%s.embedding_length" % arch), 0) or 0

    if layers <= 0 or heads <= 0 or heads_kv <= 0 or embd <= 0:
        return None

    head_dim = embd // heads

    if head_dim <= 0:
        return None

    interval = util.get_int_setting(meta.get("%s.full_attention_interval" % arch), 1) or 1

    if interval < 1:
        interval = 1

    full_layers = max(1, layers // interval)

    return 2 * full_layers * heads_kv * head_dim


def get_gguf_trained_context(meta):
    arch = get_gguf_arch(meta)

    if not arch:
        return 0

    ctx = util.get_int_setting(meta.get("%s.context_length" % arch), 0) or 0
    return max(0, ctx)
