# ghx —— 带 token 的 gh + 认证诊断

`gh` 的包装器，外加一条 `doctor` 命令看本机全部认证通路。

## 为什么需要

```bash
$ gh auth status
X Failed to log in to github.com account ikunkun3 (keyring)
  - The token in keyring is invalid.

$ gh api user
error: HTTP 401
```

但：

```bash
$ ghx api user --jq .login
ikunkun3
```

因为 git 凭据管理器里存着有效的 token，只是 `gh` 不去那里找。

## 命令

```bash
ghx api user --jq .login
ghx repo create my-repo --public
ghx release create v1.0.0 --title "v1.0.0" --notes-file notes.md
ghx pr list -R owner/repo
ghx repo clone owner/repo          # 也支持拷私有仓库
```

除了命令名从 `gh` 换成 `ghx`，**参数完全一样**。

### 两个诊断命令

```bash
ghx doctor        # 全部通路：4 个 token 来源 + git + SSH + TOTP
ghx whoami        # 只看当前选中的 token：谁、什么 scope、什么时候过期
```

`doctor` 输出：

```
=== GitHub 认证诊断 ===

  ✗ 环境变量           没有
  ✓ token 文件       40 字符  →  ikunkun3
      scope: repo, workflow
      到期:  2027-01-04 06:18:59 UTC
  ~ git 凭据管理器      与前一个相同（40 字符）
  ✗ gh keyring     40 字符  →  HTTP 401 { "message": "Bad credentials", ...

  1 个可用 token。ghx 会按顺序自动选第一个。

=== git 通路 ===
  git: git version 2.56.0.windows.3
=== push 通路实测 ===
  ✓ 匿名 git 读通路正常
=== SSH 通路 ===
  有公钥: C:\Users\ROG\.ssh\id_ed25519.pub
=== TOTP ===
  ✓ 可用
    github               OK         727679  (0s)
```

标记含义：

| 记号 | 意思 |
|---|---|
| `✓` | 能用 |
| `✗` | 坏了 |
| `~` | 与上一行是同一个 token（去重，不算独立来源） |

**看到任何一个 ✓ 就能干活，不用去修 `✗` 的那些。** 坏的通路只在你需要它的特定能力时才要管。

`whoami` 输出：

```
来源: 文件 C:\Users\ROG\.dsh\gh-token.txt
用户: ikunkun3
scope: repo, workflow
到期: 2027-01-04 06:18:59 UTC
```

## token 查找顺序

| # | 来源 | 何时用 |
|---|---|---|
| 1 | `GH_TOKEN` / `GITHUB_TOKEN` 环境变量 | 临时切换账户、CI |
| 2 | `~/.dsh/gh-token.txt` | 长期固定的 token（第一行，`#` 开头算注释） |
| 3 | `git credential fill` | Windows 凭据管理器 / macOS keychain |
| 4 | `gh auth token` | 兜底，可能就是失效的那个 |

想看它用了哪个：

```bash
set GHX_VERBOSE=1     # Windows
export GHX_VERBOSE=1  # bash
```

## 安装

```bash
# 拷到任意 PATH 目录
cp scripts/ghx.py ~/.dsh/bin/ghx.py

# Windows 加个 .cmd 包装
# %USERPROFILE%\.dsh\bin\ghx.cmd:
#   @echo off
#   set PYTHONIOENCODING=utf-8
#   python "%~dp0ghx.py" %*
```

纯标准库，Python 3.8+ 就能跑，不需要 pip install 任何东西。

## 和 totp 的关系

两者解决的是同一类问题的两半：

| 场景 | 工具 |
|---|---|
| 网页要过 sudo 模式 / 2FA | `totp` 取六位数 |
| 命令行要 GitHub 权限 | `ghx` 取 token |
| 不知道哪条坏了 | `ghx doctor` / `totp auth` |

`totp auth` 是 `ghx doctor` 的别名 —— 遇到认证问题的人第一反应是找 `totp`，
所以两个入口都留着。

**agent 遇到授权问题时，先用这两个，不要弹框问用户。**
详细的决策树见 [SKILL.md](../SKILL.md)，完整的通路表见
[github-auth.md](github-auth.md)。

## 连不上 github.com 时

`ghx` 走的是 `api.github.com`，和 `git push` 用的 `github.com` 是两个域名。
所以会出现「ghx 一切正常、push 却连不上」这种看起来矛盾的情况 ——
那是 DNS 问题，不是认证问题。

判别和修复见 [github-auth.md §8](github-auth.md)，工具是
[`scripts/ghpin.py`](../scripts/ghpin.py)（本地 CONNECT 代理，把 github.com 钉到可用 IP）。
