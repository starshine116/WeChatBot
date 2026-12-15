# -*- coding: utf-8 -*-
"""
pywin32 / win32ui 的 "ImportError: DLL load failed" 诊断脚本。

用法：把本文件放到项目根目录，然后在服务器上执行
    python check_pywin32.py

纯标准库，只读探测，不安装、不修改任何东西。
输出为纯 ASCII，避免控制台编码问题。
"""
import ctypes
import importlib
import importlib.util
import os
import struct
import sys

try:                                  # 控制台编码可能不是 UTF-8
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass

sysroot = os.environ.get("SystemRoot", r"C:\Windows")
sys32 = os.path.join(sysroot, "System32")


def rule(title):
    print("")
    print("=" * 68)
    print(title)
    print("=" * 68)


def try_load(path_or_name):
    """返回 (是否加载成功, 错误信息)"""
    try:
        ctypes.WinDLL(path_or_name)
        return True, ""
    except OSError as e:
        return False, str(e)


# ----------------------------------------------------------------------
# PE 导入表解析：直接读出 win32ui.pyd 依赖哪些 DLL
# ----------------------------------------------------------------------
def pe_dependencies(path):
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] != b"MZ":
        return [], []
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        return [], []
    coff = e_lfanew + 4
    num_sections = struct.unpack_from("<H", data, coff + 2)[0]
    size_opt = struct.unpack_from("<H", data, coff + 16)[0]
    opt = coff + 20
    magic = struct.unpack_from("<H", data, opt)[0]
    dd = opt + (112 if magic == 0x20B else 96)
    sections = []
    sh = opt + size_opt
    for i in range(num_sections):
        base = sh + i * 40
        vsize, va, rawsize, rawptr = struct.unpack_from("<IIII", data, base + 8)
        sections.append((va, max(vsize, rawsize), rawptr))

    def rva2off(rva):
        for va, size, rawptr in sections:
            if va <= rva < va + size:
                return rawptr + (rva - va)
        return None

    def cstr(off):
        if off is None or off >= len(data):
            return None
        end = data.find(b"\0", off)
        if end < 0:
            return None
        return data[off:end].decode("ascii", "replace")

    normal, delay = [], []
    for idx, out in ((1, normal), (13, delay)):
        try:
            rva, size = struct.unpack_from("<II", data, dd + idx * 8)
        except struct.error:
            continue
        if not rva or not size:
            continue
        off = rva2off(rva)
        if off is None:
            continue
        step = 20 if idx == 1 else 32
        nameoff = 12 if idx == 1 else 4
        while off + step <= len(data):
            entry = data[off:off + step]
            if not any(entry):
                break
            nm = cstr(rva2off(struct.unpack_from("<I", entry, nameoff)[0]))
            if nm:
                out.append(nm)
            off += step
    return normal, delay


def runtime_dll_dirs():
    """pywin32 在运行时把 pywin32_system32 加进 DLL 搜索路径（pywin32.pth），
    这里把它一并算上，避免把 pywintypes312.dll 误报成缺失。"""
    dirs = []
    for sp in sys.path:
        if not sp:
            continue
        dirs.append(sp)
        dirs.append(os.path.join(sp, "pywin32_system32"))
    return dirs


def find_dll(name, extra_dirs=()):
    dirs = list(extra_dirs) + runtime_dll_dirs() + [
        sys32,
        os.path.join(sysroot, "SysWOW64"),
        sys.base_prefix,
        os.path.join(sys.base_prefix, "DLLs"),
        os.path.dirname(sys.executable),
    ] + [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    for d in dirs:
        try:
            p = os.path.join(d, name)
        except Exception:
            continue
        if os.path.exists(p):
            return p
    return None


rule("[0] Interpreter")
print("executable :", sys.executable)
print("version    :", sys.version.split()[0],
      "|", "64-bit" if sys.maxsize > 2 ** 32 else "32-bit")
print("prefix     :", sys.prefix)
print("base_prefix:", sys.base_prefix)

# ---------------------------------------------------------------- VC runtime
rule("[1] VC++ / MFC runtime DLLs in System32  (win32ui.pyd needs mfc140u.dll)")
vc_dlls = ["mfc140u.dll", "mfc140.dll", "msvcp140.dll",
           "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll"]
vc_problem = []
for name in vc_dlls:
    p = os.path.join(sys32, name)
    if not os.path.exists(p):
        print("  %-20s MISSING   <== not found in System32" % name)
        vc_problem.append(name)
        continue
    ok, err = try_load(p)
    print("  %-20s present   %s" % (name, "loadable" if ok else "LOAD FAILED: " + err))
    if not ok:
        vc_problem.append(name)

# ---------------------------------------------------------------- pywin32
rule("[2] pywin32 module imports")
mods = ["win32api", "win32ui", "win32con", "win32gui", "win32clipboard",
        "pythoncom", "pywintypes", "comtypes"]
import_fail = {}
for mod in mods:
    try:
        m = importlib.import_module(mod)
        print("  %-15s OK      %s" % (mod, getattr(m, "__file__", "")))
    except Exception as e:
        import_fail[mod] = "%s: %s" % (type(e).__name__, e)
        print("  %-15s FAIL    %s: %s" % (mod, type(e).__name__, e))

try:
    import importlib.metadata as md
    print("  pywin32 version :", md.version("pywin32"))
except Exception as e:
    print("  pywin32 version :", "unknown (%s)" % e)

# ------------------------------------------------------- which DLL is missing
rule("[3] Dependencies of win32ui.pyd and whether each one is found")
pyd_path = None
try:
    spec = importlib.util.find_spec("win32ui")
    if spec and spec.origin and spec.origin.endswith(".pyd"):
        pyd_path = spec.origin
except Exception:
    pass
if not pyd_path:
    for sp in list(sys.path):
        cand = os.path.join(sp, "win32ui.pyd")
        if os.path.exists(cand):
            pyd_path = cand
            break

missing_deps = []
if pyd_path:
    print("  file:", pyd_path)
    normal, delay = pe_dependencies(pyd_path)
    for tag, names in (("imports", normal), ("delay-load", delay)):
        for nm in names:
            low = nm.lower()
            if low.startswith(("api-ms-win-", "ext-ms-win-")):
                continue          # OS 虚拟 API set，不是真实文件
            found = find_dll(nm, extra_dirs=[os.path.dirname(pyd_path)])
            mark = "found   " + found if found else "NOT FOUND"
            print("    [%s] %-24s %s" % (tag, nm, mark))
            if not found:
                missing_deps.append(nm)
else:
    print("  win32ui.pyd not found on sys.path")

# ------------------------------------------------------ pywin32 own DLL dir
rule("[4] pywin32_system32 (pythoncom312.dll / pywintypes312.dll live here)")
found_any = False
for sp in list(sys.path):
    d = os.path.join(sp, "pywin32_system32")
    if os.path.isdir(d):
        found_any = True
        print("  dir:", d)
        for f in sorted(os.listdir(d)):
            print("     ", f)
print("  note: this directory is on sys.path via pywin32.pth;",
      "also check that pywin32_postinstall was run if win32api fails.")

print("")
print("  PATH entries containing pywin32:",
      [d for d in os.environ.get("PATH", "").split(os.pathsep) if "pywin32" in d.lower()])

# ---------------------------------------------------------------- verdict
rule("[5] VERDICT")
dll_errors = {m: v for m, v in import_fail.items() if not v.startswith("ModuleNotFoundError")}
not_installed = [m for m, v in import_fail.items() if v.startswith("ModuleNotFoundError")]

if "win32ui" not in import_fail and "win32api" not in import_fail:
    print("  pywin32 imports fine here -> the failure is environment/PATH related,")
    print("  or the app is running a DIFFERENT python than this one.")
elif not dll_errors:
    print("  pywin32 is NOT installed for THIS interpreter.")
    print("  Modules not found:", ", ".join(not_installed))
    print("  FIX: cd to the project dir and run")
    print("       python -m pip install -r requirements.txt -f ./libs")
    print("  NOTE: if the modules ARE installed but only win32ui fails to load,")
    print("        this section would have shown a DLL error instead.")
elif vc_problem:
    print("  Missing/unloadable VC++ runtime:", ", ".join(vc_problem))
    print("  FIX: install 'Microsoft Visual C++ Redistributable 2015-2022 (x64)'")
    print("       https://aka.ms/vs/17/release/vc_redist.x64.exe")
    print("       (mfc140u.dll comes from this package; win32ui.pyd links against it)")
elif missing_deps:
    print("  These dependency DLLs were not found:", ", ".join(missing_deps))
    print("  FIX: install the VC++ redistributable above, or put the missing DLL")
    print("       next to win32ui.pyd / into System32.")
elif "win32api" in import_fail:
    print("  win32api also fails while all files exist -> pywin32 DLL directory issue.")
    print("  FIX (admin cmd): python -m pywin32_postinstall -install")
    print("       or: pip install --force-reinstall pywin32")
else:
    print("  win32ui failed but nothing obvious was detected above.")
    print("  Paste this whole output back for analysis.")
print("")
