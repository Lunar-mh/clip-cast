import ctypes
from ctypes import wintypes
from pathlib import Path
import threading
import webbrowser
from typing import Callable

from PIL import Image, ImageDraw

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
MF_GRAYED = 0x00000001
MF_CHECKED = 0x00000008
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

IDM_STATUS = 1001
IDM_TOGGLE = 1002
IDM_SCAN = 1003
IDM_PUSH_LATEST = 1004
IDM_OPEN_WEB = 1005
IDM_EXIT = 1006
IDM_PAD_BASE = 1100
IDM_PAD_MAX = 1120

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class BITMAPV5HEADER(ctypes.Structure):
    _fields_ = [
        ("bV5Size", wintypes.DWORD),
        ("bV5Width", wintypes.LONG),
        ("bV5Height", wintypes.LONG),
        ("bV5Planes", wintypes.WORD),
        ("bV5BitCount", wintypes.WORD),
        ("bV5Compression", wintypes.DWORD),
        ("bV5SizeImage", wintypes.DWORD),
        ("bV5XPelsPerMeter", wintypes.LONG),
        ("bV5YPelsPerMeter", wintypes.LONG),
        ("bV5ClrUsed", wintypes.DWORD),
        ("bV5ClrImportant", wintypes.DWORD),
        ("bV5RedMask", wintypes.DWORD),
        ("bV5GreenMask", wintypes.DWORD),
        ("bV5BlueMask", wintypes.DWORD),
        ("bV5AlphaMask", wintypes.DWORD),
        ("bV5CSType", wintypes.DWORD),
        ("bV5Endpoints", ctypes.c_byte * 36),
        ("bV5GammaRed", wintypes.DWORD),
        ("bV5GammaGreen", wintypes.DWORD),
        ("bV5GammaBlue", wintypes.DWORD),
        ("bV5Intent", wintypes.DWORD),
        ("bV5ProfileData", wintypes.DWORD),
        ("bV5ProfileSize", wintypes.DWORD),
        ("bV5Reserved", wintypes.DWORD),
    ]


user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
user32.CreateIconIndirect.restype = wintypes.HICON
user32.DestroyIcon.argtypes = [wintypes.HICON]
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
gdi32.CreateBitmap.restype = wintypes.HBITMAP
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE


def render_brand_icon(size: int, active: bool = True) -> Image.Image:
    """Render crisp supersampled ClipCast brand icon matching the Android client."""
    canvas = max(size * 8, 512)
    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bg = (29, 100, 232, 255) if active else (100, 116, 139, 255)
    pad = round(canvas * 0.06)
    radius = round(canvas * 0.24)
    draw.rounded_rectangle([pad, pad, canvas - pad, canvas - pad], radius=radius, fill=bg)

    # Outer white photo frame + inner cutout in bg color
    fx0, fy0 = round(canvas * 0.23), round(canvas * 0.27)
    fx1, fy1 = round(canvas * 0.77), round(canvas * 0.73)
    draw.rounded_rectangle([fx0, fy0, fx1, fy1], radius=round(canvas * 0.075), fill=(255, 255, 255, 255))

    inset = round(canvas * 0.068)
    draw.rounded_rectangle(
        [fx0 + inset, fy0 + inset, fx1 - inset, fy1 - inset],
        radius=round(canvas * 0.025),
        fill=bg,
    )

    # Twin mountain peaks inside frame
    base_y = round(canvas * 0.635)
    draw.polygon(
        [
            (round(canvas * 0.335), base_y),
            (round(canvas * 0.468), round(canvas * 0.445)),
            (round(canvas * 0.595), base_y),
        ],
        fill=(255, 255, 255, 255),
    )
    draw.polygon(
        [
            (round(canvas * 0.495), base_y),
            (round(canvas * 0.588), round(canvas * 0.505)),
            (round(canvas * 0.670), base_y),
        ],
        fill=(255, 255, 255, 255),
    )

    # Status dot badge at bottom-right
    cx, cy = round(canvas * 0.815), round(canvas * 0.815)
    r_outer = round(canvas * 0.140)
    r_inner = round(canvas * 0.096)
    draw.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], fill=(255, 255, 255, 255))
    dot = (34, 197, 94, 255) if active else (245, 158, 11, 255)
    draw.ellipse([cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner], fill=dot)

    if size != canvas:
        img = img.resize((size, size), Image.Resampling.LANCZOS)
    return img


def build_ico_file(output_path: Path, active: bool = True) -> Path:
    """Generate a multi-resolution Windows .ico file for the PC executable and shortcuts."""
    base = render_brand_icon(256, active=active)
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base.save(output_path, format="ICO", sizes=sizes)
    return output_path


def _create_pil_hicon(active: bool) -> wintypes.HICON:
    size = 32
    img = render_brand_icon(size, active=active)

    # Top-down 32bpp BGRA DIB for CreateDIBSection
    r, g, b, a = img.split()
    bgra = Image.merge("RGBA", (b, g, r, a)).tobytes()

    bi = BITMAPV5HEADER()
    bi.bV5Size = ctypes.sizeof(BITMAPV5HEADER)
    bi.bV5Width = size
    bi.bV5Height = -size
    bi.bV5Planes = 1
    bi.bV5BitCount = 32
    bi.bV5Compression = 3  # BI_BITFIELDS
    bi.bV5RedMask = 0x00FF0000
    bi.bV5GreenMask = 0x0000FF00
    bi.bV5BlueMask = 0x000000FF
    bi.bV5AlphaMask = 0xFF000000

    hdc = user32.GetDC(None)
    bits = ctypes.c_void_p()
    hbm_color = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    ctypes.memmove(bits, bgra, len(bgra))
    hbm_mask = gdi32.CreateBitmap(size, size, 1, 1, None)
    user32.ReleaseDC(None, hdc)

    ii = ICONINFO()
    ii.fIcon = True
    ii.xHotspot = 0
    ii.yHotspot = 0
    ii.hbmMask = hbm_mask
    ii.hbmColor = hbm_color
    hicon = user32.CreateIconIndirect(ctypes.byref(ii))
    gdi32.DeleteObject(hbm_color)
    gdi32.DeleteObject(hbm_mask)
    return hicon


class ClipCastTray:
    def __init__(
        self,
        get_state: Callable[[], dict],
        on_toggle: Callable[[], None],
        on_toggle_pad: Callable[[str], None],
        on_scan: Callable[[], None],
        on_push_latest: Callable[[], None],
        on_exit: Callable[[], None],
        console_url: str,
    ) -> None:
        self.get_state = get_state
        self.on_toggle = on_toggle
        self.on_toggle_pad = on_toggle_pad
        self.on_scan = on_scan
        self.on_push_latest = on_push_latest
        self.on_exit = on_exit
        self.console_url = console_url

        self._hwnd: wintypes.HWND = None
        self._thread: threading.Thread | None = None
        self._icon_on: wintypes.HICON = None
        self._icon_off: wintypes.HICON = None
        self._wndproc_ref = None
        self._menu_pad_ids: dict[int, str] = {}

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)

    def refresh(self) -> None:
        if not self._hwnd:
            return
        state = self.get_state()
        enabled = bool(state.get("auto_push_enabled"))
        target = state.get("target_label") or "未发现平板"
        tip = f"ClipCast ({'自动推送开启' if enabled else '已暂停'}) · {target}"[:127]

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_ICON | NIF_TIP
        nid.hIcon = self._icon_on if enabled else self._icon_off
        nid.szTip = tip
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _show_menu(self) -> None:
        state = self.get_state()
        enabled = bool(state.get("auto_push_enabled"))
        target = state.get("target_label") or "未检测到设备"
        pair_code = state.get("pair_code") or ""

        menu = user32.CreatePopupMenu()
        if pair_code:
            user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, IDM_STATUS, f"同Wi-Fi配对码: {pair_code}")
        user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, IDM_STATUS, f"目标: {target}"[:60])

        pad_clients = state.get("pad_clients") or []
        self._menu_pad_ids = {}
        if pad_clients:
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            for idx, dev in enumerate(pad_clients[:20]):
                cmd_id = IDM_PAD_BASE + idx
                self._menu_pad_ids[cmd_id] = dev["device_id"]
                paused = bool(dev.get("paused"))
                flags = MF_STRING | (0 if paused else MF_CHECKED)
                label = f"{dev.get('device_name', '设备')} ({'已暂停' if paused else '接收中'})"
                user32.AppendMenuW(menu, flags, cmd_id, label[:58])

        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        toggle_flags = MF_STRING | (MF_CHECKED if enabled else 0)
        user32.AppendMenuW(menu, toggle_flags, IDM_TOGGLE, "全局自动推送 (开启)" if enabled else "全局自动推送 (已暂停)")
        user32.AppendMenuW(menu, MF_STRING, IDM_PUSH_LATEST, "立即推送最新一张截图")
        user32.AppendMenuW(menu, MF_STRING, IDM_SCAN, "重新扫描平板 LocalSend")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, IDM_OPEN_WEB, "打开控制台网页")
        user32.AppendMenuW(menu, MF_STRING, IDM_EXIT, "退出 ClipCast")

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self._hwnd)
        user32.TrackPopupMenu(menu, TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON, pt.x, pt.y, 0, self._hwnd, None)
        user32.PostMessageW(self._hwnd, 0, 0, 0)
        user32.DestroyMenu(menu)

    def _run_loop(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        self._icon_on = _create_pil_hicon(True)
        self._icon_off = _create_pil_hicon(False)

        def add_tray_icon(hwnd: wintypes.HWND) -> None:
            state = self.get_state()
            enabled = bool(state.get("auto_push_enabled"))
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAYICON
            nid.hIcon = self._icon_on if enabled else self._icon_off
            nid.szTip = "ClipCast · 截图实时推送"
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        wm_taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

        def wndproc(hwnd, msg, wparam, lparam):
            if wm_taskbar_created and msg == wm_taskbar_created:
                add_tray_icon(hwnd)
                return 0
            if msg == WM_TRAYICON:
                if lparam == WM_RBUTTONUP:
                    self._show_menu()
                    return 0
                if lparam == WM_LBUTTONUP or lparam == WM_LBUTTONDBLCLK:
                    webbrowser.open(self.console_url)
                    return 0
            elif msg == WM_COMMAND:
                cmd = wparam & 0xFFFF
                if cmd == IDM_TOGGLE:
                    threading.Thread(target=self.on_toggle, daemon=True).start()
                elif cmd == IDM_SCAN:
                    threading.Thread(target=self.on_scan, daemon=True).start()
                elif cmd == IDM_PUSH_LATEST:
                    threading.Thread(target=self.on_push_latest, daemon=True).start()
                elif cmd == IDM_OPEN_WEB:
                    webbrowser.open(self.console_url)
                elif cmd == IDM_EXIT:
                    threading.Thread(target=self.on_exit, daemon=True).start()
                elif IDM_PAD_BASE <= cmd <= IDM_PAD_MAX:
                    dev_id = self._menu_pad_ids.get(cmd)
                    if dev_id:
                        threading.Thread(target=self.on_toggle_pad, args=(dev_id,), daemon=True).start()
                return 0
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                nid = NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = hwnd
                nid.uID = 1
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(wndproc)
        cls_name = "ClipCastTrayWindowClass"
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.hIcon = self._icon_on
        wc.hIconSm = self._icon_on
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        self._hwnd = user32.CreateWindowExW(0, cls_name, "ClipCastTray", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not self._hwnd:
            return

        add_tray_icon(self._hwnd)

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        if self._icon_on:
            user32.DestroyIcon(self._icon_on)
        if self._icon_off:
            user32.DestroyIcon(self._icon_off)
