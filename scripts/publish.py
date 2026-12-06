# -*- coding: utf-8 -*-
"""一键发布：git add + commit + push

用法: publish "提交说明"

push 失败时会自动处理本机的 github.com DNS 故障：这台机器的 DNS 偶尔把
github.com 解析到连不通的 IP（api.github.com 却正常），而 hosts 文件要
管理员权限改不了。此时起一个本地 CONNECT 代理把 github.com 钉到可用 IP，
再带 http.proxy 重试一次 —— 对调用方完全透明。
"""
import os
import subprocess
import sys

GH_PIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ghpin.py")


def run(args, check=True, quiet=False, env=None):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env)
    if not quiet:
        if r.stdout:
            print(r.stdout.strip())
        if r.stderr:
            print(r.stderr.strip())
    if check and r.returncode != 0:
        sys.exit(r.returncode)
    return r


def _looks_network_failure(text: str) -> bool:
    keys = (
        "Could not connect to server",
        "Failed to connect",
        "Connection was reset",
        "Recv failure",
        "Connection timed out",
        "Couldn't connect to server",
    )
    return any(k in text for k in keys)


def push_with_fallback(extra=()):
    """先裸推；网络层失败就挂代理重试一次。返回 True/False。"""
    r = run(["git", "push", *extra], check=False, quiet=True)
    if r.returncode == 0:
        if r.stdout.strip():
            print(r.stdout.strip())
        return True

    blob = (r.stdout or "") + (r.stderr or "")
    if not _looks_network_failure(blob):
        print(blob.strip())
        return False

    print("push 遇到网络层失败，尝试用本地代理固定 github.com 的 IP…")
    try:
        sys.path.insert(0, os.path.dirname(GH_PIN))
        import ghpin                                            # noqa: PLC0415
        proxy = ghpin.ensure_proxy()
    except Exception as e:                                      # noqa: BLE001
        proxy = None
        print(f"  （代理没起来：{e}）")

    if not proxy:
        print("  找不到可达的 GitHub IP。原始错误：")
        print(blob.strip())
        return False

    print(f"  代理就绪：{proxy}")
    env = dict(os.environ)
    env["http_proxy"] = proxy
    env["https_proxy"] = proxy
    r2 = run(["git", "-c", f"http.proxy={proxy}", "push", *extra],
             check=False, quiet=True, env=env)
    if r2.returncode == 0:
        print("  走代理推送成功。")
        if r2.stdout.strip():
            print(r2.stdout.strip())
        return True

    print("  走代理仍失败：")
    print(((r2.stdout or "") + (r2.stderr or "")).strip())
    return False


def main():
    msg = " ".join(sys.argv[1:]).strip()
    if not msg:
        print('用法: publish "提交说明"')
        print("在当前 git 仓库执行 add -A + commit + push")
        return 1

    # 必须在 git 仓库里
    r = run(["git", "rev-parse", "--show-toplevel"], check=False, quiet=True)
    if r.returncode != 0:
        print("当前目录不是 git 仓库")
        return 1
    root = r.stdout.strip()
    os.chdir(root)
    print("仓库:", root)

    # 有没有改动
    r = run(["git", "status", "--porcelain"], check=False, quiet=True)
    if not r.stdout.strip():
        print("没有改动，不需要提交。")
        # 但可能本地有未推送的 commit
        r2 = run(["git", "log", "@{u}..HEAD", "--oneline"], check=False, quiet=True)
        if r2.returncode == 0 and r2.stdout.strip():
            print("但有本地提交没推送，执行 push：")
            print(r2.stdout.strip())
            if not push_with_fallback():
                print("\n❌ 推送失败（提交仍在本地，网络恢复后重跑 publish 即可）")
                return 1
        return 0

    print("改动：")
    print(r.stdout.strip())

    run(["git", "add", "-A"])
    run(["git", "commit", "-m", msg])

    if not push_with_fallback():
        print("\n❌ 推送失败（提交仍在本地，网络恢复后重跑 publish 即可）")
        return 1

    print("\n✅ 已提交并推送")
    return 0


if __name__ == "__main__":
    sys.exit(main())
