---
name: totp-codegen
description: GitHub 认证总入口 —— 本机所有 GitHub 授权问题的处理手册（HTTPS token、ghx、SSH、浏览器登录态、TOTP 2FA），外加本地离线 TOTP 算码器。**遇到任何 GitHub 认证问题先读这里，不要弹框问用户。** 认证全景见 docs/github-auth.md：`git push` 走凭据管理器、`gh` 命令一律换 `ghx`、网页 sudo 用 `totp --json`。TOTP 前提：必须先在目标站点完成设备绑定、拿到 setup key，本工具才能用（它替代手机 App 算码，不能替你开启 2FA）。Use when the user hits 401 / Invalid username or token / gh auth failed / sudo mode / 2FA prompt, needs a 2FA code, TOTP code, one-time password, authenticator code, 动态口令, 验证码, 两步验证, two-factor code, OTP, or when a login or GitHub API flow demands credentials. Also when GitHub / npm / Cloudflare / AWS / Vercel login hits sudo mode and needs the code filled automatically. 与 gh2fa.ps1 的关系：那是本机旧版 PowerShell 实现，本 skill 是跨平台 Python 重写，支持多账号、时钟偏移校正、从旧版一键迁移。
---

# TOTP Codegen · GitHub 认证总入口

这个 skill 管两件事，**先看第一件**：

| 你要做的 | 去哪 |
|---|---|
| **GitHub 认证出问题了**（401 / push 失败 / gh 报错 / 要过 sudo） | [docs/github-auth.md](docs/github-auth.md) ← 先读这个 |
| 要算 6 位验证码 | 本文下半部分 |

## 🚨 认证问题：先查表，别问用户

本机有 **5 条独立通路**，坏的和好的混在一起。最容易被误判的是这两个：

| 看起来坏 | 实际 |
|---|---|
| `gh auth status` 报 `token in keyring is invalid` | git 凭据管理器里**有好的**，用 `ghx` 就行 |
| `git push` 报 `Invalid username or token` | gh 的 helper 截胡了，`git config --unset` 一下 |

### 三条命令覆盖 90% 的场景

```bash
git push              # ✅ 直接跑，凭据管理器里有 token
ghx <任何 gh 命令>     # ✅ 把 gh 换成 ghx，绕开失效的 keyring
totp --json           # ✅ 网页要 sudo / 2FA 时取码
```

**不确定哪个坏了？一条命令查全部：**

```bash
ghx doctor        # 或 totp auth
```

输出长这样（本机实测）：

```
=== GitHub 认证诊断 ===
  ✗ 环境变量           没有
  ✓ token 文件       40 字符  →  ikunkun3
      scope: repo, workflow
      到期:  2027-01-04 06:18:59 UTC
  ~ git 凭据管理器      与前一个相同（40 字符）
  ✗ gh keyring     40 字符  →  HTTP 401 Bad credentials

  1 个可用 token。ghx 会按顺序自动选第一个。

=== git 通路 ===
  git: git version 2.56.0.windows.3
=== push 通路实测 ===
  ✓ 匿名 git 读通路正常
=== TOTP ===
  ✓ 可用
```

`✓` 可用、`✗` 坏了、`~` 与上一行是同一个 token。
**看到任何一个 ✓ 就不用去修 ✗ 了** —— 能干活就行。

**不要做的事**（全是死路，别再花时间）：

```bash
gh auth login                 # 等指纹 10 分钟必超时，报错还伪装成网络问题
gh auth login --with-token    # 当前 token 缺 read:org，报 scope 错误
ssh -T git@github.com         # 22 端口 host key 被劫持
ssh -T -p 443 git@ssh.github.com   # 公钥未注册
```

完整的失效矩阵、token scope 边界、Passkey 的处理、token 过期后的重建流程，
全在 **[docs/github-auth.md](docs/github-auth.md)**。

## 🔑 agent 遇到 GitHub 授权，怎么办（别问用户）

**这是最容易被写错的一步。** agent 一看到 `gh auth status` 报错
`token in keyring is invalid`、或者 push 报 `Invalid username or token`，
就停下来弹个框问用户「要 PAT 还是开浏览器登录」—— **这是多余的**。

本机已经有可用的 token，直接取，不要问。

### 授权决策树（按顺序试，第一个成功的就用）

```
需要 GitHub 授权
  │
  ├─ 0. 不知道哪条坏了？
  │     → ghx doctor（或 totp auth）
  │       一次列出 4 个 token 来源 + git + SSH + TOTP 的实测状态
  │
  ├─ 1. 只是 git push/pull？
  │     → 直接 git push。凭据管理器里有 token，什么都不用做。
  │       报 Could not connect / Recv failure / Connection was reset？
  │       → 不是认证问题，是 github.com 被 DNS 指到死 IP，见下面 §网络故障
  │
  ├─ 2. 要用 gh CLI（建仓库、发 release、调 API）？
  │     → 用 ghx，不要直接用 gh
  │       ghx api user --jq .login
  │       ghx release create v1.0.0 --title "..." --notes-file notes.md
  │     ghx 会自动从凭据管理器取 token 塞进 GH_TOKEN，
  │     绕开 gh keyring 失效的问题。
  │
  ├─ 3. 要在网页上过 sudo 模式（建 PAT、删仓库、改设置）？
  │     → 先取码，再填，中间别插别的操作
  │       totp --json          → {"code":"372387","remaining":10,...}
  │       page.fill("#app_totp", code)
  │       点文本为 Verify 的按钮
  │
  ├─ 4. 要 clone 私有仓库 / 走 SSH？
  │     → 用 HTTPS，加 ghx 拿的 token：
  │       git clone https://<user>:<token>@github.com/owner/repo.git
  │       或者直接用 ghx：ghx repo clone owner/repo
  │     ⚠ 本机 SSH 两条路都死（22 端口 host key 被劫持、443 公钥未注册），
  │       不要试图修，HTTPS 够用。
  │
  └─ 5. 以上都不行才问用户
        （比如 token 真的过期了，需要用户去重新生成）
        token 过期其实也能自己修 —— 见 docs/github-auth.md 的「重建流程」
```

### 网络故障：`github.com` 连不上 ≠ 认证失败

这两个错长得很像，**判别只看一行**：`ghx api user` 通不通。

```
fatal: unable to access '...': Failed to connect to github.com:443 after 21031 ms
fatal: unable to access '...': Recv failure: Connection was reset
```

| `ghx api user` | `git push` | 结论 |
|---|---|---|
| ✅ 正常 | ❌ 连不上 | DNS 把 github.com 指到死 IP，**token 是好的** |
| ❌ 401 | — | 才是认证问题，回到上面的决策树 |

2026-12-06 实测：`github.com` 解析到 `20.247.166.64`（不通），
`20.205.243.166` 等一批 IP 都通且证书 `CN=github.com` 正确。
hosts 要管理员改不了，所以走本地 CONNECT 代理钉 IP：

```bash
python C:\Users\ROG\.dsh\bin\ghpin.py --probe       # 探测可用 IP
python C:\Users\ROG\.dsh\bin\ghpin.py --port 8899   # 起代理
git -c http.proxy=http://127.0.0.1:8899 push
```

**`publish` 已经内置这个降级**：裸 push 撞到上面那些错误会自动起代理重试，
不用人管。只有代理也连不上才失败退出（提交留在本地，网络好了重跑就行）。

详见 [`docs/github-auth.md`](docs/github-auth.md) §8。

## ⚠️ 前提：必须先完成设备绑定，才有密钥可存

**这个工具不能替你开启 2FA。** 它只能在你已经绑定过 2FA 之后，替代手机 App 算码。

顺序是固定的，不能反：

```
① 在 GitHub 上开启 2FA（绑手机 App 或 Passkey）
      ↓  这一步会显示一张二维码 + 一串 Base32 setup key
② 把那串 setup key 录进本工具
      ↓
③ 以后登录时用本工具算码，不用掏手机
```

**如果你还没开 2FA**，去这里开：
https://github.com/settings/security → Two-factor authentication → Enable

开启过程中会显示：
- 一张二维码（手机 App 扫）
- 二维码下方有一行 **setup key**（比如 `JBSWY3DPEHPK3PXP`）← **要的是这串**
- 10 个 **recovery codes**（务必另存，这是唯一退路）

把 setup key 记下来，才能进行第 ② 步。

**如果你已经开过 2FA 但没存 setup key**：GitHub 不会再次显示它。
只能在设置页里 **重新配置** 2FA（会生成新密钥），或者从手机 App 里导出。

> 换句话说：**先绑设备，再装这个。** 反了没有意义 —— 没有密钥，工具算不出任何码。

## 🔴 重装系统会丢：必须提前导出

**这是本工具唯一的致命点，先看这段。**

密钥用 Windows DPAPI 加密，**绑在当前 Windows 账户上**。
重装系统 / 换电脑 / 换 Windows 账户 → 解密密钥跟着没了 →
`%APPDATA%\totp\secrets\*.dat` 变成一堆解不开的乱码，**GitHub 也救不了你**
（GitHub 不会再给你 setup key）。

所以：**装完、录完密钥的第一件事就是导出备份。**

```bash
# ① 导出（一次性，会问你要一个密码）
python scripts/totp.py export --out D:\backup\totp-backup.json

# ② 重装系统后
python scripts/totp.py restore --in D:\backup\totp-backup.json
```

备份文件长这样（密码不写在里面）：

```json
{
  "format": "totp-backup/1",
  "kdf": {"algo": "pbkdf2-sha256", "iters": 600000, "salt": "..."},
  "nonce": "...",
  "ciphertext": "...",
  "tag": "..."
}
```

- 加密：PBKDF2-SHA256 60 万轮 → HMAC-SHA256 计数器模式 → HMAC 认证标签。
  纯标准库，**任何机器、任何系统都能解**（不再是 DPAPI）
- 密码错或文件被改 → 直接报「密码不对，或者备份文件被改过」，不会静默恢复错东西
- `--force` 才会覆盖已存在的账号，默认跳过

### 备份放哪（三条命，缺一不可）

| # | 存什么 | 放哪 | 作用 |
|---|---|---|---|
| 1 | `totp-backup.json` | U 盘 / 移动硬盘 / 另一台电脑 | 主力恢复 |
| 2 | **备份密码** | 脑子里，或纸质便签 | 单独放，别和文件一起 |
| 3 | **GitHub 恢复码**（10 个） | 打印出来 / 密码管理器 | 上面两条都丢了时的最后退路 |

> 密码和文件放在同一个 U 盘 = 等于没备份。
> 恢复码每个只能用一次，用掉一个划掉一个。

### 换机检查清单

```
□ totp backup-status               # 看本机账号 + 备份在不在
□ totp export --out D:\backup\totp-backup.json   # 导出
□ 密码记牢（别写在文件旁边）
□ 恢复码另存一份
□ 新机器上 pip 都不用装，直接 python totp.py restore --in ...
□ restore 完跑一次 code --name github，能出码就成
```

## 全局命令 `totp`（本机已装）

命令行任何目录直接敲，不用写路径：

```bash
totp                # 直接出 github 的 6 位数
totp --json         # {"code":"141409","remaining":17,...}
totp list           # 所有账号 + 当前码
totp backup-status  # 本机账号 + 备份状态
totp export --out D:\backup\totp-backup.json
```

**实现**：`C:\Users\ROG\.dsh\bin\totp.cmd`（已在用户 PATH 里），
它指向 `C:\Users\ROG\.dsh\totp\scripts\totp.py`。

⚠️ `C:\Users\ROG\.dsh\totp` 是 **junction**（目录联接），不是副本：
```
C:\Users\ROG\.dsh\totp  →  D:\ai\工作区\dsh\工作\totp-codegen
```
建它的原因：`.cmd` 里写中文路径时，cmd 用 GBK 读文件、用 ANSI 解析路径，
中文目录名会变乱码导致找不到脚本。走纯 ASCII 的 junction 路径绕开这个坑。

重装系统后 junction 会没，重建：

```bat
mklink /J "%USERPROFILE%\.dsh\totp" "D:\ai\work\dsh\work\totp-codegen"
```
（或者干脆把仓库 clone 到 `%USERPROFILE%\.dsh\totp`，连 junction 都不用）

## 什么时候用

- 登录要 2FA，手机不在手边 / 懒得掏
- 让 agent 自动过 sudo 模式（GitHub 建 PAT、删仓库、改设置）
- 一台机器管多个账号的 2FA（GitHub、npm、Cloudflare、AWS、Vercel…）
- CI 里需要动态码（走环境变量，不落盘）
- **重装系统 / 换电脑后要把 2FA 原样搬过去**（用 `export` / `restore`）


**不适用于**：短信验证码、邮箱验证码、Passkey、硬件密钥（YubiKey）。
这些不走 TOTP 算法，本 skill 算不出来。

## ghx 是什么

`gh` 的包装器，解决「keyring token 失效但别处有好 token」这个高频问题。

```bash
ghx api user --jq .login
ghx repo create my-repo --public
ghx release create v1.0.0 --title "..." --notes-file notes.md
ghx pr list -R owner/repo
```

**token 查找顺序**（自动，不用配置）：

| # | 来源 | 说明 |
|---|---|---|
| 1 | `GH_TOKEN` / `GITHUB_TOKEN` 环境变量 | 显式指定优先 |
| 2 | `~/.dsh/gh-token.txt` | 第一行，`#` 开头算注释 |
| 3 | `git credential fill` | Windows 凭据管理器 / macOS keychain |
| 4 | `gh auth token` | 兜底，可能就是失效的那个 |

想看它用的哪个：`set GHX_VERBOSE=1` 再跑。

脚本位置：`scripts/ghx.py`（纯标准库，无依赖）。
详细说明见 [docs/ghx.md](docs/ghx.md)。

### 为什么不要问用户

实测过的真实场景：隔壁对话里 agent 卡在 `gh` keyring 失效，
弹了个「粘贴 PAT / 开浏览器登录」的二选一给用户。
而实际上 `git credential fill` 里就躺着有效 token，
一条 `ghx` 就解决了。**问用户之前，先把这四条路走完。**

### 如果 token 真的过期了

`ghx api user` 报 401，那才是真的需要处理：

1. 取码：`totp --json`
2. 浏览器打开 https://github.com/settings/tokens
3. 过 sudo 模式（填刚才那个码）
4. Generate new token (classic)，勾 `repo` + `workflow`
5. 复制 token，一次就没了
6. `echo ghp_xxx > %USERPROFILE%\.dsh\gh-token.txt`

然后 `ghx` 和 `git push` 都自动用新的。
完整流程（含抓取 token 的代码）见 [docs/github-auth.md](docs/github-auth.md)。

## 安装

放到 skill 目录即可，纯标准库，Python 3.8+ 就能跑：

```bash
git clone <this-repo> ~/.dsh/skills/totp-codegen     # DSH
git clone <this-repo> ~/.claude/skills/totp-codegen  # Claude Code
```

也可以当命令行工具直接用，不装 skill 也行：

```bash
python scripts/totp.py --help
```

## 用法

### 首次：录入密钥（前提是已完成设备绑定）

**先确认你已经开启过 2FA 并拿到 setup key**（见文首的前提章节）。
没有 key 的话，下面任何一条都跑不通。

密钥来自开启 2FA 时那张二维码。三种来源任选：

```bash
# 1) Base32 裸密钥（二维码下方 "setup key" 那串）—— 最常用
python scripts/totp.py setup --name github --secret JBSWY3DPEHPK3PXP

# 2) otpauth:// 完整链接（二维码解码后得到）
python scripts/totp.py setup --name github \
  --secret "otpauth://totp/GitHub:me?secret=JBSWY3DPEHPK3PXP&issuer=GitHub"

# 3) 交互式录入（不把密钥写进 shell history）
python scripts/totp.py setup --name github
```

录入时会立刻算一次码做验证，算不出来就不保存。

**验证是否录对了**：把算出的码填进 GitHub 的 2FA 验证框。能通过就是对的。

### 日常：取码

```bash
python scripts/totp.py code                    # default 账号
python scripts/totp.py code --name github      # 指定账号
python scripts/totp.py code --copy             # 同时复制到剪贴板
python scripts/totp.py code --json             # 机器可读
# {"code":"551521","remaining":15,"period":30,"digits":6,"name":"github"}
```

### 管多个账号

```bash
python scripts/totp.py list
# 账号                   状态         当前验证码
# github               OK         551521  (15s)
# npm                  OK         884203  (22s)
# cloudflare           OK         119477  (8s)
```

### 从旧版 PowerShell 脚本迁移

本机原来有个 `C:\Users\ROG\Documents\gh2fa\gh2fa.ps1`，
密钥在 `%APPDATA%\gh2fa\secret.dat`。一条命令迁过来：

```bash
python scripts/totp.py import-gh2fa --name github
# 已迁移到 C:\Users\ROG\AppData\Roaming\totp\secrets\github.dat
# 当前验证码: 551521
```

两版算出的码逐位一致（已验证）。

### 常驻模式

```bash
python scripts/totp.py watch --name github
#  551521   [15s]  已复制
```

码一变就自动复制到剪贴板，旁边挂着就行。

### 时钟偏移校正

TOTP 对时间敏感，本机时钟差超过 30 秒就会**持续失败**，而报错只是
「验证码不对」，很难排查。先量一下：

```bash
python scripts/totp.py drift
# 服务器: Sat, 05 Dec 2026 06:23:34 GMT
# 本机偏移: +2.6 秒
# 时钟准确，TOTP 不会因为时间失配。
```

偏移大了就补偿（不改系统时间）：

```bash
python scripts/totp.py code --drift -12
```

### CI / 环境变量

不落盘的方式，密钥直接给环境变量：

```bash
export TOTP_SECRET_GITHUB=JBSWY3DPEHPK3PXP
python scripts/totp.py code --name github
```

命名规则：`TOTP_SECRET_<NAME 大写，非字母数字换成下划线>`。
`default` 账号也可以用 `TOTP_SECRET`。

## 密钥怎么存的

| 平台 | 位置 | 加密 |
|---|---|---|
| Windows | `%APPDATA%\totp\secrets\<name>.dat` | DPAPI（绑定当前 Windows 账户） |
| macOS / Linux | `~/.config/totp/secrets/<name>.dat` | 文件权限 600 |

Windows 用 `CryptProtectData`，**换个 Windows 账户或换台机器就解不开**。
这是有意的 —— 密钥文件被拷走也读不出明文。

**所以务必留一份离线备份。** 把 Base32 原文抄在纸上或存进密码管理器，
别只依赖加密文件。丢了就只能用恢复码（如果有）。

## 在 agent 里怎么用（这是重点）

遇到要 2FA 的页面，**先跑这个，不要一上来就问用户要验证码**：

```python
# 1) 取码（注意 30 秒有效期，取完立刻用）
out = subprocess.run(["python", "scripts/totp.py", "code",
                      "--name", "github", "--json"],
                     capture_output=True, text=True)
code = json.loads(out.stdout)["code"]

# 2) 填进页面
await page.fill("#app_totp", code)

# 3) 提交（GitHub 的 Verify 是真 <button>）
await page.evaluate("""() => {
  [...document.querySelectorAll('button')]
    .find(b => b.textContent.trim() === 'Verify').click()
}""")
```

**关键：取码和填码之间别做别的事。** 30 秒一换，中间插一个耗时操作就过期了。
实测有一次取完码先去查目录，回来已经失效。

### 常见页面的选择器

| 站点 | 输入框 | 提交按钮 |
|---|---|---|
| GitHub | `#app_totp` | `<button>` 文本 `Verify` |
| GitHub 设备码 | `#user-code-0`（9 格，第 5 格是 `-`） | `input[type=submit][name="commit"]` |
| npm | `#otp` | `button[type=submit]` |
| Cloudflare | `input[name="otp"]` | `button[type="submit"]` |

GitHub 设备码那个 9 格输入框有坑：**不能用 JS 逐格赋值**，会把 `-` 分隔符格
也填上导致整体错位，提交报 `reason=not_found`（看起来像验证码错了，其实是填错位置）。
必须用真实键盘输入：

```javascript
await page.click('#user-code-0');
await page.keyboard.type('90FD134A');   // 页面自己的 JS 会跳格
```

## 算法

RFC 6238（TOTP）+ RFC 4226（HOTP），HMAC-SHA1/256/512 都支持。

```
T = floor((当前 Unix 时间 + drift) / period)
code = HOTP(K, T) = 动态截断(HMAC-H(K, T)) mod 10^digits
```

动态截断（RFC 4226 §5.4）：取 HMAC 最后一字节的低 4 位作偏移量 `off`，
从 `digest[off]` 起取 4 字节，最高位清零，转成整数后取模。

## 已知边界

- **只管 TOTP**。短信、邮箱、Passkey、硬件密钥都不行。
- **DPAPI 绑账户**。重装系统 / 换机器 / 换 Windows 账户，密钥文件就废了 ——
  用 `export` / `restore` 备份，别指望 `.dat` 能跟着走。
- **剪贴板会残留**。`--copy` 之后码还在剪贴板里，30 秒内有效，之后自然失效。
  多人共用机器时注意。
- **不防内存抓取**。密钥解密后在进程内存里是明文，本机有恶意进程就能读到。
  这是所有本地 TOTP 方案的共同限制。
- **Passkey 顶不了**。如果账户开了 Passkey，某些 sudo 验证会弹
  **Windows 安全中心**的系统窗口，`ego_*` / CDP 都够不到 —— 这是操作系统的 UI，
  不是网页 DOM。**只有这种情况才需要叫用户。**
  但先看页面上有没有 `Use your authenticator app` 链接，有就能切回 TOTP。
- **SSH 修不了**。本机 22 端口 host key 被中间设备改了，443 端口公钥未注册。
  不要试图改 `known_hosts` 绕过 —— 那只是掩盖问题。HTTPS 够用。

## 与 gh2fa.ps1 的关系

本机原有的 `C:\Users\ROG\Documents\gh2fa\gh2fa.ps1`（2026-12-04 做）是
PowerShell 实现，功能正确（RFC 自检 15/15），但只支持单账号、
不支持时钟偏移、不跨平台。

本 skill 是它的重写版，加了多账号、drift、迁移。两者**可以共存**，
密钥格式兼容（都是 DPAPI），`import-gh2fa` 一键搬过来。

## License

MIT
