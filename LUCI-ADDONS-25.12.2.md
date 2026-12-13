# x86-64 / ImmortalWrt 25.12.2 插件测试镜像

基于 `f50e339` 的 x86-64 generic EFI 镜像，保留 1 GiB 根分区、Docker 和
`192.168.99.1` 管理地址，不写入 PPPoE 凭据。本分支的测试工作流只上传 Actions
产物，不覆盖既有 `Autobuild-x86-64` Release。校验清单缺包就停止交付。

| 集成的软件包 | 来源 |
| --- | --- |
| `luci-app-advancedplus`、`luci-i18n-advancedplus-zh-cn` | [作者 v1.8.7 APK](https://github.com/sirpdboy/luci-app-advancedplus/releases/tag/v1.8.7)，固定 SHA-256；下载不到时用锁定源码和同版 SDK 构建 |
| `luci-app-gecoosac`、`gecoosac` | [锁定的 LuCI 和打包源码](https://github.com/laipeng668/luci-app-gecoosac/tree/2c406733bac34d1ee554aa103f6a76c1b535e0a6)用同版 SDK 构建；软 AC 本体使用该项目按哈希固定的 x86-64 二进制，并非开源重编 |
| `luci-app-turboacc` | [锁定的 GPL-3.0 源码](https://github.com/chenmozhijin/turboacc/tree/530092c532839efb96e9f328d34dbf3adff4b557)按 x86 官方 firewall4 适配并用同版 SDK 构建 |

Turbo ACC 使用该系统原版的 nftables Flow Offload、FullCone 和 BBR 模块，
不替换内核或防火墙，不引入 Shortcut-FE、MTK WED 和第三方 kmod。
初次安装不会让 Turbo ACC 接管现有防火墙和 TCP 设置；启用接管后才应用页面选项。
关闭接管不会回滚已应用的选项。集客 AC 服务默认关闭。

测试工作流附带 `.manifest`、镜像和 SHA-256 清单。请先在 x86-64 UEFI
测试环境验收 LuCI 页面和网络；该镜像不是 ARM64 或 MIPS 固件。
