# -*- coding: utf-8 -*-
"""把 totp-codegen 安装为 DSH / Claude Code skill，并可选创建全局 ``totp`` 命令。

用法（在仓库根目录）:
    python install.py              # 自动探测 skill 目录并复制
    python install.py --link       # 用目录联接/junction 代替复制（开发模式，改一处生效）
    python install.py --cli        # 额外创建全局 ``totp`` 命令（Windows 建 totp.cmd，POSIX 建软链）
    python install.py --target <dir>   # 强制装到指定目录

只依赖 Python 3.8+ 标准库，零第三方依赖。
"""
import argparse
import os
import shutil
import stat
import sys

NAME = "totp-codegen"


def _home():
    return os.path.expanduser("~")


def _default_targets():
    """按优先级返回候选 skill 目录。"""
    out = []
    for base in (os.environ.get("DSH_SKILLS"),
                 os.path.join(_home(), ".dsh", "skills"),
                 os.path.join(_home(), ".claude", "skills")):
        if base:
            out.append(os.path.join(base, NAME))
    # 去重保序
    seen, uniq = set(), []
    for p in out:
        k = os.path.normcase(p)
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def _relink(src, dst):
    """创建目录联接：Windows 用 junction，POSIX 用 symlink。"""
    if os.name == "nt":
        # junction 不需要管理员权限，且对 cmd 的 GBK/ANSI 路径解析更友好
        import subprocess
        r = subprocess.run(["cmd", "/c", "mklink", "/J", dst, src],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "mklink /J 失败")
    else:
        os.symlink(src, dst, target_is_directory=True)


def _rmtree(path):
    if os.path.islink(path) or not os.path.isdir(path):
        if os.path.lexists(path):
            os.remove(path)
        return
    shutil.rmtree(path)


def _install(src, dst, link):
    if os.path.realpath(src) == os.path.realpath(dst):
        print(f"  已在目标位置（或指向自身）：{dst}")
        return
    if os.path.lexists(dst):
        print(f"  覆盖旧安装：{dst}")
        _rmtree(dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if link:
        _relink(src, dst)
        print(f"  已建立目录联接：{dst} -> {src}")
    else:
        shutil.copytree(
            src, dst,
            ignore=shutil.ignore_patterns(
                ".git", "__pycache__", "*.pyc", ".venv", "venv",
                "*.dat", "secrets", ".vscode", ".idea",
            ),
        )
        print(f"  已复制到：{dst}")


def _install_cli(src):
    """创建全局 ``totp`` 命令，指向 scripts/totp.py。"""
    entry = os.path.join(src, "scripts", "totp.py")
    if not os.path.isfile(entry):
        print("  找不到 scripts/totp.py，跳过全局命令创建")
        return
    if os.name == "nt":
        bin_dir = os.path.join(_home(), ".dsh", "bin")
        os.makedirs(bin_dir, exist_ok=True)
        cmd = os.path.join(bin_dir, "totp.cmd")
        # 用引号包路径，兼容含空格/中文的目录；通过 python 启动避免 PATHEXT 问题
        with open(cmd, "w", encoding="utf-8") as f:
            f.write(f'@echo off\r\n"{sys.executable}" "{entry}" %*\r\n')
        print(f"  已创建命令：{cmd}")
        if bin_dir not in os.environ.get("PATH", ""):
            print(f"  （提示：把 {bin_dir} 加进 PATH 才能全局调用 totp）")
    else:
        bin_dir = os.path.join(_home(), ".local", "bin")
        os.makedirs(bin_dir, exist_ok=True)
        link = os.path.join(bin_dir, "totp")
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(entry, link)
        os.chmod(entry, os.stat(entry).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        print(f"  已创建命令：{link}")
        if bin_dir not in os.environ.get("PATH", ""):
            print(f"  （提示：把 {bin_dir} 加进 PATH 才能全局调用 totp）")


def main(argv=None):
    ap = argparse.ArgumentParser(description="安装 totp-codegen 为 skill")
    ap.add_argument("--target", help="强制安装到指定目录")
    ap.add_argument("--link", action="store_true", help="用目录联接代替复制")
    ap.add_argument("--cli", action="store_true", help="额外创建全局 totp 命令")
    a = ap.parse_args(argv)

    src = os.path.dirname(os.path.abspath(__file__))
    targets = [a.target] if a.target else _default_targets()
    targets = [t for t in targets if t]

    if not targets:
        print("没有找到 skill 目录。请用 --target 指定，或先安装 DSH / Claude Code。")
        return 1

    installed = False
    for dst in targets:
        try:
            _install(src, dst, a.link)
            installed = True
            break
        except Exception as e:  # noqa: BLE001
            print(f"  安装到 {dst} 失败：{e}")

    if not installed:
        print("所有候选目录都安装失败。")
        return 1

    if a.cli:
        try:
            _install_cli(targets[0])
        except Exception as e:  # noqa: BLE001
            print(f"  创建全局命令失败：{e}")

    print()
    print("安装完成。")
    print("  取码：  python scripts/totp.py code --name <name>   （或全局命令 totp）")
    print("  录密钥：python scripts/totp.py setup --name <name> --secret <SETUP_KEY>")
    print("  ⚠️ 前提：必须先在目标站点开启 2FA 并拿到 setup key，本工具才能用。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
