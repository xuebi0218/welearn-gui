# -*- coding: utf-8 -*-
"""统一打包脚本：版本号自动取 src/welearn_gui.py 的 APP_VERSION，产物带版本号。

用法：
    python tools/build.py            # 打包
    python tools/build.py --zip      # 打包 + 生成带版本号的 zip 方便分发
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "welearn_gui.py")
DIST = os.path.join(ROOT, "dist")
BUILD = os.path.join(ROOT, "build")

ASSETS = [
    "donate_qr.jpg", "help_1.jpg", "help_2.jpg", "help_3.jpg",
    "mascot.png", "mascot_classic.png", "strip.png", "banner.png",
    "anim_0.png", "anim_1.png", "anim_2.png", "anim_3.png",
    "anim_4.png", "anim_5.png",
]


def read_version():
    text = open(SRC, encoding="utf-8").read()
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        sys.exit("找不到 APP_VERSION，请先在 src/welearn_gui.py 里定义")
    return m.group(1)


def version_tuple(v):
    parts = [int(x) for x in re.findall(r"\d+", v)][:4]
    while len(parts) < 4:
        parts.append(0)
    return parts


VERSION_FILE_TMPL = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={tuple},
    prodvers={tuple},
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([StringTable('080404B0', [
      StringStruct('CompanyName', 'xuebi0218'),
      StringStruct('FileDescription', 'WeLearn 学习助手'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'WelearnGUI'),
      StringStruct('LegalCopyright', 'MulanPSL-2.0'),
      StringStruct('OriginalFilename', 'WelearnGUI-{version}.exe'),
      StringStruct('ProductName', 'WeLearn 学习助手'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", action="store_true", help="另外打一个带版本号的 zip")
    ap.add_argument("--no-clean", action="store_true")
    args = ap.parse_args()

    version = read_version()
    exe_name = f"WelearnGUI-v{version}"
    print(f"[build] version = {version} -> dist/{exe_name}.exe")

    # 关掉正在运行的旧进程，否则 onefile 覆盖会 PermissionError
    if os.name == "nt":
        for proc in ("WelearnGUI.exe", f"{exe_name}.exe"):
            subprocess.run(["taskkill", "/f", "/im", proc], capture_output=True)
        for name in os.listdir(DIST) if os.path.isdir(DIST) else []:
            if name.lower().startswith("welearngui") and name.lower().endswith(".exe"):
                try:
                    os.remove(os.path.join(DIST, name))
                except OSError:
                    pass

    os.makedirs(BUILD, exist_ok=True)
    vf = os.path.join(BUILD, "version_info.txt")
    open(vf, "w", encoding="utf-8").write(
        VERSION_FILE_TMPL.format(tuple=version_tuple(version), version=version))

    cmd = [sys.executable, "-m", "PyInstaller",
           "--noconfirm", "--onefile", "--windowed",
           "--name", exe_name,
           "--version-file", vf,
           "--collect-data", "customtkinter",
           "--hidden-import", "queue",
           "--hidden-import", "PIL",
           "--hidden-import", "PIL.Image",
           "--hidden-import", "PIL.ImageTk",
           "--hidden-import", "brotli"]
    if not args.no_clean:
        cmd.append("--clean")
    for a in ASSETS:
        p = os.path.join("src", a)
        if os.path.exists(os.path.join(ROOT, p)):
            cmd += ["--add-data", f"{p}{os.pathsep}src"]
    cmd.append(os.path.join("src", "welearn_gui.py"))

    print("[build] pyinstaller ...")
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        sys.exit(r.returncode)

    exe = os.path.join(DIST, exe_name + ".exe")
    if not os.path.exists(exe):
        sys.exit("打包结束但没找到产物：" + exe)
    size = os.path.getsize(exe) / 1048576
    print(f"[build] done: dist/{exe_name}.exe  ({size:.1f} MB)")

    if args.zip:
        zpath = os.path.join(DIST, f"{exe_name}.zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(exe, f"{exe_name}.exe")
            for doc in ("README.md", f"docs/v{version}_notes.md"):
                p = os.path.join(ROOT, doc)
                if os.path.exists(p):
                    z.write(p, os.path.basename(doc))
                else:
                    print(f"[build] 跳过（不存在）: {doc}")
        print(f"[build] zip: dist/{os.path.basename(zpath)}")


if __name__ == "__main__":
    main()
