#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""totp-codegen 的离线测试。

只测不碰磁盘、不碰网络的纯函数 —— 密钥读写依赖 DPAPI/密钥环，CI 上跑不了。
运行：

    python tests/test_totp.py
    # 或
    python -m pytest tests/ -q

不依赖任何第三方库（pytest 有就用，没有也能直接跑）。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import totp as T  # noqa: E402


# ─────────────────────────────────────────────── RFC 6238 官方向量
# https://datatracker.ietf.org/doc/html/rfc6238#appendix-B
# 种子都是 ASCII "12345678901234567890" 的 Base32
RFC_CASES = [
    # (time, digits, period, algo, expected)
    (59, 8, 30, "SHA1", "94287082"),
    (59, 8, 30, "SHA256", "46119246"),
    (59, 8, 30, "SHA512", "90693936"),
    (1111111109, 8, 30, "SHA1", "07081804"),
    (1111111109, 8, 30, "SHA256", "68084774"),
    (1111111109, 8, 30, "SHA512", "25091201"),
    (1111111111, 8, 30, "SHA1", "14050471"),
    (1111111111, 8, 30, "SHA256", "67062674"),
    (1111111111, 8, 30, "SHA512", "99943326"),
    (1234567890, 8, 30, "SHA1", "89005924"),
    (1234567890, 8, 30, "SHA256", "91819424"),
    (1234567890, 8, 30, "SHA512", "93441116"),
    (2000000000, 8, 30, "SHA1", "69279037"),
    (2000000000, 8, 30, "SHA256", "90698825"),
    (2000000000, 8, 30, "SHA512", "38618901"),
    (20000000000, 8, 30, "SHA1", "65353130"),
    (20000000000, 8, 30, "SHA256", "77737706"),
    (20000000000, 8, 30, "SHA512", "47863826"),
]


def test_rfc6238():
    """RFC 6238 附录 B 的全部 18 条向量。"""
    seeds = {
        "SHA1": b"12345678901234567890",
        "SHA256": b"12345678901234567890123456789012",
        "SHA512": b"1234567890123456789012345678901234567890123456789012345678901234",
    }
    bad = []
    for at, digits, period, algo, want in RFC_CASES:
        got = T.totp(seeds[algo], digits=digits, period=period, algo=algo, at=at)
        if got != want:
            bad.append(f"  t={at} {algo}: 期望 {want} 得到 {got}")
    assert not bad, "RFC 6238 向量不匹配：\n" + "\n".join(bad)


def test_b32decode():
    """Base32 解密：大小写、空格、连字符、缺 padding 都要能处理。"""
    ok = [
        ("JBSWY3DPEHPK3PXP", b"Hello!\xde\xad\xbe\xef"),
        ("jbswy3dpehpk3pxp", b"Hello!\xde\xad\xbe\xef"),
        ("JBSW Y3DP EHPK 3PXP", b"Hello!\xde\xad\xbe\xef"),
        ("JBSW-Y3DP-EHPK-3PXP", b"Hello!\xde\xad\xbe\xef"),
        ("JBSWY3DP", b"Hello"),
        ("JBSWY3DPEHPK3PXP====", b"Hello!\xde\xad\xbe\xef"),
    ]
    for s, want in ok:
        got = T.b32decode(s)
        assert got == want, f"{s!r}: 期望 {want!r} 得到 {got!r}"


def test_b32decode_empty():
    """空密钥要报错，不能静默返回空。"""
    for bad in ("", "   ", "----"):
        try:
            T.b32decode(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} 应该抛 ValueError")


def test_parse_input_bare():
    """裸密钥 → 默认 6 位 / 30 秒 / SHA1。"""
    assert T.parse_input("JBSWY3DPEHPK3PXP") == ("JBSWY3DPEHPK3PXP", 6, 30, "SHA1")
    assert T.parse_input("  JBSWY3DPEHPK3PXP  ") == ("JBSWY3DPEHPK3PXP", 6, 30, "SHA1")


def test_parse_input_otpauth():
    """otpauth:// 链接要能抠出 digits / period / algorithm。"""
    url = ("otpauth://totp/GitHub:me?secret=JBSWY3DPEHPK3PXP"
           "&issuer=GitHub&digits=8&period=60&algorithm=SHA256")
    secret, digits, period, algo = T.parse_input(url)
    assert secret == "JBSWY3DPEHPK3PXP"
    assert (digits, period, algo) == (8, 60, "SHA256")


def test_parse_input_otpauth_missing_secret():
    """otpauth 里没 secret 必须报错，不能返回空串。"""
    try:
        T.parse_input("otpauth://totp/x?issuer=y")
    except ValueError:
        return
    raise AssertionError("缺 secret 应该抛 ValueError")


def test_parse_input_otpauth_lowercase():
    """otpauth:// 大小写不敏感。"""
    s, *_ = T.parse_input("OTPAUTH://totp/x?secret=JBSWY3DPEHPK3PXP")
    assert s == "JBSWY3DPEHPK3PXP"


def test_totp_length_and_charset():
    """输出必须是纯数字且长度精确。"""
    for digits in (6, 7, 8, 10):
        code = T.totp(b"secret", digits=digits, at=1700000000)
        assert len(code) == digits, f"digits={digits} 得到 {code!r}"
        assert code.isdigit(), f"{code!r} 含非数字"


def test_totp_leading_zero():
    """高位 0 不能丢 —— RFC 向量 07081804 就是靠 zfill 保住的。"""
    got = T.totp(b"12345678901234567890", digits=8, at=1111111109)
    assert got == "07081804", got
    assert len(got) == 8


def test_totp_stable_within_period():
    """同一周期内的不同时刻必须出同一个码。"""
    base = 1700000000 // 30 * 30
    a = T.totp(b"k", at=base)
    b = T.totp(b"k", at=base + 29)
    c = T.totp(b"k", at=base + 30)
    assert a == b, "同周期应该一样"
    assert a != c, "跨周期应该变"


def test_totp_bytes_and_str_agree():
    """传 bytes 和传 Base32 字符串结果要一致。"""
    raw = b"Hello!\xde\xad\xbe\xef"
    by_str = T.totp("JBSWY3DPEHPK3PXP", at=1700000000)
    by_bytes = T.totp(raw, at=1700000000)
    assert by_str == by_bytes, f"{by_str} != {by_bytes}"


def test_export_import_roundtrip():
    """导出 → 导入必须一字不差，且错密码要拒绝。"""
    accounts = {"github": "JBSWY3DPEHPK3PXP", "npm": "GEZDGNBVGY3TQOJQ"}
    doc = T.export_backup(accounts, "correct horse battery staple")
    assert doc["format"] == T.BACKUP_FORMAT
    for k in ("kdf", "nonce", "ciphertext", "tag"):
        assert k in doc, f"备份缺字段 {k}"

    back = T.import_backup(doc, "correct horse battery staple")
    assert back["accounts"] == accounts, f"往返不一致: {back}"

    try:
        T.import_backup(doc, "wrong password")
    except ValueError:
        return
    raise AssertionError("错密码应该抛 ValueError")


def test_no_plaintext_in_backup():
    """备份密文里不能出现明文密钥。"""
    doc = T.export_backup({"github": "JBSWY3DPEHPK3PXP"}, "pw")
    blob = doc["ciphertext"].lower()
    assert "jbswy3dpehpk3pxp" not in blob, "明文泄漏"
    assert "github" not in blob, "账号名泄漏"


def test_backup_differs_each_time():
    """每次导出的 nonce 不同，密文也就不同（不能是定值）。"""
    a = T.export_backup({"x": "JBSWY3DPEHPK3PXP"}, "pw")
    b = T.export_backup({"x": "JBSWY3DPEHPK3PXP"}, "pw")
    assert a["nonce"] != b["nonce"], "nonce 重复"
    assert a["ciphertext"] != b["ciphertext"], "密文重复"


def test_tampered_backup_rejected():
    """改一个字节密文，HMAC 必须拦住。"""
    import base64
    doc = T.export_backup({"x": "JBSWY3DPEHPK3PXP"}, "pw")
    ct = bytearray(base64.b64decode(doc["ciphertext"]))
    ct[0] ^= 0xFF
    doc["ciphertext"] = base64.b64encode(bytes(ct)).decode()
    try:
        T.import_backup(doc, "pw")
    except ValueError:
        return
    raise AssertionError("篡改的备份应该被拒")


def test_format_constants():
    """格式版本号别手滑改掉，老备份靠它识别。"""
    assert T.BACKUP_FORMAT == "totp-backup/1"
    assert T.KDF_ITERS >= 100_000, "KDF 迭代次数太低"


# ─────────────────────────────────────────────── 迷你 runner
def main():
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    ok = bad = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok   {name}")
            ok += 1
        except AssertionError as e:
            print(f"  FAIL {name}\n       {e}")
            bad += 1
        except Exception as e:                                   # noqa: BLE001
            print(f"  ERR  {name}: {type(e).__name__}: {e}")
            bad += 1
    print(f"\n{ok} passed, {bad} failed, {len(tests)} total")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
