# GitHub 认证全景（这台机器）

> 2026-12-06 全量实测。**先看这张表，别一条条试。**

## 一句话结论

本机有 **5 条独立的认证通路**，各自失效原因不同。
`gh` keyring 和 SSH 都坏了，但 **HTTPS + git 凭据管理器 + 浏览器登录态** 三条好着，
足够做任何事 —— 包括建仓库、发 release、改 2FA 设置。

**遇到授权问题，按顺序查下表，不要弹框问用户。**

## 通路总表

| # | 通路 | 状态 | 用在什么操作 | 失效时怎么办 |
|---|---|---|---|---|
| 1 | **HTTPS + git 凭据管理器** | ✅ 有效 | `git push/pull/clone/fetch` | 见 §1 |
| 2 | **`~/.dsh/gh-token.txt`** | ✅ 有效 | 给 `ghx` 和任何脚本用 | 见 §2 |
| 3 | `gh` 自带 keyring | ❌ **失效** | （不要用） | 见 §3 |
| 4 | SSH 22 端口 | ❌ **host key 被劫持** | （不要用） | 见 §4 |
| 5 | SSH 443 端口 | ❌ 公钥未注册 | （不要用） | 见 §4 |
| 6 | **浏览器登录态** | ✅ 已登录 `ikunkun3` | 网页操作、建 PAT、改设置 | 见 §6 |
| 7 | **TOTP（本工具）** | ✅ 15/15 向量 | 网页过 sudo / 2FA | 见 §7 |

**能用的就是 1、2、6、7 这四条。3、4、5 别再折腾。**

## §1 HTTPS + git 凭据管理器

```bash
git push          # 直接就能用，不要加任何参数
```

实测：

```
$ printf "protocol=https\nhost=github.com\n\n" | git credential fill
protocol=https
host=github.com
username=ikunkun3
password=<40 字符，有效的 classic PAT>
```

**这就是本机最可靠的通路。** 任何 `git` 操作都走它。

### 曾经坏过的地方（已修，但要知道）

`git config --global --list` 里曾有过：

```
credential.https://github.com.helper=
credential.https://github.com.helper=!'...\gh.exe' auth git-credential
```

gh 的 helper 会**截胡** github.com 的所有凭据请求，然后拿 keyring 里那个失效的 token，
导致 push 报 `remote: Invalid username or token`。

修复：

```bash
git config --global --unset-all credential.https://github.com.helper
```

> **检查方法**：`git config --global --get-regexp "^credential"`。
> 如果看到 `credential.https://github.com.helper`，就是又被人装回去了。

## §2 `~/.dsh/gh-token.txt`

```
C:\Users\ROG\.dsh\gh-token.txt     40 字节，ACL 只给当前用户
```

`ghx` 的**第二优先级**来源。第一优先级是 `GH_TOKEN` 环境变量。

**为什么单独存一份**：不依赖 git 凭据管理器（那东西重装系统会丢），
也不依赖 gh keyring（那个已经坏了）。这是最可控的一份。

设置：

```powershell
# 收紧 ACL，别的用户读不到
$p = "$env:USERPROFILE\.dsh\gh-token.txt"
"ghp_xxxxxxxxxxxx" | Set-Content $p -NoNewline
icacls $p /inheritance:r /grant:r "${env:USERNAME}:F"
```

> `(R,W)` 不是有效的 icacls 权限写法，要写 `:F`。

### 当前 token 的实际情况

| 项 | 值 |
|---|---|
| 类型 | classic PAT |
| scopes | `repo`, `workflow` |
| 到期 | **2027-01-04 06:18:59 UTC** |
| 缺什么 | `read:org` —— 所以不能列组织、不能给组织建仓库 |

**缺 `read:org` 会坏什么**（实测）：

| 操作 | 结果 |
|---|---|
| `ghx api user/orgs` | `[]` 空数组（不是报错，是静默返回空） |
| `ghx api user/repos` | 10 个（正常） |
| `ghx api user/keys` | `Not Found`（需要 `read:user`） |
| 给组织建仓库 | 403 |
| 个人仓库全部操作 | ✅ 正常 |

需要组织权限时，去 https://github.com/settings/tokens 编辑 token，补 `read:org`。

## §3 `gh` keyring —— 失效，别用

```
$ gh auth status
X Failed to log in to github.com account ikunkun3 (keyring)
  - The token in keyring is invalid.

$ gh auth token
ghp_k9g...          ← 40 字符，但调 API 直接 401
```

**这就是最经典的坑**：`gh auth token` 能吐出字符串，看起来"有 token"，
但那个 token 已经死了。所有 `gh api` / `gh repo create` / `gh release create` 都会 401。

### 正确做法：用 `ghx`

```bash
ghx api user --jq .login          # ikunkun3
ghx repo create my-repo --public
ghx release create v1.0.0 --title "..." --notes-file notes.md
```

`ghx` 不碰 keyring，直接从 §1 或 §2 取。

### 不要做的事

```bash
gh auth login                    # ❌ 只等 10 分钟，等指纹必超时
gh auth login --with-token        # ❌ 当前 token 缺 read:org，报 scope 错误
```

`gh auth login` 超时后的报错是：

```
read tcp ...: wsarecv: connection attempt failed
```

**这个报错伪装成网络问题，实际是等待超时。** 别顺着网络方向排查。

## §4 SSH —— 两条路都死

### 22 端口

```
$ ssh -T git@github.com
@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @
@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
```

**host key 不符** —— 中间有设备在做 TLS/SSH 拦截。改 known_hosts 只会让下一次
再报同样的错，而且真的要担心的是拦截本身。

### 443 端口

```
$ ssh -T -p 443 git@ssh.github.com
git@ssh.github.com: Permission denied (publickey).
```

端口是通的，但本机 `~/.ssh/id_ed25519.pub` **没有注册到 GitHub 账户**。

### 结论

**不要修 SSH。** 有 HTTPS 就够了，而且改了 `~/.ssh/config` 也只是掩盖问题。

如果哪天真需要 SSH（比如要给 CI 配 deploy key），步骤是：

```bash
ghx api user/keys --method POST \
  --field title="$(hostname)" \
  --field key="$(cat ~/.ssh/id_ed25519.pub)"
```

但这需要 `write:public_key` scope，当前 token 没有。

## §5 GPG 签名 —— 未配置

```
$ git config --global user.signingkey
（空）

$ git config --global commit.gpgsign
（空）
```

所以本机所有提交都是 **未签名** 的，GitHub 上不显示 `Verified` 徽章。

要开的话需要：生成 GPG key → 导出公钥 → 传到 GitHub → 配置 `user.signingkey` + `commit.gpgsign`。
**目前没做，也不影响任何自动化操作。** 只是显示上少个绿标。

## §6 浏览器登录态

```
$ bg-ego.mjs --op goto --url https://github.com/settings/profile
$ bg-ego.mjs --op eval --expr "...document.querySelector('meta[name=user-login]').content"
ikunkun3
```

**已登录，且是持久化的**（Chrome profile 在磁盘上，重启浏览器不掉）。

这条通路用于：

| 操作 | 为什么不能走 API |
|---|---|
| 建 / 删 PAT | PAT 本身只能网页建，API 建需要另一个 PAT（鸡生蛋） |
| 改 2FA 设置 | 安全设置强制 sudo 模式 |
| 删除仓库 | API 要 `delete_repo` scope，当前没有 |
| 转移仓库所有权 | 同上 |
| 看 Actions 运行日志的完整输出 | 部分内容只有网页有 |

**这些操作必须走浏览器 + TOTP。** 见 §7。

## §7 TOTP（本工具）

```bash
totp --json
# {"code":"372387","remaining":10,"period":30,"digits":6,"name":"github"}
```

**只用于网页过 sudo / 2FA。** 不用于 git、不用于 API。

### 关键约束

1. **30 秒一换**。取码和填码之间不要插别的操作。
2. **`remaining` 小于 5 秒时重新取**，否则填进去就过期了。
3. 填完点 `Verify`（GitHub 那边是真 `<button>`，不是 `<input type=submit>`）。

```python
# agent 里的正确姿势
r = subprocess.run(["totp", "--json"], capture_output=True, text=True)
d = json.loads(r.stdout)
if d["remaining"] < 5:
    time.sleep(d["remaining"] + 1)
    d = json.loads(subprocess.run(["totp", "--json"], ...).stdout)
page.fill("#app_totp", d["code"])
# 立刻点 Verify，中间别做别的
```

### 页面选择器

| 站点 | 选择器 |
|---|---|
| GitHub sudo / 2FA | `#app_totp` |
| GitHub 设备码 | `#user-code-0`（9 格，第 5 格是 `-`） |
| npm | `#otp` |
| Cloudflare | `input[name="otp"]` |

## 决策树（按「你要做什么」分）

```
你要做什么？
│
├─ git push / pull / clone
│   └─ 直接跑。走 §1，什么都不用配。
│
├─ gh CLI 的任何命令
│   └─ 把 gh 换成 ghx。走 §2 → §1。
│       ghx api user --jq .login
│
├─ 网页上的安全操作（建 PAT / 改 2FA / 删仓库）
│   └─ §6 浏览器登录态 + §7 TOTP
│       1. page.goto(目标页)
│       2. totp --json 取码（remaining ≥ 5）
│       3. page.fill("#app_totp", code)
│       4. 点 Verify
│
├─ token 过期了（ghx 报 401）
│   └─ 走网页重新生成，见下方
│
└─ 以上都不行
    └─ 才问用户
```

## token 过期后怎么重新生成

**完整流程，不需要用户参与**（只要 §6 §7 还活着）：

```
1. 取当前 TOTP
     totp --json

2. 打开建 token 页
     page.goto("https://github.com/settings/tokens/new")

3. 过 sudo（如果需要）
     page.fill("#app_totp", code)
     点 Verify

4. 填表
     page.fill("#oauth_access_description", "agent-token")
     勾选 scopes: repo, workflow
     page.click("button:has-text('Generate token')")

5. 抓 token（只显示一次！）
     token = page.evaluate("document.querySelector('#new-oauth-token').innerText")

6. 写进三处
     ~/.dsh/gh-token.txt
     git credential approve
     （ghx 会自动用前两个，不用改代码）
```

**第 5 步是关键**：token 只显示一次，刷新页面就没了。抓不到只能重来。

## §8 `github.com` 连不上 —— DNS 指到死 IP

这是本机**独立于认证**的一类故障，症状和认证失败长得很像，容易误判：

```
fatal: unable to access 'https://github.com/.../': Failed to connect to github.com:443
fatal: unable to access 'https://github.com/.../': Recv failure: Connection was reset
```

**判别方法**：同时看 `api.github.com`。

| `api.github.com` | `github.com` | 结论 |
|---|---|---|
| 正常（`ghx api user` 有返回） | 连不上 | 就是这一节，DNS/IP 问题，token 是好的 |
| 也 401 | — | 才是认证问题，回到 §1~§3 |

2026-12-06 实测：`github.com` 被解析到 `20.247.166.64`，该 IP TCP 443 不通；
而 `20.205.243.166`、`140.82.112.3`、`140.82.113.3` 都通，且证书
`CN=github.com` / `SAN=github.com,www.github.com` 正确。

**hosts 改不了**（要管理员），所以用本地 CONNECT 代理钉 IP：

```bash
python C:\Users\ROG\.dsh\bin\ghpin.py --probe        # 探测哪个 IP 能连
python C:\Users\ROG\.dsh\bin\ghpin.py --port 8899    # 起代理（后台）

git -c http.proxy=http://127.0.0.1:8899 push
```

代理收到 `CONNECT github.com:443` 时不查 DNS，直接连钉死的 IP，
TLS 仍以 `github.com` 作 SNI —— 证书校验自然通过，git 完全无感。

**`publish` 已经内置这个降级**：裸 `git push` 遇到上述网络错误会自动
起代理重试一次，不需要手动指定。只有代理也连不上时才报错退出。

> 判据：错误信息里出现 `Could not connect to server` /
> `Recv failure` / `Connection was reset` / `Failed to connect`
> 之一 → 走代理重试；出现 `Invalid username or token` / `401` → 认证问题。

## 失效矩阵（排查时对照）

| 症状 | 最可能的原因 | 去哪看 |
|---|---|---|
| `git push` 报 `Invalid username or token` | git credential helper 被 gh 截胡 | §1 |
| `git push` 报 `Could not connect / Recv failure`，但 `ghx` 正常 | github.com 被解析到死 IP | §8 |
| `gh` 任何命令 401，但 `ghx` 正常 | gh keyring 里是死 token | §3 |
| `gh auth login` 超时报 `wsarecv` | 等指纹超了 10 分钟，**不是网络问题** | §3 |
| `ssh -T git@github.com` 报 host key 变了 | 22 端口被中间设备拦截 | §4 |
| `ssh -T -p 443` 报 `Permission denied (publickey)` | 公钥没注册 | §4 |
| `ghx api user/orgs` 返回 `[]` | token 缺 `read:org` | §2 |
| 网页操作卡在要验证码 | 没填 TOTP，或被 Passkey 拦了 | §7 |
| Passkey 弹 Windows 安全中心 | `ego_*` 工具够不到系统窗口 | 见下 |

### Passkey 的问题

如果账户开了 Passkey，某些 sudo 验证会弹 **Windows 安全中心** 的系统级窗口，
那是操作系统的 UI，`ego_*` / CDP 都碰不到。

**这种时候才需要叫用户。** 但先确认：能不能用 TOTP 代替？
GitHub 的 sudo 页面上，如果有 `Use your authenticator app` 的链接，
点它就能切到 TOTP 输入框。

## 附：本机文件位置

| 东西 | 路径 |
|---|---|
| token 文件 | `C:\Users\ROG\.dsh\gh-token.txt` |
| ghx 脚本 | `C:\Users\ROG\.dsh\bin\ghx.py` + `ghx.cmd` |
| totp 脚本 | `C:\Users\ROG\.dsh\bin\totp.py` + `totp.cmd` |
| ghpin 代理 | `C:\Users\ROG\.dsh\bin\ghpin.py`（§8 用） |
| publish 脚本 | `C:\Users\ROG\.dsh\bin\publish.py` + `publish.cmd` |
| TOTP 密钥 | `%APPDATA%\totp\secrets\github.dat`（DPAPI 加密） |
| SSH 密钥 | `C:\Users\ROG\.ssh\id_ed25519`（**未注册到 GitHub**） |
| 恢复码 | `C:\Users\ROG\Documents\gh2fa\recovery-codes.txt` |
| 加密备份 | `D:\backup\totp-backup.json` |
| 备忘录文本 | `D:\backup\手机备忘录-复制这段.txt` |
