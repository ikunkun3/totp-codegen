#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ghx —— 带 token 的 gh 包装器 + GitHub 认证诊断。

gh CLI 的 keyring token 经常失效（重装系统、token 过期、scope 变更），
而 git 凭据管理器里往往存着一份可用的。这个包装器按顺序找 token，
塞进 GH_TOKEN 环境变量再调 gh，绕开 keyring 失效的问题。

用法:
    python ghx.py api user --jq .login
    python ghx.py release create v1.0.0 --title "..." --notes-file notes.md
    python ghx.py repo create my-repo --public

    python ghx.py doctor          # 诊断全部认证通路（不调 gh）
    python ghx.py whoami          # 当前用的是哪个 token、谁、什么 scope

token 查找顺序:
    1. 环境变量 GH_TOKEN / GITHUB_TOKEN
    2. 文件 ~/.dsh/gh-token.txt（第一行）
    3. git credential fill（Windows 凭据管理器 / macOS keychain）
    4. gh auth token（兜底，可能是失效的）

不打印 token，只打印它在哪找到的。
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

TOKEN_FILE = os.path.join(os.path.expanduser("~"), ".dsh", "gh-token.txt")
API = "https://api.github.com"
UA = "ghx-doctor"


# ---------------------------------------------------------------- token 来源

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


SOURCES = [
    ("环境变量", from_env),
    ("token 文件", from_file),
    ("git 凭据管理器", from_git_credential),
    ("gh keyring", from_gh),
]


def find_token():
    for _name, fn in SOURCES:
        tok, src = fn()
        if tok:
            return tok, src
    return None, None


# ---------------------------------------------------------------- 探测工具

def _find_cmd(name: str) -> str | None:
    """在 PATH 里找一个可执行文件，Windows 上会补 .cmd/.exe。

    subprocess 不认 PATHEXT，直接传 "totp" 会 FileNotFoundError，
    哪怕 shell 里 `totp` 是能跑的。
    """
    import shutil
    p = shutil.which(name)
    if p:
        return p
    if os.name == "nt":
        for ext in (".cmd", ".bat", ".exe"):
            p = shutil.which(name + ext)
            if p:
                return p
    return None


# ---------------------------------------------------------------- API 探测

def probe(tok, path="user", want_headers=False):
    """返回 (ok, data_or_msg, headers)。headers 是大小写不敏感的小写字典。"""
    url = API + "/" + path.lstrip("/")      # 少这个斜杠会拼成 api.github.comuser
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {tok}", "User-Agent": UA,
                 "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read()
            data = json.loads(body) if body else None
            hdrs = {k.lower(): v for k, v in r.headers.items()} if want_headers else {}
            return True, data, hdrs
    except urllib.error.HTTPError as e:
        try:
            msg = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            msg = ""
        return False, f"HTTP {e.code} {msg}", {}
    except Exception as e:                                   # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", {}


# ---------------------------------------------------------------- doctor

def cmd_doctor() -> int:
    print("=== GitHub 认证诊断 ===\n")

    found_ok = 0
    seen = set()

    for name, fn in SOURCES:
        tok, src = fn()
        if not tok:
            print(f"  ✗ {name:<14} 没有")
            continue
        if tok in seen:
            print(f"  ~ {name:<14} 与前一个相同（{len(tok)} 字符）")
            continue
        seen.add(tok)

        ok, data, hdrs = probe(tok, "user", want_headers=True)
        if ok:
            found_ok += 1
            login = data.get("login", "?")
            scopes = hdrs.get("x-oauth-scopes", "").strip() or "（无 / fine-grained）"
            exp = hdrs.get("github-authentication-token-expiration", "不过期")
            print(f"  ✓ {name:<14} {len(tok)} 字符  →  {login}")
            print(f"      scope: {scopes}")
            print(f"      到期:  {exp}")
            if "repo" not in scopes and "fine-grained" not in scopes:
                print("      ⚠ 缺 repo scope，不能推代码")
        else:
            short = str(data).replace("\n", " ")
            short = " ".join(short.split())[:58]
            print(f"  ✗ {name:<14} {len(tok)} 字符  →  {short}")

    print()
    if found_ok:
        print(f"  {found_ok} 个可用 token。ghx 会按顺序自动选第一个。")
    else:
        print("  没有任何可用 token。需要重新生成：")
        print("    1) totp --json            取码")
        print("    2) 打开 https://github.com/settings/tokens/new")
        print("    3) 过 sudo（填码）→ 勾 repo + workflow → Generate")
        print(f"    4) 写进 {TOKEN_FILE}")

    # ---- git 通路
    print("\n=== git 通路 ===")
    try:
        r = subprocess.run(["git", "--version"], capture_output=True, text=True,
                           timeout=10)
        print(f"  git: {r.stdout.strip()}")
    except Exception:                                        # noqa: BLE001
        print("  git: 没装")

    for scope in ("github.com", "gist.github.com"):
        try:
            r = subprocess.run(
                ["git", "config", "--global", "--get-all",
                 f"credential.https://{scope}.helper"],
                capture_output=True, text=True, timeout=10)
            out = r.stdout.strip()
            if out and "gh.exe" in out:
                if scope == "github.com":
                    print(f"  ✗ {scope} 凭据被 gh helper 截胡 —— 这正是 push 报 "
                          "Invalid username or token 的原因")
                else:
                    print(f"  · {scope} 交给 gh helper（gist 操作不影响 push）")
                print(f"    修: git config --global --unset-all "
                      f"credential.https://{scope}.helper")
            elif out:
                print(f"  · {scope} helper: {out.splitlines()[0][:60]}")
        except Exception:                                    # noqa: BLE001
            pass

    # ---- push 实测（最直接的判据）
    print("\n=== push 通路实测 ===")
    try:
        r = subprocess.run(
            ["git", "ls-remote", "--heads", "https://github.com/octocat/Hello-World.git"],
            capture_output=True, text=True, timeout=25,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if r.returncode == 0:
            print("  ✓ 匿名 git 读通路正常")
        else:
            err = (r.stderr or "").strip().splitlines()
            print(f"  ✗ git 读失败: {err[-1][:90] if err else '?'}")
    except Exception as e:                                   # noqa: BLE001
        print(f"  ✗ {type(e).__name__}: {e}")

    # ---- SSH
    print("\n=== SSH 通路 ===")
    key = os.path.join(os.path.expanduser("~"), ".ssh", "id_ed25519.pub")
    if os.path.isfile(key):
        print(f"  有公钥: {key}")
        print("  （未验证是否注册到 GitHub；本机 22 端口 host key 异常，不建议走 SSH）")
    else:
        print("  没有 id_ed25519.pub")

    # ---- TOTP
    print("\n=== TOTP ===")
    totp = _find_cmd("totp")
    if not totp:
        print("  ✗ totp 不在 PATH")
    else:
        try:
            r = subprocess.run([totp, "list"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=15)
            if r.returncode == 0:
                lines = [ln for ln in r.stdout.strip().splitlines() if ln.strip()]
                print(f"  ✓ 可用（{totp}）")
                for ln in lines[-2:]:
                    print(f"    {ln.strip()}")
            else:
                print(f"  ✗ totp 报错: {(r.stderr or '').strip()[:80]}")
        except Exception as e:                               # noqa: BLE001
            print(f"  ✗ {type(e).__name__}: {e}")

    print("\n详细说明见 docs/github-auth.md")
    return 0 if found_ok else 1


def cmd_whoami() -> int:
    tok, src = find_token()
    if not tok:
        print("找不到 token", file=sys.stderr)
        return 1
    ok, data, hdrs = probe(tok, "user", want_headers=True)
    print(f"来源: {src}")
    if not ok:
        print(f"状态: 失效 —— {data}")
        return 1
    print(f"用户: {data.get('login')}")
    print(f"scope: {hdrs.get('x-oauth-scopes', '').strip() or '（无 / fine-grained）'}")
    print(f"到期: {hdrs.get('github-authentication-token-expiration', '不过期')}")
    return 0


# ---------------------------------------------------------------- main

def main():
    args = sys.argv[1:]

    if args and args[0] == "doctor":
        return cmd_doctor()
    if args and args[0] == "whoami":
        return cmd_whoami()

    tok, src = find_token()
    if not tok:
        print("[ghx] 找不到 GitHub token。任选一种:", file=sys.stderr)
        print("  1) set GH_TOKEN=ghp_xxx", file=sys.stderr)
        print(f"  2) echo ghp_xxx > {TOKEN_FILE}", file=sys.stderr)
        print("  3) git push 一次，让凭据管理器记住", file=sys.stderr)
        print("  诊断: ghx doctor", file=sys.stderr)
        return 1

    if os.environ.get("GHX_VERBOSE"):
        print(f"[ghx] token 来源: {src}", file=sys.stderr)

    env = dict(os.environ)
    env["GH_TOKEN"] = tok
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("GITHUB_TOKEN", None)   # 避免两个变量打架

    try:
        return subprocess.call(["gh"] + args, env=env)
    except FileNotFoundError:
        print("[ghx] 找不到 gh 命令，先装 GitHub CLI: winget install GitHub.cli",
              file=sys.stderr)
        return 127


if __name__ == "__main__":
    sys.exit(main())
