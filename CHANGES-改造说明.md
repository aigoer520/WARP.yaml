# 供应链改造说明（2026-12-27）

本仓库 fork 自上游 Warp.yaml 项目。原版有两个供应链硬伤，本次改造全部切断：

## 改了什么、为什么

**1. 管理后台静态资源改指本仓库并锁定 commit**
原版 `_worker.js` 的 `DEFAULT_RAW_BASE` 指向作者仓库 main 分支，登录页、面板脚本、`admin/ips.json` 每次访问都从作者仓库现拉现执行，作者改一行代码即可进入部署者的后台（面板有权导出含私钥的完整凭证）。
现改为指向 `aigoer520/Warp.yaml` 并锁定到具体 commit。admin 静态文件约 8,200 行，内嵌进 Worker 会显著膨胀，故不自托管内嵌，采用「自己仓库 + 锁定 commit」。
**更新流程**：改了 `admin/` 后先提交，再把 `_worker.js` 里 `DEFAULT_RAW_BASE` 的 commit 换成新提交的完整哈希，单独提交一次，然后部署。环境变量 `ADMIN_RAW_BASE` 仍可覆盖默认值，部署时不要把它指回任何第三方地址。

**2. WARP 注册改直连官方接口**
原版注册经作者的 4 个代理域名转发，设备 token 与账号 ID 全程经作者服务器。
现删除代理转发，`regCall` 直连 `https://api.cloudflareclient.com`，保留原版本降级链与客户端版本头。
**未实测**：Workers 出口直连官方接口是否被限流，未部署无法验证，部署后首次注册即见分晓。

**3. 新增凭证导入口（后路）**
`POST /api/keys/import`（仅管理员，路由层统一鉴权）：直连注册若被限流，可在本地注册好凭证后按 `GET /api/keys` 的同构格式导入写入 KV。只保留白名单字段，`wg.privateKey` 校验 32 字节 base64，响应只回摘要不回显私钥/token。

**4. 清理作者可拉取地址**
`_worker.js` 内置页、`admin/index.html`、`admin/login.html`、README 中的作者仓库链接、部署按钮、下载地址全部改指本仓库；`wrangler.toml` 里作者账号的 KV namespace id 换成全零占位符。复查：全仓 grep 作者域名/仓库名零残留（README 顶部仅保留一句不含地址的来源致谢）。

**5. 本地优选 IP 脚本 `tools/optimize_ip.py`**
零依赖 Python，在使用者自己的网络上实测 `admin/ips.json` 候选入口，排序后把最快一批写回 ips.json。不拉第三方优选列表、不回传数据。
局限：AmneziaWG/MASQUE_H3 是 UDP，无凭证测不出隧道延迟，脚本用同 IP 的 TCP 443 连接耗时作线路质量代理指标，只作相对排序；MASQUE_H2 为 TCP 直测。换网络应重跑。

**6. VPN Gate 落地按国家/延迟过滤（Worker 内）**
新增环境变量：`VPNGATE_COUNTRIES=JP,KR,US` 只留这些国家；`VPNGATE_MAX_PING_MS=300` 只留上游 Ping 不超过该值的节点。不设则保持原版行为。库存旧节点同样过筛。

## 未实测项（部署后验证）

- 注册直连官方接口在 Workers 出口是否被限流（被限流则走导入口）。
- 优选脚本在实际使用网络上的排序效果与节点连通性。
- 订阅生成、落地节点、出口 IP 全链路。

## 部署前还差

- 手动 fork 到 aigoer520 并把仓库加入 Muse 应用的仓库选择后，推送本地提交。
- 部署时：建自己的 KV 命名空间并替换 `wrangler.toml` 占位 id（或一键部署自动改写）、设强随机 `ADMIN` 密码、按需设 `VPNGATE_COUNTRIES` / `VPNGATE_MAX_PING_MS`。
