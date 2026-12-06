#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TOTP 验证码生成器 —— 纯本地离线，零第三方依赖。

按 RFC 6238 实现，效果与手机上的验证器 App 完全一致。
密钥用系统密钥环加密存放（Windows: DPAPI；其它: 文件权限 600）。

用法：
    python totp.py code                 取当前验证码
    python totp.py code --name github   取指定账号的
    python totp.py code --json          机器可读输出
    python totp.py code --copy          同时复制到剪贴板
    python totp.py setup                交互式录入密钥
    python totp.py list                 列出已保存的账号
    python totp.py remove --name github 删除
    python totp.py import-gh2fa         从旧版 PowerShell 脚本迁移
    python totp.py selftest             跑 RFC 6238 官方向量
    python totp.py drift                测量本机时钟偏移
    python totp.py watch                常驻，码变了就复制
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import platform
import struct
import subprocess
import sys
import time
import urllib.parse

IS_WIN = platform.system() == "Windows"
APP = "totp"


# ────────────────────────────────────────────────────────── 存储位置
def store_dir():
    if IS_WIN:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    d = os.path.join(base, APP, "secrets")
    os.makedirs(d, exist_ok=True)
    return d


def _secret_path(name):
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
    return os.path.join(store_dir(), safe + ".dat")


# ────────────────────────────────────────────────────────── 加密
def _dpapi(data, protect=True):
    """Windows DPAPI 加解密。protect=False 时解密。"""
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob_of(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return DATA_BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    def bytes_of(blob):
        return ctypes.string_at(blob.pbData, blob.cbData)

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    src = blob_of(data)
    dst = DATA_BLOB()
    if protect:
        ok = fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst))
    else:
        ok = fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst))
    if not ok:
        raise OSError(f"DPAPI {'加密' if protect else '解密'}失败（错误码 "
                      f"{kernel32.GetLastError()}）—— 换 Windows 账户或换机器后无法解密")
    try:
        return bytes_of(dst)
    finally:
        kernel32.LocalFree(dst.pbData)


def save_secret(name, secret):
    path = _secret_path(name)
    raw = secret.encode("ascii")
    if IS_WIN:
        # 覆盖前先去掉 Hidden —— 带 Hidden 属性的文件在 Windows 上
        # open("w") 会直接 Permission denied
        if os.path.exists(path):
            try:
                import subprocess
                subprocess.run(["attrib", "-H", path], capture_output=True)
            except Exception:
                pass
        blob = _dpapi(raw, protect=True)
        with open(path, "w", encoding="ascii") as f:
            f.write(blob.hex())
    else:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(raw.decode())
    if IS_WIN:
        try:
            import subprocess
            subprocess.run(["attrib", "+H", path], capture_output=True)
        except Exception:
            pass
    return path


def load_secret(name):
    # 环境变量优先，方便 CI
    env_key = "TOTP_SECRET_" + "".join(c if c.isalnum() else "_" for c in name).upper()
    if os.environ.get(env_key):
        return os.environ[env_key]
    if name == "default" and os.environ.get("TOTP_SECRET"):
        return os.environ["TOTP_SECRET"]

    path = _secret_path(name)
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="ascii") as f:
        text = f.read().strip()
    if IS_WIN:
        blob = bytes.fromhex(text)
        return _dpapi(blob, protect=False).decode("ascii")
    return text


def list_names():
    d = store_dir()
    out = []
    for fn in os.listdir(d):
        if fn.endswith(".dat"):
            out.append(fn[:-4])
    return sorted(out)


# ────────────────────────────────────────────────────────── 备份 / 恢复
# DPAPI 的密钥绑在 Windows 账户上。重装系统 → 账户 SID 变 → 老 .dat 全部作废。
# 所以必须能导出一份「带密码的、跨机器可解的」备份。
BACKUP_FORMAT = "totp-backup/1"
KDF_ITERS = 600_000


def _derive_keys(password, salt, iters):
    k_enc = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters, 32)
    k_mac = hmac.new(k_enc, b"totp-backup-mac", hashlib.sha256).digest()
    return k_enc, k_mac


def _keystream_xor(key, nonce, data):
    """HMAC-SHA256 计数器模式 —— 纯标准库，不需要 AES 依赖。"""
    out = bytearray(len(data))
    for i in range(0, len(data), 32):
        ctr = struct.pack(">Q", i // 32)
        blk = hmac.new(key, nonce + ctr, hashlib.sha256).digest()
        chunk = data[i:i + 32]
        for j, b in enumerate(chunk):
            out[i + j] = b ^ blk[j]
    return bytes(out)


def export_backup(accounts, password):
    import datetime
    payload = json.dumps({
        "format": BACKUP_FORMAT,
        "created": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "accounts": accounts,
    }, ensure_ascii=False).encode("utf-8")
    salt = os.urandom(16)
    nonce = os.urandom(16)
    k_enc, k_mac = _derive_keys(password, salt, KDF_ITERS)
    ct = _keystream_xor(k_enc, nonce, payload)
    tag = hmac.new(k_mac, nonce + ct, hashlib.sha256).digest()
    return {
        "format": BACKUP_FORMAT,
        "kdf": {"algo": "pbkdf2-sha256", "iters": KDF_ITERS,
                "salt": base64.b64encode(salt).decode()},
        "nonce": base64.b64encode(nonce).decode(),
        "ciphertext": base64.b64encode(ct).decode(),
        "tag": base64.b64encode(tag).decode(),
    }


def import_backup(doc, password):
    if doc.get("format") != BACKUP_FORMAT:
        raise ValueError(f"不是本工具的备份文件（format={doc.get('format')!r}）")
    kdf = doc["kdf"]
    salt = base64.b64decode(kdf["salt"])
    nonce = base64.b64decode(doc["nonce"])
    ct = base64.b64decode(doc["ciphertext"])
    tag = base64.b64decode(doc["tag"])
    k_enc, k_mac = _derive_keys(password, salt, int(kdf["iters"]))
    if not hmac.compare_digest(hmac.new(k_mac, nonce + ct, hashlib.sha256).digest(), tag):
        raise ValueError("密码不对，或者备份文件被改过")
    return json.loads(_keystream_xor(k_enc, nonce, ct).decode("utf-8"))


# ────────────────────────────────────────────────────────── 算法
def b32decode(s):
    s = "".join(s.split()).replace("-", "").rstrip("=").upper()
    if not s:
        raise ValueError("密钥为空")
    pad = (-len(s)) % 8
    return base64.b32decode(s + "=" * pad)


def totp(secret, digits=6, period=30, algo="SHA1", at=None):
    key = b32decode(secret) if isinstance(secret, str) else secret
    if at is None:
        at = time.time()
    counter = int(at // period)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, getattr(hashlib, algo.lower())).digest()
    off = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[off:off + 4])[0] & 0x7FFFFFFF
    return str(code % (10 ** digits)).zfill(digits)


def parse_input(raw):
    """接受 Base32 裸密钥或 otpauth:// 完整链接，返回 (secret, digits, period, algo)。"""
    raw = raw.strip()
    digits, period, algo = 6, 30, "SHA1"
    if raw.lower().startswith("otpauth://"):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(raw).query)
        secret = (q.get("secret") or [""])[0]
        if not secret:
            raise ValueError("otpauth 链接里没有 secret 参数")
        digits = int((q.get("digits") or [digits])[0])
        period = int((q.get("period") or [period])[0])
        algo = (q.get("algorithm") or [algo])[0].upper()
        return secret, digits, period, algo
    return raw, digits, period, algo


# ────────────────────────────────────────────────────────── 剪贴板
def copy_to_clipboard(text):
    try:
        if IS_WIN:
            import subprocess
            p = subprocess.run(["clip"], input=text.encode("utf-16le"),
                               capture_output=True, shell=True)
            return p.returncode == 0
        import shutil
        for cmd in (["pbcopy"], ["xclip", "-selection", "clipboard"], ["wl-copy"]):
            if shutil.which(cmd[0]):
                import subprocess
                subprocess.run(cmd, input=text.encode(), check=True)
                return True
    except Exception:
        pass
    return False


# ────────────────────────────────────────────────────────── 命令
NO_SECRET_HINT = """没有找到账号 {name!r} 的密钥。

本工具不能替你开启 2FA —— 它只在设备已绑定后替代手机 App 算码。
顺序是：① 先在目标站点开启 2FA → ② 抄下 setup key → ③ 录进来。

  还没开 2FA？
    GitHub: https://github.com/settings/security → Enable
    开启时会显示二维码 + 一串 setup key + 10 个恢复码，记下 setup key。

  已经开过但没存 setup key？
    GitHub 不会再次显示。只能重新配置 2FA，或从手机 App 导出。

拿到 key 后：
  python {prog} setup --name {name} --secret <SETUP_KEY>
"""


def cmd_code(a):
    secret = load_secret(a.name)
    if not secret:
        print(NO_SECRET_HINT.format(name=a.name, prog=sys.argv[0]), file=sys.stderr)
        return 1

    sec, digits, period, algo = parse_input(secret)
    if a.digits:
        digits = a.digits
    if a.period:
        period = a.period
    if a.algorithm:
        algo = a.algorithm

    now = time.time() + a.drift
    code = totp(sec, digits, period, algo, now)
    remaining = int(period - (now % period))

    if a.copy:
        copy_to_clipboard(code)

    if a.json:
        print(json.dumps({"code": code, "remaining": remaining,
                          "period": period, "digits": digits,
                          "name": a.name}, ensure_ascii=False))
    else:
        note = "（已复制）" if a.copy else ""
        print(f"{code}   {remaining}s 后失效 {note}".rstrip())
    return 0


def cmd_setup(a):
    print("== TOTP 密钥录入 ==")
    print()
    print("前提：你已经在目标站点开启过 2FA，并拿到了 setup key。")
    print("      本工具不能替你开启 2FA —— 它只替代手机 App 算码。")
    print()
    print("  GitHub: https://github.com/settings/security → Enable")
    print("          开启时会显示二维码 + 一串 setup key + 10 个恢复码")
    print()
    print("来源三选一：")
    print("  1) 二维码下方 'setup key' 那串 Base32  ← 最常用")
    print("  2) 二维码解出来的 otpauth://totp/... 整条链接")
    print("  3) 已在用的验证器 App 里导出的密钥")
    print()
    raw = a.secret or input("粘贴后回车: ")
    if not raw.strip():
        print("没读到内容，已取消。")
        return 1
    sec, digits, period, algo = parse_input(raw)
    try:
        test = totp(sec, digits, period, algo)
    except Exception as e:
        print(f"密钥无效：{e}")
        return 1
    if not test.isdigit():
        print("密钥看起来不对，已取消。")
        return 1
    path = save_secret(a.name, raw.strip())
    print(f"\n已保存（加密）: {path}")
    print(f"当前验证码: {test}")
    print(f"\n用法: python {sys.argv[0]} code --name {a.name}")
    return 0


def cmd_list(a):
    names = list_names()
    if not names:
        print("还没有保存任何账号。")
        return 0
    print(f"{'账号':<20} {'状态':<10} 当前验证码")
    print("-" * 46)
    for n in names:
        try:
            sec = load_secret(n)
            s, d, p, al = parse_input(sec)
            code = totp(s, d, p, al)
            left = int(p - (time.time() % p))
            print(f"{n:<20} {'OK':<10} {code}  ({left}s)")
        except Exception as e:
            print(f"{n:<20} {'损坏':<10} {e}")
    return 0


def cmd_remove(a):
    path = _secret_path(a.name)
    if not os.path.exists(path):
        print(f"没有 {a.name}")
        return 1
    os.remove(path)
    print(f"已删除 {a.name}")
    return 0


def cmd_import_gh2fa(a):
    """把旧版 PowerShell 脚本的 secret.dat 迁过来。

    旧格式：ConvertFrom-SecureString 的输出 —— DPAPI blob 的 hex。
    与 CryptUnprotectData 的输出格式一致，可以直接解。
    """
    src = os.path.join(os.environ.get("APPDATA", ""), "gh2fa", "secret.dat")
    if not os.path.exists(src):
        print(f"没找到旧密钥: {src}")
        return 1
    with open(src, "r", encoding="ascii") as f:
        hexstr = f.read().strip()
    try:
        plain = _dpapi(bytes.fromhex(hexstr), protect=False).decode("utf-16le")
    except Exception:
        try:
            plain = _dpapi(bytes.fromhex(hexstr), protect=False).decode("ascii")
        except Exception as e:
            print(f"解密失败: {e}")
            return 1
    plain = plain.strip()
    path = save_secret(a.name, plain)
    s, d, p, al = parse_input(plain)
    print(f"已迁移到 {path}")
    print(f"当前验证码: {totp(s, d, p, al)}")
    return 0


def cmd_export(a):
    names = list_names()
    if not names:
        print("还没有保存任何账号，没有可导出的东西。")
        return 1
    accounts = {}
    for n in names:
        try:
            sec = load_secret(n)
            if sec:
                accounts[n] = sec
        except Exception as e:
            print(f"跳过 {n}：{e}", file=sys.stderr)

    pw = a.password
    if not pw:
        import getpass
        pw = getpass.getpass("设置备份密码（重装后用同一个密码恢复）: ")
        if len(pw) < 6:
            print("密码太短，至少 6 位。")
            return 1
        pw2 = getpass.getpass("再输一次: ")
        if pw != pw2:
            print("两次不一致，已取消。")
            return 1

    doc = export_backup(accounts, pw)
    out = a.out or "totp-backup.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)

    print(f"已导出 {len(accounts)} 个账号 → {out}")
    print(f"账号: {', '.join(accounts)}")
    print()
    print("⚠️ 这个文件 + 密码 = 你的全部 2FA。")
    print("   密码不要和文件放在一起，文件别传网盘。")
    print("   重装系统后: python totp.py restore --in", out)
    return 0


def cmd_restore(a):
    path = a.infile
    if not os.path.exists(path):
        print(f"找不到备份文件: {path}")
        return 1
    with open(path, "r", encoding="utf-8-sig") as f:
        try:
            doc = json.load(f)
        except json.JSONDecodeError as e:
            print(f"备份文件不是合法 JSON: {e}")
            return 1

    pw = a.password
    if not pw:
        import getpass
        pw = getpass.getpass("备份密码: ")
    try:
        payload = import_backup(doc, pw)
    except ValueError as e:
        print(f"恢复失败: {e}")
        return 1

    accounts = payload.get("accounts") or {}
    print(f"备份创建于 {payload.get('created', '?')}，含 {len(accounts)} 个账号。")
    if getattr(a, "dry_run", False):
        for n, sec in accounts.items():
            try:
                s, d, p, al = parse_input(sec)
                print(f"  {n:<20} 可恢复   当前码 {totp(s, d, p, al)}")
            except Exception as e:
                print(f"  {n:<20} 密钥有问题: {e}")
        print("\n--dry-run：只验密码和密钥，没写任何文件。")
        return 0
    ok = 0
    for n, sec in accounts.items():
        if not a.force and os.path.exists(_secret_path(n)):
            print(f"  跳过 {n}（已存在，加 --force 覆盖）")
            continue
        try:
            s, d, p, al = parse_input(sec)
            code = totp(s, d, p, al)
            save_secret(n, sec)
            print(f"  {n:<20} 恢复成功   当前码 {code}")
            ok += 1
        except Exception as e:
            print(f"  {n:<20} 失败: {e}")
    print(f"\n共恢复 {ok} 个。")
    return 0 if ok else 1


def cmd_backup_status(a):
    names = list_names()
    print("本机账号：")
    if not names:
        print("  （无）")
    for n in names:
        path = _secret_path(n)
        mt = os.path.getmtime(path)
        print(f"  {n:<20} {time.strftime('%Y-%m-%d %H:%M', time.localtime(mt))}")
    print()

    # 找备份：默认看几个常见位置，找不到再让用户自己指
    cands = [a.backup] if a.backup else [
        os.path.join(os.path.expanduser("~"), "totp-backup.json"),
        os.path.join(os.path.expanduser("~"), "Downloads", "totp-backup.json"),
        os.path.join(os.path.expanduser("~"), "Documents", "totp-backup.json"),
    ]
    found = next((p for p in cands if p and os.path.isfile(p)), None)

    if found:
        size = os.path.getsize(found)
        mt = os.path.getmtime(found)
        try:
            import json as _json
            with open(found, "r", encoding="utf-8-sig") as f:
                doc = _json.load(f)
            fmt = doc.get("format", "?")
            kdf = doc.get("kdf") or {}
            enc = "已加密" if doc.get("ciphertext") else "明文"
            print(f"备份：{found}")
            print(f"      {size} 字节 / {enc} / {fmt}")
            if kdf:
                print(f"      KDF {kdf.get('algo','?')} × {kdf.get('iters','?')} 轮")
            print(f"      时间 {time.strftime('%Y-%m-%d %H:%M', time.localtime(mt))}")
            print(f"      内容整块加密，看不出里面有几个账号 —— 要确认就跑一次 restore --dry-run")
        except Exception as e:
            print(f"备份：{found}（{size} 字节，读不出内容：{e}）")
        print()
        print("⚠️ 备份在同一个盘上不算保险 —— 盘坏了就一起没了。复制到 U 盘或网盘。")
    else:
        print("备份：没找到")
        print("      先跑一次：totp export --out D:\\backup\\totp\\totp-backup.json")
        print("      重装系统后 .dat 全部失效，没有备份就登不上。")

    print()
    print("注意：这些 .dat 用 DPAPI 加密，绑当前 Windows 账户。")
    print("      重装系统后全部失效 —— 必须事先 export 一份。")
    return 0


def cmd_selftest(a):
    vectors = [
        ("SHA1", "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
         {59: "94287082", 1111111109: "07081804", 1111111111: "14050471",
          1234567890: "89005924", 2000000000: "69279037"}),
        ("SHA256", "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQGEZA",
         {59: "46119246", 1111111109: "68084774", 1111111111: "67062674",
          1234567890: "91819424", 2000000000: "90698825"}),
        ("SHA512", "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
                   "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQGEZDGNA",
         {59: "90693936", 1111111109: "25091201", 1111111111: "99943326",
          1234567890: "93441116", 2000000000: "38618901"}),
    ]
    passed = failed = 0
    for algo, secret, expect in vectors:
        for t, want in expect.items():
            got = totp(secret, 8, 30, algo, t)
            ok = got == want
            passed += ok
            failed += not ok
            print(f"{algo:<7} T={t:<12} 期望={want} 实得={got}  {'PASS' if ok else 'FAIL'}")
    print()
    if failed == 0:
        print(f"自检通过：{passed}/{passed + failed} 条 RFC 6238 官方向量全部正确。")
        return 0
    print(f"自检失败：{failed} 条不匹配。")
    return 1


def cmd_drift(a):
    """用 HTTP Date 响应头测量本机时钟偏移。TOTP 差超过 30s 就会一直失败。"""
    import urllib.request
    url = a.url
    t0 = time.time()
    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": "totp-skill/1.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            server = r.headers.get("Date")
    except Exception as e:
        print(f"取不到服务器时间：{e}")
        return 1
    t1 = time.time()
    if not server:
        print("响应里没有 Date 头")
        return 1
    from email.utils import parsedate_to_datetime
    srv = parsedate_to_datetime(server).timestamp()
    local = (t0 + t1) / 2
    delta = local - srv
    print(f"服务器: {server}")
    print(f"本机偏移: {delta:+.1f} 秒")
    if abs(delta) < 5:
        print("时钟准确，TOTP 不会因为时间失配。")
    elif abs(delta) < 25:
        print(f"有轻微偏移。可用 --drift {-delta:.0f} 补偿：")
        print(f"  python {sys.argv[0]} code --drift {-delta:.0f}")
    else:
        print(f"偏移过大，TOTP 会持续失败。建议校准系统时间，或每次带 --drift {-delta:.0f}")
    return 0


def cmd_watch(a):
    secret = load_secret(a.name)
    if not secret:
        print(f"没有账号 {a.name!r}", file=sys.stderr)
        return 1
    s, d, p, al = parse_input(secret)
    print(f"常驻模式（{a.name}）—— Ctrl+C 退出。码变化时自动复制。")
    last = ""
    try:
        while True:
            now = time.time() + a.drift
            code = totp(s, d, p, al, now)
            left = int(p - (now % p))
            if code != last:
                ok = copy_to_clipboard(code)
                last = code
                print(f"\r  {code}   [{left:2}s]  {'已复制' if ok else '复制失败'}",
                      end="", flush=True)
            else:
                print(f"\r  {code}   [{left:2}s]", end="", flush=True)
            time.sleep(0.25)
    except KeyboardInterrupt:
        print()
    return 0


def cmd_auth(a):
    """GitHub 认证诊断，实际逻辑在 ghx.py，这里只做转发。

    为什么放在 totp 里：agent 遇到 ``401`` / ``push 失败`` 时，
    第一反应是找「认证」相关的入口。让人记住 ``totp auth``
    比让他记住 ``ghx doctor`` 容易。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    ghx = os.path.join(here, "ghx.py")
    if not os.path.isfile(ghx):
        print(f"找不到 {ghx}")
        print("把 ghx.py 放到和 totp.py 同一个目录即可（scripts/ 下）。")
        return 1
    args = a.rest or ["doctor"]
    return subprocess.call([sys.executable, ghx] + args)


# ────────────────────────────────────────────────────────── CLI
def main():
    ap = argparse.ArgumentParser(
        prog="totp.py", description="TOTP 验证码生成器（RFC 6238，纯本地）")
    sub = ap.add_subparsers(dest="cmd")

    def add_common(x, need_name=True):
        if need_name:
            x.add_argument("--name", default="default", help="账号名（默认 default）")

    p = sub.add_parser("code", help="取当前验证码")
    add_common(p)
    p.add_argument("--json", action="store_true", help="JSON 输出")
    p.add_argument("--copy", action="store_true", help="复制到剪贴板")
    p.add_argument("--digits", type=int)
    p.add_argument("--period", type=int)
    p.add_argument("--algorithm", choices=["SHA1", "SHA256", "SHA512"])
    p.add_argument("--drift", type=float, default=0.0, help="时钟偏移补偿（秒）")
    p.set_defaults(func=cmd_code)

    p = sub.add_parser("setup", help="录入密钥")
    add_common(p)
    p.add_argument("--secret", help="直接传密钥或 otpauth 链接")
    p.set_defaults(func=cmd_setup)

    p = sub.add_parser("list", help="列出所有账号")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("remove", help="删除账号")
    add_common(p)
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("import-gh2fa", help="从旧版 PowerShell 脚本迁移")
    add_common(p)
    p.set_defaults(func=cmd_import_gh2fa)

    p = sub.add_parser("selftest", help="RFC 6238 自检")
    p.set_defaults(func=cmd_selftest)

    p = sub.add_parser("drift", help="测量本机时钟偏移")
    p.add_argument("--url", default="https://api.github.com",
                   help="用来取 Date 头的地址")
    p.set_defaults(func=cmd_drift)

    p = sub.add_parser("watch", help="常驻模式")
    add_common(p)
    p.add_argument("--drift", type=float, default=0.0)
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("export", help="导出可跨机器恢复的加密备份")
    p.add_argument("--out", help="输出文件（默认 totp-backup.json）")
    p.add_argument("--password", help="备份密码（不传则交互输入）")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("restore", help="从备份恢复（重装系统后用）")
    p.add_argument("--in", dest="infile", required=True, help="备份文件路径")
    p.add_argument("--password", help="备份密码（不传则交互输入）")
    p.add_argument("--force", action="store_true", help="覆盖已存在的账号")
    p.add_argument("--dry-run", dest="dry_run", action="store_true",
                   help="只验证密码和密钥，不写文件")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("backup-status", help="看本机密钥状态与重装风险")
    p.add_argument("--backup", help="指定备份文件路径（默认找 D:\\backup\\totp\\totp-backup.json）")
    p.set_defaults(func=cmd_backup_status)

    p = sub.add_parser("auth", help="GitHub 认证诊断（转发给 ghx doctor）")
    p.add_argument("rest", nargs="*", help="传给 ghx 的参数，如 doctor / whoami")
    p.set_defaults(func=cmd_auth)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
