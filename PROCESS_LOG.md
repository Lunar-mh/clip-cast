# ClipCast 开发与部署全过程记录

本文档记录了从最初设备互联痛点排查到最终建成 **PC 截图后台实时推送至 Android 平板** 完整工具链的全过程、关键技术决策与实测踩坑总结。

---

## 一、需求背景与设备现状分析

- **核心需求**：在 Windows 电脑上截图后，Android 平板（`OPPO Pad 5`）在不切出当前笔记/办公软件的前提下，实时自动接收截图（弹窗通知提醒 + 自动保存进系统相册）。
- **网络拓扑**：PC 连接学校无线网，同时开启 Windows **移动热点**（`192.168.137.1`），手机与平板均接入该热点（平板网段 `192.168.137.x`）。
- **为什么未采用原厂多屏互联**：
  1. 手机已占用 PC 端互联通道，平板协议握手阶段上报 `is_support_multi_conn: false` 引发单连接互斥冲突，无法同时连接手机与平板；
  2. PC 端跨屏剪贴板机制主要面向粘贴触发与拖拽传文件，缺少“PC 截完图后平板自动弹窗并存图”的流转逻辑。

---

## 二、方案演进与踩坑实录

### 阶段 1：Web 实时看板原型（SSE 直连）
- **实现**：编写 `clipcast_server.py`，通过 `user32.GetClipboardSequenceNumber()` 250ms 轻量轮询剪贴板，捕获图片或图片文件后转存 PNG 并借助 SSE (`/events`) 推送给局域网网页 `index.html`。
- **安全隔离**：由于 PC 同时连接外部公共无线网，服务端在请求入口强制校验客户端来源 IP，仅放行 `127.0.0.1` 与热点网段 `192.168.137.0/24`，其余接口请求统一拒绝 (`403 Forbidden`)。
- **局限**：平板切出浏览器进入其他 App 后，标签页进入后台被挂起，且移动浏览器不支持在后台静默向相册写入多张图片。

### 阶段 2：LocalSend v2 自动静默推图 + Win32 原生托盘
- **实现**：
  - 实现 `localsend_client.py` 对接 LocalSend v2 REST API（`/info`、`/prepare-upload`、`/upload`）；
  - 实测发现 LocalSend 默认开启了**双向 TLS (mTLS)**，无客户端证书会触发 `TLSV13_ALERT_CERTIFICATE_REQUIRED`，因此在本地自动生成持久化自签证书并计算 DER SHA-256 指纹；
  - 将子网扫描优化为“优先探测已知 IP 与本地 `arp -a` 热点邻居”，将设备发现耗时从近 10 秒压降至 `~0.1–1.8s`；
  - 使用纯 `ctypes` Win32 API（`Shell_NotifyIconW` + `CreateIconIndirect` + `TaskbarCreated` 重建监听）构建无第三方依赖的 `tray_app.py`，并在 64 位 Python 下补全全部 `argtypes` / `restype` 避免句柄溢出。
- **实测卡点**：
  - 平板 LocalSend 在前台停留时可正常接收；
  - **一旦切到其他软件，Android/ColorOS 会在短时间内冻结未挂前台服务的 LocalSend 进程与 `53317` 监听端口**，导致后台截图推图超时失败。

### 阶段 3：自研极简原生安卓客户端 `ClipCast Pad`（根治后台断连）
- **决策**：从源头解决后台保活与系统相册写入问题，构建原生 Android 客户端，反过来由平板主动维持带心跳保活的 SSE 长连接。
- **编译环境搭建**：
  - 复用本机 JDK 21，下载精简版 Android `commandlinetools`，仅安装 `platforms;android-34` 与 `build-tools;34.0.0`；
  - 编写 `build_apk.py`，直接串联 `aapt2`、`javac`、`d8`、`zipalign`、`apksigner`，**无需 Gradle 即可在数秒内编出 ~29 KB 的签名 APK**。
- **客户端关键设计 (`v1.0` -> `v1.1`)**：
  1. **后台保活**：`ClipCastService` 声明 `foregroundServiceType="dataSync"`，配合低打扰常驻保活通知、`WifiLock` 与 `PARTIAL_WAKE_LOCK`，以及前端引导一键关闭电池优化。
  2. **相册直写与通知大图防崩溃**：通过 `MediaStore.Images.Media` (`IS_PENDING` 原子写入 `Pictures/ClipCast`) 自动入库相册；生成 `Notification.BigPictureStyle` 横幅预览图时按最大边 `960px` 进行 `inSampleSize` 降采样，防止高分辨率截图突破 Binder IPC 事务大小限制，而落盘相册仍保持 100% 原始无损字节。
  3. **基线去重与全局暂停联动**：连接 `/events?client=pad_app` 前先拉取历史列表作为基线，不回放旧图；PC 端托盘点击“暂停自动推送”时标为 `skipped`，平板端同步跳过保存。
  4. **界面与看图优化 (`v1.1`)**：
     - 切换 `Theme.DeviceDefault.Light.NoActionBar` 与浅色沉浸式状态栏，消除深浅割裂与状态栏遮挡；
     - 避免 `R8/d8` 对 JDK 21 局部匿名内部类的解析异常，将圆角裁剪抽取为静态内部类 `RoundOutlineProvider`；
     - 将底部列表升级为自适应 2–3 列**截图预览画廊卡片**，支持 App 内全屏高清看图、一键打开系统相册或分享至笔记软件。

---

## 三、开源脱敏与 GitHub 发布记录

在发布至 GitHub 公共仓库前执行了以下检查与脱敏处理：
1. 添加 `.gitignore`，严格排除本地 TLS 私钥与签名密钥（`certs/`、`*.jks`）、个人截图缓存（`cache/`）、设备指纹配置（`config.json`）、PID 与编译中间产物（`android/build/`、`*.apk`、`*.idsig`）。
2. 将 `clipcast_ctl.ps1` 与 `build_apk.py` 中的本地路径改写为基于环境变量（`$env:USERPROFILE`、`ANDROID_HOME`、`JAVA_HOME`）的通用探测逻辑。
3. 使用 `gh` CLI 创建公共仓库，推送源码与文档，并将编译验证后的 `ClipCastPad.apk` 通过 GitHub Release (`v1.1`) 对外分发：
   - **GitHub 公共仓库**：`https://github.com/Lunar-mh/clip-cast`
   - **默认分支**：`main`
   - **首个提交**：`43b9738`（18 个文件，含服务端、Windows 托盘、Web 控制台、Android 客户端源码与工程文档）
   - **Release 安装包发布**：`https://github.com/Lunar-mh/clip-cast/releases/tag/v1.1`（附带签名编译产物 `ClipCastPad.apk`）
   - **执行步骤回顾**：
     1. `git init -b main` 初始化本地 Git 仓库并核验 `.gitignore` 过滤效果；
     2. `python build_apk.py` 复验脱敏后编译签名流程通过（`29229 bytes`）；
     3. `gh auth setup-git` 配置 HTTPS Git 凭据；
     4. `git commit` 提交源码与记录文档；
     5. `gh repo create clip-cast --public --source=. --remote=origin --push` 创建公共仓库并推送 `main`；
     6. `gh release create v1.1 ClipCastPad.apk` 创建正式发布版本并上传 APK。

### 阶段 4：`v1.2` 同 Wi-Fi 自动发现与安全配对升级
- **新增能力**：摆脱对电脑热点的单一依赖，支持与电脑连在同一个路由器/Wi-Fi 下直接秒传。
- **核心设计**：
  1. **UDP 局域网自动发现 (`18372`)**：服务端监听发现广播并通过路由探测 (`route_ip_for`) 与物理网卡过滤（剔除 VMware/Hyper-V/Tailscale/TUN 虚拟网卡），返回最匹配的局域网 IP；发现回包不泄露任何口令或 Token。
  2. **双轨鉴权**：电脑本机与移动热点 (`192.168.137.0/24`) 保持免密直连；普通/校园 Wi-Fi 下所有敏感接口强制校验 `X-ClipCast-Token` / `clipcast_token` Cookie，未授权返回 `401`，并提供防暴力猜解限流与一键重置配对码。
  3. **性能修复**：将本机网卡探测从 `powershell` 子进程改写为带 15 秒内存缓存的 `ipconfig` 解析，避免在持有控制器锁期间阻塞请求。
  4. **安卓端 `ClipCast Pad v1.2`**：新增「自动搜索」与「6 位配对码」验证流程并持久化 Token。

### 阶段 5：`v1.3` 多设备独立开关与后台自动重寻址
- **新增能力**：支持手机与平板同时安装 `ClipCast Pad` 并发连接，电脑端可对每一台设备独立暂停/恢复接收；客户端断线后后台自动通过 UDP 发现重新寻找电脑新 IP。
- **核心设计**：
  1. **设备识别与持久化暂停列表**：客户端启动生成持久化 `device_id` 并报送 `Build.MANUFACTURER + Build.MODEL`，服务端记录在线设备并在 `config.json` 持久化 `paused_device_ids`。
  2. **按连接定向派发事件**：`ShotStore` 改用 `@dataclass(eq=False) Subscriber` 追踪每条长连接，广播截图时对被单独暂停的设备定制 `push_status="skipped"`；电脑端可通过托盘菜单或网页控制台胶囊按钮一键切换单台设备。
  3. **后台连续失败自愈**：`ClipCastService` 连续重连失败 2 次自动发起 UDP 广播寻址，当电脑切换 Wi-Fi 或路由器重分配 IP 后可无感重连（若切换至需要重新配对的网络则自动提示）。

### 阶段 6：`v1.4` 手机闪退修复、统一命名与双端独立发布包
- **手机端闪退根因修复**：
  1. 定位到 `MainActivity.onCreate()` 在 `setContentView()` 之前过早调用 `getWindow().getInsetsController()`，导致部分手机 ROM 在窗口未就绪时崩溃；已移至 `setContentView` 后的 `decorView.post(...)` 中并加上安全异常保护，改用标准 `Theme.Material.Light.NoActionBar` + XML 状态栏属性。
  2. 将原先放在 `mipmap-hdpi` 下的矢量 XML 图标替换为全分辨率真实高清 PNG（`mdpi`–`xxxhdpi`），消除部分手机桌面/启动页加载图标时的资源兼容性问题。
- **统一命名**：安卓端不再限定 `Pad`，统一更名为 **`ClipCast`**（安装包 `ClipCast.apk`，保持原包名支持无损覆盖更新）。
- **PC 端绿色开箱即用与四端图标统一**：适配 `PyInstaller` 打包路径，新增 `build_pc_exe.py` 构建出免安装单文件 **`ClipCast-PC.exe`**（内置 `index.html`、`ClipCast.apk` 与多分辨率 `clipcast.ico`），在 `tray_app.py` 与网页端复用统一的 8 倍超采样品牌图标渲染逻辑，解决默认 Python 图标问题并完成双端 Release 分发。

### 阶段 7：`v1.5` 后台隐身运行、历史截图持久化与高清原图缩放看图
- **新增后台隐藏与一键退居后台**：
  1. 在 `MainActivity` 新增「后台隐藏卡片」持久化开关，通过 `ActivityManager.AppTask.setExcludeFromRecents()` 动态隐藏多任务最近任务卡片，切到笔记软件时多任务栏保持清爽，前台服务 `ClipCastService` 照常接收截图并弹窗提示。
  2. 同行新增「退到后台」快捷按钮（未启动接收时自动代为启动后最小化）。
- **新增历史截图持久化（关闭重启不丢失）**：
  1. 新增 `ShotHistoryManager.java`，将最近 120 条截图元数据持久化至应用私有目录 `shot_history.json`，并把轻量缩略图落盘缓存于 `cacheDir/thumbs/`，搭配 36 MB 内存 `LinkedHashMap` LRU 缓存与「清空记录」确认弹窗，重开 App 即秒显过往记录且不影响系统相册原图。
- **App 内看图模糊根因修复与全屏手势缩放**：
  1. 修复之前直接拿通知栏 `960px` 小图（`2880×1704` 被降为 `720×426` 且有损 JPEG 82 压缩）充当 App 列表缩略图的问题：通知图与展示图解耦，列表卡片采用 `ARGB_8888` + `1920px / 400万像素` 档位高保真 `WEBP 95` 缓存，全屏大图放开至 `4096px / 1600万像素` 原尺寸解码。
  2. 新增纯原生 `ZoomImageView.java` 手势控件，支持双击放大/还原、双指捏合缩放（最高 `6x`）与单指拖动，并在缩略图无缝升级为原图时保持当前放大视角。
