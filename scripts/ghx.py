#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ghx —— 带 token 的 gh 包装器。

gh CLI 的 keyring token 经常失效（重装系统、token 过期、scope 变更），
而 git 凭据管理器里往往存着一份可用的。这个包装器按顺序找 token，
塞进 GH_TOKEN 环境变量再调 gh，绕开 keyring 失效的问题。

用法:
    python ghx.py api user --jq .login
    python ghx.py release create v1.0.0 --title "..." --notes-file notes.md
    python ghx.py repo create my-repo --public

token 查找顺序:
    1. 环境变量 GH_TOKEN / GITHUB_TOKEN
    2. 文件 ~/.dsh/gh-token.txt（第一行）
    3. git credential fill（Windows 凭据管理器 / macOS keychain）
    4. gh auth token（兜底，可能是失效的）

不打印 token，只打印它在哪找到的。
"""
import os
import subprocess
import sys

TOKEN_FILE = os.path.join(os.path.expanduser("~"), ".dsh", "gh-token.txt")


def from_env():
    for k in ("GH_TOKEN", "GITHUB_TOKEN"):
        v = os.environ.get(k, "").strip()
        if v:
            return v, f"环境变量 {k}"
    return None, None


def from_file():
    if os.path.isfile(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        return line, f"文件 {TOKEN_FILE}"
        except OSError:
            pass
    return None, None


def from_git_credential():
    try:
        r = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    for line in r.stdout.splitlines():
        if line.startswith("password="):
            v = line.split("=", 1)[1].strip()
            if v:
                return v, "git credential manager"
    return None, None


def from_gh():
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=15)
        v = r.stdout.strip()
        if v and r.returncode == 0:
            return v, "gh auth token（可能已失效）"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None, None


def find_token():
    for fn in (from_env, from_file, from_git_credential, from_gh):
        tok, src = fn()
        if tok:
            return tok, src
    return None, None


def main():
    tok, src = find_token()
    if not tok:
        print("[ghx] 找不到 GitHub token。任选一种:", file=sys.stderr)
        print("  1) set GH_TOKEN=ghp_xxx", file=sys.stderr)
        print(f"  2) echo ghp_xxx > {TOKEN_FILE}", file=sys.stderr)
        print("  3) git push 一次，让凭据管理器记住", file=sys.stderr)
        return 1

    if os.environ.get("GHX_VERBOSE"):
        print(f"[ghx] token 来源: {src}", file=sys.stderr)

    env = dict(os.environ)
    env["GH_TOKEN"] = tok
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("GITHUB_TOKEN", None)   # 避免两个变量打架

    try:
        return subprocess.call(["gh"] + sys.argv[1:], env=env)
    except FileNotFoundError:
        print("[ghx] 找不到 gh 命令，先装 GitHub CLI: winget install GitHub.cli",
              file=sys.stderr)
        return 127


if __name__ == "__main__":
    sys.exit(main())
