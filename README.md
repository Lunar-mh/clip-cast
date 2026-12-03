# ClipCast

**一款完全独立运行的 Windows 电脑截图实时接收工具：电脑截完图，Android 平板后台自动存入相册并弹出预览通知（支持电脑热点直连与同 Wi-Fi 自动发现配对）。**

无需微信/QQ 文件传输助手，也不依赖 LocalSend 或其他第三方中转软件——PC 端（`ClipCast-PC.exe` / Python 脚本）与移动端（`ClipCast.apk`，手机平板通用）直接通过局域网点对点完成捕获与接收。

---

## 项目背景与初衷

我平时习惯在电脑上看网课、向 AI 提问梳理知识点，遇到关键的推导过程、板书或者思维导图，经常需要截图放进自己的平板笔记里。我的平板是 **OPPO Pad 5**，主力笔记软件是 **Starnote**。

用起来最别扭的地方在于电脑和平板之间的截图同步：OPPO 互联目前的跨设备剪贴板只支持文字同步，图片截图没法实时传过去（而且手机连着互联时平板也没法并发连）。以前每截一次图，我都得切到微信或文件传输助手把图发出去，再在平板上切出 Starnote 去下载保存到本地，最后切回笔记软件插图——来来回回切窗口特别打断学习节奏。

为了省掉这些繁琐的来回切换，我干脆自己写了 **ClipCast**：在电脑上用惯用的截图工具截完图后，平板就算停留在 Starnote 全屏写笔记，后台也能毫秒级无损把截图存进系统相册，并顺手弹出一条带预览图的小横幅提示。需要插图时，直接在笔记里点开相册就能选刚才那张图，思路不会被打断。

---

## 核心特性

1. **完全独立运行，零操作自动捕获与多设备定向推送**
   - 电脑端通过 Windows `GetClipboardSequenceNumber` 轻量轮询剪贴板位图及复制的图片文件，捕获延迟 `< 300ms`，SHA-256 自动去重。
   - 基于 Server-Sent Events (`/events`) 毫秒级广播推送，支持手机和平板**同时连接并接收**；断线时客户端后台自动 UDP 重新寻址重连，无需手动重新搜索。
2. **专属原生安卓客户端 `ClipCast`（~50 KB，零第三方依赖，手机与平板通用）**
   - 挂载 Android `Foreground Service` (`dataSync`) + `WifiLock` / `WakeLock`，切到 Starnote 等笔记软件不被系统后台冻结；支持**「后台隐藏卡片」开关**（开启后从多任务最近任务列表隐藏卡片）与**「退到后台」**一键切换。
   - 收到截图后通过 `MediaStore` 静默无损存入系统相册 `Pictures/ClipCast/`，同时将最近 **120 条**截图历史（元数据 + 高保真 WebP 缩略图缓存）持久化保存在本地，**关闭或重启 App 后依然完整可见**，并支持一键仅清空列表显示。
   - 弹出高优先级 `BigPictureStyle` 系统横幅通知，直接预览截图缩略图，点击即可查看原图。
   - 内置浅色卡片风截图画廊与**高清原图全屏浏览器**（`ZoomImageView` 支持双指捏合缩放、双击放大与拖动，原尺寸解码最高支持 `4096px`，小字板书一样清晰锐利；手机窄屏自动单列、平板横屏多列），支持一键分享到其他 App。
3. **额外兼容 LocalSend v2（可选备用通道）**
   - 独立运行时完全不需要安装 LocalSend；仅在未连接手机/平板 `ClipCast` 客户端时，作为兼容备选保留了 LocalSend v2 自动发现与静默推图支持。
4. **Windows 原生系统托盘 + 网页控制台 + 分设备独立开关**
   - 零第三方依赖 Win32 原生托盘图标（`Shell_NotifyIconW`），右键或网页控制台可直接查看 **6 位配对码**、在线设备清单，并支持**单独暂停或恢复某一台设备**（例如手机与平板同连时，单独暂停手机、仅让平板继续接收），状态本地持久化记忆。
   - **双场景连接**：
     - 电脑热点 (`192.168.137.0/24`)：免密直连、零配置；
     - 普通 / 校园同一 Wi-Fi：通过 UDP `18372` 局域网广播自动搜索电脑 IP（自动排除 VMware/Hyper-V/TUN 等虚拟网卡），并强制校验 **6 位配对码 / Token 鉴权**（未授权访问返回 `401 Unauthorized`），防同网其他设备偷窥；公网 IP 一律返回 `403`。

---

## 目录结构

```text
clip-cast/
├── clipcast_server.py      # PC 端主服务：剪贴板监听、HTTP/SSE 服务、IP 白名单隔离、状态管理
├── localsend_client.py     # LocalSend v2 协议客户端（mTLS 证书、ARP 快速发现、上传）
├── tray_app.py             # Windows 原生 Win32 系统托盘图标与右键菜单
├── index.html              # Web 控制台与备用看图页（支持 APK 分发与单张补发）
├── clipcast.ico            # PC 端及网页端多分辨率品牌图标
├── clipcast_ctl.ps1        # 后台单实例启停控制脚本
├── start_clipcast.bat      # 一键后台启动
├── stop_clipcast.bat       # 一键停止服务
├── build_apk.py            # 零 Gradle 依赖的 Android APK 编译打包与签名脚本
├── build_pc_exe.py         # PyInstaller 单文件绿色版 ClipCast-PC.exe 打包脚本
├── android/                # ClipCast 安卓客户端原生 Java 源码与资源
│   ├── AndroidManifest.xml
│   ├── res/
│   └── src/com/clipcast/pad/
│       ├── ClipCastService.java
│       ├── MainActivity.java
│       ├── ShotHistoryManager.java
│       └── ZoomImageView.java
└── PROCESS_LOG.md          # 需求分析、排查演进与上线全过程记录
```

---

## 快速开始

### 方式 A：零配置绿色版（推荐给大多数用户）

无需安装 Python 或任何环境依赖：

1. 前往本仓库 [Releases](https://github.com/Lunar-mh/clip-cast/releases/latest) 下载 **`ClipCast-PC.exe`**，在 Windows 10/11 电脑上直接双击运行。
2. 运行后电脑右下角会出现 **ClipCast** 系统托盘图标，托盘菜单可直接开关推送与查看 6 位配对码（浏览器打开 `http://127.0.0.1:18371` 可进入控制台）。
3. `ClipCast-PC.exe` 内部已自带安卓端安装包：手机或平板无需额外找链接，直接打开下文地址即可一键下载安装。

### 方式 B：源码运行 PC 端（适合开发者）

- 环境要求：Windows 10 / 11 + Python 3.10+
  ```bash
  pip install pillow cryptography
  ```
- 双击 `start_clipcast.bat` 静默启动（或运行 `python clipcast_server.py`）。

---

### 安装与使用手机 / 平板端（ClipCast.apk）

1. 让手机或平板连接电脑移动热点（`192.168.137.1`），或者与电脑连在**同一个 Wi-Fi** 下。
2. 从 [Releases](https://github.com/Lunar-mh/clip-cast/releases/latest) 下载 `ClipCast.apk`，或直接在手机/平板浏览器打开电脑地址（热点为 `http://192.168.137.1:18371`，同 Wi-Fi 请查看托盘或本机控制台显示的局域网地址）点击 **「下载安卓 App」** 安装。
3. 打开 **ClipCast**：
   - 若在**同一 Wi-Fi** 下使用，点地址框旁的 **「自动搜索」** 即可发现电脑 IP，输入电脑右下角托盘菜单或网页控制台顶部显示的 **6 位配对码** 完成一次配对（之后自动记住凭据，无需重复输入）；若走电脑热点则免配对直连。
   - 点击 **「开启后台自动接收」**，按界面提示授权 **通知横幅权限** 与 **关闭电池优化（防杀后台）**。
4. 切回 Starnote 或任意软件，电脑端截图复制后即可在后台自动存入 `Pictures/ClipCast` 并收到大图横幅通知。

---

## 从源码打包（可选）

无需安装 Gradle，只需 JDK 11+ 与 Android SDK (`platforms;android-34`、`build-tools;34.0.0`) 编译安卓端：

```bash
python build_apk.py
```

脚本会自动调用 `aapt2`、`javac`、`d8`、`zipalign` 与 `apksigner` 在根目录生成签名后的 `ClipCast.apk`（首次编译会在 `certs/` 自动生成本地签名密钥，已通过 `.gitignore` 排除）。

如需自行打包单文件绿色 PC 端（内置前端与 `ClipCast.apk`）：

```bash
pip install pyinstaller
python build_pc_exe.py
```

---

## 联系方式

如有使用交流、问题反馈或功能建议，欢迎联系：

- **QQ**：`3202484369`
