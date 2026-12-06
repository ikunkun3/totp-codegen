#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ghpin —— 把 github.com 钉到一个能连通的 IP 上（本地 CONNECT 代理）。

问题：本机 DNS 把 github.com 解析到 20.247.166.64，而那个 IP 连不上；
      api.github.com 正常，只有 github.com（web/git）坏。hosts 文件要管理员权限改不了。

办法：起一个本地 HTTP CONNECT 代理，收到 ``CONNECT github.com:443`` 就
      改成连 --ip 指定的地址，然后裸转发字节。TLS 握手仍然用
      github.com 作 SNI/校验域名，证书自然通过 —— 客户端完全无感。

用法：
    python ghpin.py --ip 20.205.243.166 --port 8899     # 前台跑
    git -c http.proxy=http://127.0.0.1:8899 push

作为模块用（`publish` 会调）：
    from ghpin import ensure_proxy
    proxy = ensure_proxy()      # 返回 "http://127.0.0.1:8899" 或 None

探测可用 IP 的逻辑：拿一批 GitHub 的 /22 段常见地址，逐个 TCP 连 443，
第一个通的就用。全不通才返回 None。
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time

# GitHub 常见的 github.com 前端地址（都带 CN=github.com 证书）
CANDIDATES = [
    "20.205.243.166", "140.82.112.3", "140.82.113.3", "140.82.114.3",
    "140.82.121.3", "20.27.177.113", "20.200.245.247", "4.237.22.38",
]

CACHE = os.path.join(os.path.expanduser("~"), ".dsh", "ghpin.json")
DEFAULT_PORT = 8899


def probe(ip: str, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((ip, 443), timeout=timeout):
            return True
    except OSError:
        return False


def pick_ip(force: bool = False) -> str | None:
    """挑一个能连的 IP。结果缓存 10 分钟。"""
    if not force and os.path.isfile(CACHE):
        try:
            with open(CACHE, encoding="utf-8") as f:
                d = json.load(f)
            if time.time() - d.get("ts", 0) < 600 and probe(d["ip"], 1.5):
                return d["ip"]
        except (OSError, ValueError, KeyError):
            pass

    for ip in CANDIDATES:
        if probe(ip):
            try:
                os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                with open(CACHE, "w", encoding="utf-8") as f:
                    json.dump({"ip": ip, "ts": time.time()}, f)
            except OSError:
                pass
            return ip
    return None


def _pipe(a: socket.socket, b: socket.socket):
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _handle(conn: socket.socket, target_ip: str):
    try:
        conn.settimeout(30)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = conn.recv(4096)
            if not chunk:
                return
            buf += chunk
            if len(buf) > 65536:
                return

        head, _, rest = buf.partition(b"\r\n\r\n")
        first = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        parts = first.split()
        if len(parts) < 2 or parts[0].upper() != "CONNECT":
            conn.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
            return

        host_port = parts[1]
        port = 443
        if ":" in host_port:
            host, _, p = host_port.rpartition(":")
            port = int(p) if p.isdigit() else 443
        else:
            host = host_port

        # 只对 github.com 系列动手，其它照原样解析
        if host in ("github.com", "www.github.com", "codeload.github.com",
                    "objects.githubusercontent.com"):
            dst_ip = target_ip
        else:
            try:
                dst_ip = socket.gethostbyname(host)
            except OSError:
                conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                return

        try:
            upstream = socket.create_connection((dst_ip, port), timeout=10)
        except OSError:
            conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            return

        conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        if rest:
            upstream.sendall(rest)

        conn.settimeout(None)
        upstream.settimeout(None)
        threading.Thread(target=_pipe, args=(conn, upstream), daemon=True).start()
        _pipe(upstream, conn)
    except Exception:                                        # noqa: BLE001
        pass
    finally:
        try:
            conn.close()
        except OSError:
            pass


def serve(target_ip: str, port: int = DEFAULT_PORT):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(64)
    print(f"ghpin: 127.0.0.1:{port} → {target_ip}:443", flush=True)
    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            break
        threading.Thread(target=_handle, args=(conn, target_ip), daemon=True).start()


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def ensure_proxy(port: int = DEFAULT_PORT, wait: float = 6.0) -> str | None:
    """确保本地代理在跑，返回 proxy URL。已经在跑就直接返回。"""
    if _port_open(port):
        return f"http://127.0.0.1:{port}"

    ip = pick_ip()
    if not ip:
        return None

    here = os.path.abspath(__file__)
    try:
        kwargs = {"creationflags": 0x00000008} if os.name == "nt" else {"start_new_session": True}
        subprocess.Popen([sys.executable, here, "--ip", ip, "--port", str(port)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, **kwargs)
    except OSError:
        return None

    deadline = time.time() + wait
    while time.time() < deadline:
        if _port_open(port):
            return f"http://127.0.0.1:{port}"
        time.sleep(0.2)
    return None


def main():
    ap = argparse.ArgumentParser(description="把 github.com 钉到指定 IP")
    ap.add_argument("--ip", help="目标 IP（不给就自动探测）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--probe", action="store_true", help="只探测并打印可用 IP")
    a = ap.parse_args()

    if a.probe:
        print(f"缓存/探测结果: {pick_ip(force=True)}")
        return 0

    ip = a.ip or pick_ip()
    if not ip:
        print("找不到可达的 GitHub IP", file=sys.stderr)
        return 1
    try:
        serve(ip, a.port)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
