# totp-codegen

**GitHub 认证总入口** —— 本机所有 GitHub 授权问题的手册，外加本地离线 TOTP 算码器。

```bash
git push              # ✅ 直接跑，凭据管理器里有 token
ghx api user          # ✅ 把 gh 换成 ghx，绕开失效的 keyring
totp --json           # ✅ 网页要 sudo / 2FA 时取码
```

TOTP 部分：本地算出 6 位验证码，不联网、不依赖手机、零第三方依赖。
RFC 6238 自检 **15/15** 条官方向量全对。密钥用 Windows DPAPI 加密，
拷走文件到别的账户也解不开。

## 🚨 认证问题先看这张表

本机 **5 条通路**，坏的和好的混着，最容易误判的两个：

| 看起来坏 | 实际 | 怎么做 |
|---|---|---|
| `gh auth status` 报 `token in keyring is invalid` | git 凭据管理器里**有好的** | 用 `ghx` |
| `git push` 报 `Invalid username or token` | gh 的 helper 截胡了 | `git config --global --unset-all credential.https://github.com.helper` |

**别碰的三条死路**：

```bash
gh auth login                        # 等指纹 10 分钟必超时，报错还伪装成网络问题
gh auth login --with-token           # 当前 token 缺 read:org，报 scope 错误
ssh -T git@github.com                # 22 端口 host key 被劫持；443 端口公钥未注册
```

完整通路表、token scope 边界、失效矩阵、token 重建流程：
**[docs/github-auth.md](docs/github-auth.md)**

## ⚠️ TOTP 前提：先绑设备，再装这个

**这个工具不能替你开启 2FA。** 它只能在你已经绑定过 2FA 之后，替代手机 App 算码。

```
① 在 GitHub 开启 2FA  →  显示二维码 + setup key + 恢复码
② 把 setup key 录进本工具
③ 以后算码不用掏手机
```

顺序不能反。没有 setup key，工具算不出任何码。

- **还没开 2FA**：去 https://github.com/settings/security 开启，
  记下二维码下方那行 **setup key**（如 `JBSWY3DPEHPK3PXP`）和 10 个恢复码
- **开过了但没存 setup key**：GitHub 不会再次显示，只能重新配置 2FA
  或从手机 App 里导出

## 🔴 重装系统会丢：必须提前导出

密钥用 Windows DPAPI 加密，**绑当前 Windows 账户**。
重装系统 / 换电脑 / 换账户 → 密钥解不开，`*.dat` 变乱码。
GitHub 也不会再给你 setup key。

**装完、录完密钥的第一件事就是导出备份。**

```bash
# 一次性导出（会问一个密码，这个密码重装后要用）
python scripts/totp.py export --out ~/totp-backup.json

# 重装系统后（新机器不用装任何依赖）
python scripts/totp.py restore --in ~/totp-backup.json
```

备份用 PBKDF2-SHA256(60万轮) + HMAC-SHA256 流加密 + HMAC 认证标签，
纯标准库，**任何机器都能解**，不再是 DPAPI 的账户绑定。
密码错 / 文件被篡改 → 明确报错，不会静默恢复错东西。

### 三条命，缺一不可

| # | 存什么 | 放哪 |
|---|---|---|
| 1 | `totp-backup.json` | U 盘 / 移动硬盘 / 另一台电脑 |
| 2 | **备份密码** | 脑子里或纸质便签，**别和文件放一起** |
| 3 | **GitHub 恢复码** | 打印 / 密码管理器（每个只能用一次） |

> 密码和文件同放一个 U 盘 = 等于没备份。

## 为什么会有这个

手机上的 Authenticator 挺好用，但：

- 手机不在手边 / 在充电 / 懒得掏
- 让 agent 自动过 GitHub 的 sudo 模式，它没法掏手机
- 一台机器管十几个账号的 2FA，手机上翻来翻去很烦

TOTP 就是个纯算法，本地算一遍就行。

## 安装

纯标准库，Python 3.8+：

```bash
git clone <this-repo> ~/.dsh/skills/totp-codegen     # DSH
git clone <this-repo> ~/.claude/skills/totp-codegen  # Claude Code
```

或一条命令自动探测并安装：

```bash
python install.py            # 自动探测 skill 目录并复制
python install.py --link     # 开发模式：目录联接，改一处生效
python install.py --cli      # 额外创建全局 totp 命令
```

也可以当命令行工具直接用：

```bash
python scripts/totp.py --help
```

## 快速上手

```bash
# 录入（密钥来自开启 2FA 时的二维码）
python scripts/totp.py setup --name github --secret JBSWY3DPEHPK3PXP

# 取码
python scripts/totp.py code --name github

# 多账号
python scripts/totp.py list
# 账号                   状态         当前验证码
# github               OK         551521  (15s)
# npm                  OK         884203  (22s)
```

## 功能

| 命令 | 用途 |
|---|---|
| `code` | 取当前验证码，`--json` 机器可读，`--copy` 复制剪贴板 |
| `setup` | 录入密钥，支持 Base32 裸串和 `otpauth://` 完整链接 |
| `list` | 列出所有账号及当前码 |
| `remove` | 删除账号 |
| `import-gh2fa` | 从旧版 PowerShell 脚本一键迁移 |
| `selftest` | 跑 RFC 6238 官方向量自检 |
| `drift` | 测本机时钟偏移（TOTP 差 30 秒就会持续失败） |
| `watch` | 常驻，码变了自动复制 |

## 在 agent 里怎么用 TOTP

遇到 2FA 页面，先跑这个，别一上来就问用户要码：

```python
out = subprocess.run(["python", "scripts/totp.py", "code",
                      "--name", "github", "--json"],
                     capture_output=True, text=True)
d = json.loads(out.stdout)
if d["remaining"] < 5:          # 快过期了就先等下一轮
    time.sleep(d["remaining"] + 1)
    d = json.loads(subprocess.run([...]).stdout)
await page.fill("#app_totp", d["code"])
```

**取码和填码之间别插别的操作** —— 30 秒一换，中间做个耗时的事就过期了。

## 密钥怎么存

| 平台 | 位置 | 加密 |
|---|---|---|
| Windows | `%APPDATA%\totp\secrets\<name>.dat` | DPAPI（绑当前 Windows 账户） |
| macOS / Linux | `~/.config/totp/secrets/<name>.dat` | 权限 600 |

**换个 Windows 账户或换台机器就解不开** —— 这是有意的。
所以务必留一份离线备份（Base32 原文抄纸上或存密码管理器）。

## CI 用法

```bash
export TOTP_SECRET_GITHUB=JBSWY3DPEHPK3PXP
python scripts/totp.py code --name github
```

## 边界

- 只管 TOTP。短信、邮箱、Passkey、YubiKey 都不行。
- DPAPI 绑账户，重装系统就废 —— 用 `export` / `restore` 备份。
- 密钥解密后在进程内存里是明文（所有本地 TOTP 方案都一样）。
- **Passkey 会绕过 TOTP**：某些 sudo 验证弹 **Windows 安全中心**系统窗口，
  浏览器工具够不到，只能人工点。页面上有 `Use your authenticator app` 就切回 TOTP。

详见 [SKILL.md](SKILL.md) · 认证全景 [docs/github-auth.md](docs/github-auth.md)。

## 与 gh2fa.ps1 的关系

本机原有的 `gh2fa.ps1`（PowerShell 版）功能正确，但只支持单账号、
不支持时钟偏移、不跨平台。本 skill 是重写版，密钥格式兼容，
`import-gh2fa` 一键搬过来。

## 在 agent 里怎么用 git / gh

**遇到 GitHub 授权，先别问用户。** 本机已有可用 token，按这个顺序：

| 场景 | 用什么 |
|---|---|
| `git push` / `git pull` | 直接跑，凭据管理器里有 token |
| 建仓库、发 release、调 API | `ghx`（见下） |
| 网页过 sudo 模式 / 2FA | `totp --json` 取码 → 填进 `#app_totp` |

### ghx

`gh` 的包装器。`gh` 的 keyring token 经常失效，但凭据管理器里是好的：

```bash
ghx api user --jq .login
ghx release create v1.0.0 --title "v1.0.0" --notes-file notes.md
```

参数和 `gh` 完全一样，只是命令名换成 `ghx`。
**本机 gh keyring 里的 token 已实测失效（401），所有 `gh` 命令都必须换 `ghx`。**

详见 [docs/ghx.md](docs/ghx.md) · 认证全景 [docs/github-auth.md](docs/github-auth.md)

## 持续更新

维护方式：改完代码，在仓库目录敲一句

```bash
python scripts/publish.py "改了什么"
```

自动 `git add -A` → `git commit` → `git push`。
凭据走 git 凭据管理器（`credential.helper=manager`），token 存好后不用每次贴。

> 注意：如果你发现 `git push` 报 `Invalid username or token`，
> 检查是不是被 gh CLI 的 helper 截胡了：
> `git config --global --get-all credential.https://github.com.helper`
> 有输出就说明 github.com 走了 `gh auth git-credential`，
> 而它里面存的可能是旧 token。解掉即可：
> `git config --global --unset-all credential.https://github.com.helper`

### 如果报的是 `Could not connect` / `Recv failure`

那不是认证问题，是这台机器的 DNS 偶尔把 `github.com` 指到连不通的 IP
（`api.github.com` 却照常好用）。判别方法：`ghx api user` 能返回就说明 token 是好的。

`publish` 已经内置降级：撞到这类网络错误会自动起一个本地 CONNECT 代理，
把 `github.com` 钉到能连的 IP 上再重试一次，全程无感。

手动用法：

```bash
python scripts/ghpin.py --probe       # 看哪个 IP 通
python scripts/ghpin.py --port 8899   # 起代理
git -c http.proxy=http://127.0.0.1:8899 push
```

TLS 仍以 `github.com` 作 SNI，证书校验自然通过，不需要改 hosts（也没权限改）。
详见 [docs/github-auth.md §8](docs/github-auth.md)。

## License

MIT
