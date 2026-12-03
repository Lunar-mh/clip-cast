# ClipCast

**Windows 电脑截图实时推送至 Android 平板相册与通知栏（支持热点局域网直连、后台保活、系统托盘控制与网页控制台）。**

适合在平板全屏使用笔记/绘图软件的同时，电脑用截图工具（如 PixPin、`Win + Shift + S`）一截完图，平板无需切换 App 即刻自动保存原图到系统相册并弹出带预览大图的横幅通知。

---

## 核心特性

1. **零操作自动捕获与实时推送**
   - 电脑端通过 Windows `GetClipboardSequenceNumber` 轻量轮询剪贴板位图及复制的图片文件，捕获延迟 `< 300ms`，SHA-256 自动去重。
   - 基于 Server-Sent Events (`/events`) 毫秒级推送给平板，断线自动重连，不堆积过时截图。
2. **专属原生安卓客户端 `ClipCast Pad`（~29 KB，零第三方依赖）**
   - 挂载 Android `Foreground Service` (`dataSync`) + `WifiLock` / `WakeLock`，切到其他笔记软件不被系统后台冻结。
   - 收到截图后通过 `MediaStore` 静默无损存入系统相册 `Pictures/ClipCast/`。
   - 弹出高优先级 `BigPictureStyle` 系统横幅通知，直接预览截图缩略图，点击即可查看原图。
   - 内置浅色卡片风截图画廊与全屏预览弹窗，支持一键分享到其他 App。
3. **兼顾 LocalSend v2 自动发现与推图**
   - 内置自签双向 TLS（mTLS）客户端与热点 ARP 优先扫描，支持在平板仅运行 LocalSend（开启“快速保存”）时自动静默推图。
4. **Windows 原生系统托盘 + 网页控制台 + 热点与同 Wi-Fi 双模式安全隔离**
   - 零第三方依赖 Win32 原生托盘图标（`Shell_NotifyIconW`），支持右键直接查看 **6 位配对码**、随时暂停/恢复自动推送、手动补发、扫描设备。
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
├── clipcast_ctl.ps1        # 后台单实例启停控制脚本
├── start_clipcast.bat      # 一键后台启动
├── stop_clipcast.bat       # 一键停止服务
├── build_apk.py            # 零 Gradle 依赖的 Android APK 编译打包与签名脚本
├── android/                # ClipCast Pad 原生 Java 源码与资源
│   ├── AndroidManifest.xml
│   ├── res/
│   └── src/com/clipcast/pad/
│       ├── ClipCastService.java
│       └── MainActivity.java
└── PROCESS_LOG.md          # 需求分析、排查演进与上线全过程记录
```

---

## 快速开始

### 1. 环境准备（PC 端）

- Windows 10 / 11（支持打开系统**移动热点**，默认网关 `192.168.137.1`）
- Python 3.10+，安装依赖：
  ```bash
  pip install pillow cryptography
  ```

### 2. 启动 PC 端服务

双击 `start_clipcast.bat`，或命令行运行：

```bash
python clipcast_server.py
```

- 电脑右下角系统托盘会出现 **ClipCast** 图标（蓝底绿点表示自动推送开启，灰底橙点表示已暂停）。
- 浏览器访问 `http://127.0.0.1:18371` 可打开控制台。

### 3. 安装与使用平板端（ClipCast Pad）

1. 让平板连接电脑热点，或者与电脑连在**同一个 Wi-Fi** 下。
2. 前往本仓库 [Releases](https://github.com/Lunar-mh/clip-cast/releases/latest) 下载 `ClipCastPad.apk`，或直接在平板浏览器打开电脑地址（热点为 `http://192.168.137.1:18371`，同 Wi-Fi 请查看托盘或本机控制台显示的局域网地址）点击 **「下载平板 App」** 安装。
3. 打开 **ClipCast Pad**：
   - 若在**同一 Wi-Fi** 下使用，点地址框旁的 **「自动搜索」** 即可发现电脑 IP，输入电脑右下角托盘菜单或网页控制台顶部显示的 **6 位配对码** 完成一次配对（之后自动记住凭据，无需重复输入）；若走电脑热点则免配对直连。
   - 点击 **「开启后台自动接收」**，按界面提示授权 **通知横幅权限** 与 **关闭电池优化（防杀后台）**。
4. 切回你的笔记软件，电脑端截图复制后即可在平板后台自动存入 `Pictures/ClipCast` 并收到大图横幅通知。

---

## 从源码编译 APK（可选）

无需安装 Gradle，只需 JDK 11+ 与 Android SDK (`platforms;android-34`、`build-tools;34.0.0`)：

```bash
python build_apk.py
```

脚本会自动调用 `aapt2`、`javac`、`d8`、`zipalign` 与 `apksigner` 在根目录生成签名后的 `ClipCastPad.apk`（首次编译会在 `certs/` 自动生成本地签名密钥，已通过 `.gitignore` 排除）。
