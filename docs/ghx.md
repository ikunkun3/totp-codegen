# ghx —— 带 token 的 gh

`gh` CLI 的 keyring token 经常会失效（重装系统、token 过期、换账户），
但 git 凭据管理器里往往还躺着一份能用的。`ghx` 按顺序找到可用的 token，
塞进 `GH_TOKEN` 再调用 `gh`，绕开 keyring 失效问题。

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

因为凭据管理器里是好的，只是 `gh` 不去看那里。

## 用法

```bash
ghx api user --jq .login
ghx repo create my-repo --public
ghx release create v1.0.0 --title "v1.0.0" --notes-file notes.md
ghx pr list -R owner/repo
```

除了命令名从 `gh` 换成 `ghx`，**参数完全一样**。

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
#   python "%~dp0ghx.py" %*
```

纯标准库，Python 3.8+ 就能跑，不需要 pip install 任何东西。

## 和 totp 的关系

两者解决的是同一类问题的两半：

| 场景 | 工具 |
|---|---|
| 网页要过 sudo 模式 / 2FA | `totp` 取六位数 |
| 命令行要 GitHub 权限 | `ghx` 取 token |

**agent 遇到授权问题时，先用这两个，不要弹框问用户。**
详细的决策树见 [SKILL.md](../SKILL.md) 的「agent 遇到 GitHub 授权，怎么办」章节。
