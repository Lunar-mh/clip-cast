import argparse
import ctypes
import hashlib
import io
import ipaddress
import json
import os
import queue
import signal
import sys
import threading
import time
import urllib.parse
from collections import deque
from dataclasses import dataclass, asdict
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from PIL import Image, ImageGrab

from localsend_client import LocalSendClient, LocalSendDevice
from tray_app import ClipCastTray

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
CERT_DIR = BASE_DIR / "certs"
CONFIG_FILE = BASE_DIR / "config.json"
INDEX_FILE = BASE_DIR / "index.html"
APK_FILE = BASE_DIR / "ClipCastPad.apk"
PID_FILE = BASE_DIR / "clipcast.pid"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}
DEFAULT_PORT = 18371
MAX_HISTORY = 20

user32 = ctypes.windll.user32
user32.GetClipboardSequenceNumber.restype = ctypes.c_uint32


@dataclass
class ShotItem:
    id: str
    seq: int
    ts: str
    width: int
    height: int
    size_bytes: int
    filename: str
    source: str
    push_status: str = "pending"   # pending | delivered | failed | skipped
    push_message: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["url"] = f"/shots/{self.filename}"
        return d


class ShotStore:
    def __init__(self, cache_dir: Path, max_items: int = MAX_HISTORY) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_items = max_items
        self._lock = threading.Lock()
        self._items: deque[ShotItem] = deque(maxlen=max_items)
        self._seq = 0
        self._last_hash: Optional[str] = None
        self._subscribers: set[queue.Queue[tuple[str, str]]] = set()
        self._cleanup_old_files()

    def _cleanup_old_files(self) -> None:
        for p in self.cache_dir.glob("shot_*.png"):
            try:
                p.unlink()
            except OSError:
                pass

    def subscribe(self) -> queue.Queue[tuple[str, str]]:
        q: queue.Queue[tuple[str, str]] = queue.Queue(maxsize=64)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[tuple[str, str]]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def broadcast(self, event_name: str, payload_obj: object) -> None:
        payload = json.dumps(payload_obj, ensure_ascii=False)
        with self._lock:
            self._broadcast_locked(event_name, payload)

    def _broadcast_locked(self, event_name: str, payload: str) -> None:
        dead: list[queue.Queue[tuple[str, str]]] = []
        for q in self._subscribers:
            try:
                q.put_nowait((event_name, payload))
            except queue.Full:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

    def add_image(
        self,
        img: Image.Image,
        source: str = "clipboard",
        push_status: str = "pending",
        push_message: str = "",
    ) -> Optional[ShotItem]:
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")

        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        png_bytes = buf.getvalue()
        digest = hashlib.sha256(png_bytes).hexdigest()

        with self._lock:
            if digest == self._last_hash:
                return None
            self._last_hash = digest
            self._seq += 1
            now = datetime.now()
            shot_id = f"{now.strftime('%Y%m%d_%H%M%S')}_{self._seq:04d}_{digest[:6]}"
            filename = f"shot_{shot_id}.png"
            target_path = self.cache_dir / filename
            target_path.write_bytes(png_bytes)

            if len(self._items) == self._items.maxlen and self._items:
                oldest = self._items[0]
                old_path = self.cache_dir / oldest.filename
                try:
                    if old_path.exists():
                        old_path.unlink()
                except OSError:
                    pass

            item = ShotItem(
                id=shot_id,
                seq=self._seq,
                ts=now.strftime("%H:%M:%S"),
                width=img.width,
                height=img.height,
                size_bytes=len(png_bytes),
                filename=filename,
                source=source,
                push_status=push_status,
                push_message=push_message,
            )
            self._items.append(item)
            self._broadcast_locked("shot", json.dumps(item.to_dict(), ensure_ascii=False))
            return item

    def update_push_status(self, shot_id: str, status: str, message: str) -> Optional[ShotItem]:
        with self._lock:
            for item in self._items:
                if item.id == shot_id:
                    item.push_status = status
                    item.push_message = message
                    self._broadcast_locked("shot_update", json.dumps(item.to_dict(), ensure_ascii=False))
                    return item
        return None

    def get_item(self, shot_id: str) -> Optional[ShotItem]:
        with self._lock:
            for item in self._items:
                if item.id == shot_id:
                    return item
        return None

    def get_latest(self) -> Optional[ShotItem]:
        with self._lock:
            if not self._items:
                return None
            return self._items[-1]

    def list_history(self) -> list[dict]:
        with self._lock:
            return [item.to_dict() for item in reversed(self._items)]

    def get_file(self, filename: str) -> Optional[Path]:
        if "/" in filename or "\\" in filename or ".." in filename:
            return None
        path = self.cache_dir / filename
        if path.exists() and path.is_file():
            return path
        return None


class ClipCastController:
    def __init__(self, store: ShotStore, ls_client: LocalSendClient, config_path: Path) -> None:
        self.store = store
        self.ls_client = ls_client
        self.config_path = config_path
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self.tray: Optional[ClipCastTray] = None

        cfg = self._load_config()
        self.auto_push_enabled: bool = bool(cfg.get("auto_push_enabled", True))
        self.target_fingerprint: str = str(cfg.get("target_fingerprint", ""))
        self.last_target_ip: str = str(cfg.get("last_target_ip", ""))
        self.devices: list[LocalSendDevice] = []
        self.scanning: bool = False
        self.pad_app_clients: set[str] = set()

    def _load_config(self) -> dict:
        if self.config_path.exists():
            try:
                return json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {}

    def _save_config(self) -> None:
        data = {
            "auto_push_enabled": self.auto_push_enabled,
            "target_fingerprint": self.target_fingerprint,
            "last_target_ip": self.last_target_ip,
        }
        try:
            self.config_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _notify_state_changed(self) -> None:
        self.store.broadcast("state", self.get_state_dict())
        if self.tray:
            self.tray.refresh()

    def get_selected_device(self) -> Optional[LocalSendDevice]:
        with self._lock:
            if not self.devices:
                return None
            if self.target_fingerprint:
                for d in self.devices:
                    if d.fingerprint == self.target_fingerprint:
                        return d
            return self.devices[0]

    def get_state_dict(self) -> dict:
        with self._lock:
            selected = None
            if self.devices:
                if self.target_fingerprint:
                    selected = next((d for d in self.devices if d.fingerprint == self.target_fingerprint), None)
                if selected is None:
                    selected = self.devices[0]
            target_lbl = f"{selected.alias} ({selected.ip})" if selected else ""
            if self.pad_app_clients:
                target_lbl = f"ClipCast Pad ({len(self.pad_app_clients)}台在线)"
            return {
                "auto_push_enabled": self.auto_push_enabled,
                "target_fingerprint": selected.fingerprint if selected else self.target_fingerprint,
                "target_label": target_lbl,
                "scanning": self.scanning,
                "pad_app_connected": len(self.pad_app_clients) > 0,
                "pad_app_count": len(self.pad_app_clients),
                "apk_available": APK_FILE.exists(),
                "devices": [d.to_dict() for d in self.devices],
                "sender_alias": "ClipCast (PC)",
                "sender_fingerprint": self.ls_client.fingerprint,
            }

    def register_pad_client(self, client_token: str) -> None:
        with self._lock:
            self.pad_app_clients.add(client_token)
        self._notify_state_changed()

    def unregister_pad_client(self, client_token: str) -> None:
        with self._lock:
            self.pad_app_clients.discard(client_token)
        self._notify_state_changed()

    def set_auto_push(self, enabled: bool) -> dict:
        with self._lock:
            self.auto_push_enabled = bool(enabled)
            self._save_config()
        self._notify_state_changed()
        return self.get_state_dict()

    def toggle_auto_push(self) -> dict:
        with self._lock:
            self.auto_push_enabled = not self.auto_push_enabled
            self._save_config()
        self._notify_state_changed()
        return self.get_state_dict()

    def select_device(self, fingerprint: str) -> dict:
        with self._lock:
            self.target_fingerprint = fingerprint
            for d in self.devices:
                if d.fingerprint == fingerprint:
                    self.last_target_ip = d.ip
                    break
            self._save_config()
        self._notify_state_changed()
        return self.get_state_dict()

    def scan_devices(self) -> list[LocalSendDevice]:
        with self._scan_lock:
            with self._lock:
                self.scanning = True
                preferred = [self.last_target_ip] if self.last_target_ip else []
            self._notify_state_changed()

            found = self.ls_client.discover_devices(preferred_ips=preferred)
            with self._lock:
                self.devices = found
                self.scanning = False
                if found:
                    matched = None
                    if self.target_fingerprint:
                        matched = next((d for d in found if d.fingerprint == self.target_fingerprint), None)
                    if matched is None:
                        matched = found[0]
                        self.target_fingerprint = matched.fingerprint
                    self.last_target_ip = matched.ip
                    self._save_config()
            self._notify_state_changed()
            return found

    def push_shot(self, shot_id: str, force: bool = False) -> tuple[bool, str]:
        item = self.store.get_item(shot_id)
        if item is None:
            return False, "截图已过期或不存在"

        if not force and not self.auto_push_enabled:
            self.store.update_push_status(shot_id, "skipped", "自动推送已暂停")
            return False, "自动推送已暂停"

        with self._lock:
            has_pad_app = len(self.pad_app_clients) > 0
        if not force and has_pad_app:
            msg = "已通过 ClipCast Pad 实时推送至平板相册"
            self.store.update_push_status(shot_id, "delivered", msg)
            return True, msg

        file_path = self.store.get_file(item.filename)
        if file_path is None:
            self.store.update_push_status(shot_id, "failed", "本地缓存文件不存在")
            return False, "本地缓存文件不存在"

        self.store.update_push_status(shot_id, "pending", "正在发送至平板...")
        png_bytes = file_path.read_bytes()

        device = self.get_selected_device()
        if device is None:
            self.scan_devices()
            device = self.get_selected_device()

        if device is None:
            msg = "未发现开启 LocalSend 的平板（请确认热点连接且 LocalSend 正在运行）"
            self.store.update_push_status(shot_id, "failed", msg)
            return False, msg

        ok, msg = self.ls_client.send_png(device, item.filename, png_bytes)
        if not ok and ("无法连接" in msg or "拒绝" not in msg):
            # Retry once after re-discovering in case tablet hotspot IP changed
            prev_ip = device.ip
            self.scan_devices()
            refreshed = self.get_selected_device()
            if refreshed is not None and refreshed.ip != prev_ip:
                ok, msg = self.ls_client.send_png(refreshed, item.filename, png_bytes)

        self.store.update_push_status(shot_id, "delivered" if ok else "failed", msg)
        return ok, msg

    def push_latest(self) -> None:
        latest = self.store.get_latest()
        if latest:
            self.push_shot(latest.id, force=True)


def grab_clipboard_image() -> Optional[tuple[Image.Image, str]]:
    for _ in range(5):
        try:
            data = ImageGrab.grabclipboard()
        except OSError:
            time.sleep(0.06)
            continue

        if isinstance(data, Image.Image):
            return data, "clipboard_image"

        if isinstance(data, list):
            for raw_path in data:
                p = Path(raw_path)
                if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                    try:
                        with Image.open(p) as im:
                            im.load()
                            return im.copy(), f"clipboard_file:{p.name}"
                    except Exception:
                        continue
        return None
    return None


def clipboard_watcher(
    store: ShotStore,
    controller: ClipCastController,
    stop_event: threading.Event,
    poll_sec: float = 0.25,
) -> None:
    last_seq = user32.GetClipboardSequenceNumber()
    initial = grab_clipboard_image()
    if initial is not None:
        img, src = initial
        store.add_image(img, source=src, push_status="skipped", push_message="启动前剪贴板已有图片")

    while not stop_event.is_set():
        time.sleep(poll_sec)
        try:
            seq = user32.GetClipboardSequenceNumber()
        except Exception:
            continue
        if seq == last_seq:
            continue
        last_seq = seq
        time.sleep(0.05)
        grabbed = grab_clipboard_image()
        if grabbed is not None:
            img, src = grabbed
            auto_on = controller.auto_push_enabled
            item = store.add_image(
                img,
                source=src,
                push_status="pending" if auto_on else "skipped",
                push_message="正在自动推送至平板..." if auto_on else "自动推送已暂停",
            )
            if item is not None and auto_on:
                threading.Thread(target=controller.push_shot, args=(item.id, False), daemon=True).start()


def is_client_allowed(client_ip: str, allow_lan: bool) -> bool:
    try:
        ip_obj = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    if ip_obj.is_loopback:
        return True
    if ip_obj in ipaddress.ip_network("192.168.137.0/24"):
        return True
    if allow_lan and ip_obj.is_private:
        return True
    return False


def make_handler(
    store: ShotStore,
    controller: ClipCastController,
    allow_lan: bool,
    stop_event: threading.Event,
):
    class ClipCastHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            return

        def _check_access(self) -> bool:
            client_ip = self.client_address[0]
            if not is_client_allowed(client_ip, allow_lan):
                body = b"403 Forbidden: Only hotspot (192.168.137.0/24) and localhost are allowed."
                self.send_response(HTTPStatus.FORBIDDEN)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return False
            return True

        def _read_json_body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0 or length > 65536:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def _send_json(self, data: object, status: int = 200) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if not self._check_access():
                return

            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                if not INDEX_FILE.exists():
                    self.send_error(HTTPStatus.NOT_FOUND, "index.html not found")
                    return
                content = INDEX_FILE.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return

            if path == "/api/status":
                self._send_json({
                    "ok": True,
                    "service": "ClipCast",
                    "history_count": len(store.list_history()),
                    "client_ip": self.client_address[0],
                    "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    **controller.get_state_dict(),
                })
                return

            if path == "/api/history":
                self._send_json({
                    "items": store.list_history(),
                    "state": controller.get_state_dict(),
                })
                return

            if path == "/events":
                is_pad_app = query.get("client", [""])[0] == "pad_app"
                pad_token = f"{self.client_address[0]}:{id(self)}"
                if is_pad_app:
                    controller.register_pad_client(pad_token)

                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()

                q = store.subscribe()
                try:
                    init_state = json.dumps(controller.get_state_dict(), ensure_ascii=False)
                    self.wfile.write(f"event: state\ndata: {init_state}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while not stop_event.is_set():
                        try:
                            ev_name, payload = q.get(timeout=15.0)
                            msg = f"event: {ev_name}\ndata: {payload}\n\n".encode("utf-8")
                        except queue.Empty:
                            msg = b": ping\n\n"
                        self.wfile.write(msg)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    store.unsubscribe(q)
                    if is_pad_app:
                        controller.unregister_pad_client(pad_token)
                return

            if path == "/download/ClipCastPad.apk":
                if not APK_FILE.exists():
                    self.send_error(HTTPStatus.NOT_FOUND, "ClipCastPad.apk not built yet")
                    return
                apk_bytes = APK_FILE.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/vnd.android.package-archive")
                self.send_header("Content-Disposition", 'attachment; filename="ClipCastPad.apk"')
                self.send_header("Content-Length", str(len(apk_bytes)))
                self.end_headers()
                self.wfile.write(apk_bytes)
                return

            if path.startswith("/shots/"):
                filename = urllib.parse.unquote(path[len("/shots/"):])
                file_path = store.get_file(filename)
                if file_path is None:
                    self.send_error(HTTPStatus.NOT_FOUND, "Shot not found")
                    return
                data = file_path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "public, max-age=86400")
                if query.get("download", ["0"])[0] == "1":
                    self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

        def do_POST(self) -> None:
            if not self._check_access():
                return

            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()

            if path == "/api/toggle":
                if "enabled" in body:
                    state = controller.set_auto_push(bool(body["enabled"]))
                else:
                    state = controller.toggle_auto_push()
                self._send_json({"ok": True, "state": state})
                return

            if path == "/api/scan":
                devices = controller.scan_devices()
                self._send_json({
                    "ok": True,
                    "devices": [d.to_dict() for d in devices],
                    "state": controller.get_state_dict(),
                })
                return

            if path == "/api/select-device":
                fp = str(body.get("fingerprint") or "")
                state = controller.select_device(fp)
                self._send_json({"ok": True, "state": state})
                return

            if path == "/api/push-shot":
                shot_id = str(body.get("id") or "")
                ok, msg = controller.push_shot(shot_id, force=True)
                item = store.get_item(shot_id)
                self._send_json({
                    "ok": ok,
                    "message": msg,
                    "item": item.to_dict() if item else None,
                })
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    return ClipCastHandler


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        _, exc, _ = sys.exc_info()
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


def main() -> None:
    parser = argparse.ArgumentParser(description="ClipCast - Real-time PC screenshot pusher for tablet")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Listen port (default: {DEFAULT_PORT})")
    parser.add_argument("--allow-lan", action="store_true", help="Allow all private RFC1918 LAN IPs besides hotspot")
    parser.add_argument("--no-tray", action="store_true", help="Disable Windows system tray icon")
    args = parser.parse_args()

    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")

    store = ShotStore(CACHE_DIR, max_items=MAX_HISTORY)
    ls_client = LocalSendClient(CERT_DIR)
    controller = ClipCastController(store, ls_client, CONFIG_FILE)
    stop_event = threading.Event()

    def handle_sig(*_args) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    tray: Optional[ClipCastTray] = None
    if not args.no_tray:
        tray = ClipCastTray(
            get_state=controller.get_state_dict,
            on_toggle=controller.toggle_auto_push,
            on_scan=controller.scan_devices,
            on_push_latest=controller.push_latest,
            on_exit=stop_event.set,
            console_url=f"http://127.0.0.1:{args.port}",
        )
        controller.tray = tray
        tray.start()

    threading.Thread(target=controller.scan_devices, daemon=True).start()
    threading.Thread(target=clipboard_watcher, args=(store, controller, stop_event), daemon=True).start()

    server = ReusableThreadingHTTPServer(
        (args.host, args.port),
        make_handler(store, controller, args.allow_lan, stop_event),
    )
    server.timeout = 1.0

    print(f"[ClipCast] Listening on http://{args.host}:{args.port} (Hotspot: http://192.168.137.1:{args.port})")
    try:
        while not stop_event.is_set():
            server.handle_request()
    finally:
        stop_event.set()
        if tray:
            tray.stop()
        server.server_close()
        try:
            if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
                PID_FILE.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
