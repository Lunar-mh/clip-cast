import argparse
import ctypes
import hashlib
import hmac
import http.cookies
import io
import ipaddress
import json
import os
import queue
import re
import secrets
import signal
import socket
import subprocess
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

if getattr(sys, "frozen", False):
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BUNDLE_DIR = Path(__file__).resolve().parent
    BASE_DIR = BUNDLE_DIR

CACHE_DIR = BASE_DIR / "cache"
CERT_DIR = BASE_DIR / "certs"
CONFIG_FILE = BASE_DIR / "config.json"
INDEX_FILE = BUNDLE_DIR / "index.html"
PID_FILE = BASE_DIR / "clipcast.pid"

if sys.stdout is None or sys.stderr is None:
    try:
        _log_fh = open(BASE_DIR / "clipcast.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = _log_fh
        if sys.stderr is None:
            sys.stderr = _log_fh
    except OSError:
        pass


def resolve_apk_file() -> Optional[Path]:
    for candidate in (
        BASE_DIR / "ClipCast.apk",
        BUNDLE_DIR / "ClipCast.apk",
        BASE_DIR / "ClipCastPad.apk",
    ):
        if candidate.exists() and candidate.is_file():
            return candidate
    return None

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}
DEFAULT_PORT = 18371
DISCOVERY_PORT = 18372
MAX_HISTORY = 20

VIRTUAL_IFACE_KEYWORDS = (
    "vmware", "vmnet", "vethernet", "hyper-v", "virtualbox",
    "vbox", "vgate", "tailscale", "zerotier", "wintun", "loopback",
    "bluetooth", "npcap", "docker", "wsl",
)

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


@dataclass(eq=False)
class Subscriber:
    conn_id: str
    q: queue.Queue[tuple[str, str]]
    client_type: str = "web"      # web | pad_app
    device_id: str = ""
    device_name: str = ""
    ip: str = ""
    connected_at: str = ""


def is_trusted_local(client_ip: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    if ip_obj.is_loopback:
        return True
    return ip_obj in ipaddress.ip_network("192.168.137.0/24")


def is_client_allowed(client_ip: str, hotspot_only: bool) -> bool:
    if is_trusted_local(client_ip):
        return True
    if hotspot_only:
        return False
    try:
        ip_obj = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    return ip_obj.is_private


_LAN_IP_CACHE_LOCK = threading.Lock()
_LAN_IP_CACHE_TS = 0.0
_LAN_IP_CACHE_LIST: list[str] = []


def get_local_lan_ips(force_refresh: bool = False) -> list[str]:
    global _LAN_IP_CACHE_TS, _LAN_IP_CACHE_LIST
    now = time.monotonic()
    with _LAN_IP_CACHE_LOCK:
        if not force_refresh and _LAN_IP_CACHE_LIST and (now - _LAN_IP_CACHE_TS) < 15.0:
            return list(_LAN_IP_CACHE_LIST)

    ips: list[str] = []
    seen: set[str] = set()

    def add_ip(ip: str) -> None:
        if ip and ip not in seen and ip != "127.0.0.1" and not ip.startswith("169.254."):
            seen.add(ip)
            ips.append(ip)

    try:
        out = subprocess.check_output(
            ["ipconfig"],
            text=True, encoding="gbk", errors="replace", timeout=2,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        hotspot_ips: list[str] = []
        wifi_ips: list[str] = []
        current_adapter = ""
        for line in out.splitlines():
            if line and not line[0].isspace() and line.strip().endswith(":"):
                current_adapter = line.strip()[:-1].lower()
                continue
            m = re.search(r"IPv4[^\d]*(\d+\.\d+\.\d+\.\d+)", line)
            if not m:
                continue
            ip = m.group(1)
            if any(k in current_adapter for k in VIRTUAL_IFACE_KEYWORDS):
                continue
            if ip.startswith("192.168.137."):
                hotspot_ips.append(ip)
            else:
                wifi_ips.append(ip)
        for ip in wifi_ips + hotspot_ips:
            add_ip(ip)
    except Exception:
        pass

    if not ips:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                add_ip(info[4][0])
        except Exception:
            pass

    with _LAN_IP_CACHE_LOCK:
        _LAN_IP_CACHE_LIST = list(ips)
        _LAN_IP_CACHE_TS = now
    return ips


def route_ip_for(remote_ip: str) -> Optional[str]:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((remote_ip, DISCOVERY_PORT))
            ip = s.getsockname()[0]
            if ip and ip != "0.0.0.0":
                return ip
    except OSError:
        pass
    return None


class ShotStore:
    def __init__(self, cache_dir: Path, max_items: int = MAX_HISTORY) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_items = max_items
        self._lock = threading.Lock()
        self._items: deque[ShotItem] = deque(maxlen=max_items)
        self._seq = 0
        self._last_hash: Optional[str] = None
        self._subscribers: set[Subscriber] = set()
        self._cleanup_old_files()

    def _cleanup_old_files(self) -> None:
        for p in self.cache_dir.glob("shot_*.png"):
            try:
                p.unlink()
            except OSError:
                pass

    def subscribe(
        self,
        conn_id: str,
        client_type: str = "web",
        device_id: str = "",
        device_name: str = "",
        ip: str = "",
    ) -> Subscriber:
        sub = Subscriber(
            conn_id=conn_id,
            q=queue.Queue(maxsize=64),
            client_type=client_type,
            device_id=device_id,
            device_name=device_name,
            ip=ip,
            connected_at=datetime.now().strftime("%H:%M:%S"),
        )
        with self._lock:
            self._subscribers.add(sub)
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        with self._lock:
            self._subscribers.discard(sub)

    def get_pad_subscribers(self) -> list[Subscriber]:
        with self._lock:
            return [s for s in self._subscribers if s.client_type == "pad_app"]

    def broadcast(self, event_name: str, payload_obj: object) -> None:
        payload = json.dumps(payload_obj, ensure_ascii=False)
        with self._lock:
            self._broadcast_locked(event_name, payload)

    def _broadcast_locked(
        self,
        event_name: str,
        default_payload: str,
        paused_device_ids: Optional[set[str]] = None,
        override_skipped_payload: Optional[str] = None,
    ) -> None:
        dead: list[Subscriber] = []
        for sub in self._subscribers:
            msg_payload = default_payload
            if (
                override_skipped_payload is not None
                and sub.client_type == "pad_app"
                and paused_device_ids
                and sub.device_id in paused_device_ids
            ):
                msg_payload = override_skipped_payload
            try:
                sub.q.put_nowait((event_name, msg_payload))
            except queue.Full:
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    def add_image(
        self,
        img: Image.Image,
        source: str = "clipboard",
        push_status: str = "pending",
        push_message: str = "",
        paused_device_ids: Optional[set[str]] = None,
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

            default_d = item.to_dict()
            skipped_d = dict(default_d)
            skipped_d["push_status"] = "skipped"
            skipped_d["push_message"] = "电脑端已暂停向此设备推送"

            self._broadcast_locked(
                "shot",
                json.dumps(default_d, ensure_ascii=False),
                paused_device_ids=paused_device_ids,
                override_skipped_payload=json.dumps(skipped_d, ensure_ascii=False),
            )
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
    def __init__(self, store: ShotStore, ls_client: LocalSendClient, config_path: Path, http_port: int) -> None:
        self.store = store
        self.ls_client = ls_client
        self.config_path = config_path
        self.http_port = http_port
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self.tray: Optional[ClipCastTray] = None

        cfg = self._load_config()
        self.auto_push_enabled: bool = bool(cfg.get("auto_push_enabled", True))
        self.target_fingerprint: str = str(cfg.get("target_fingerprint", ""))
        self.last_target_ip: str = str(cfg.get("last_target_ip", ""))
        self.pair_code: str = str(cfg.get("pair_code") or f"{secrets.randbelow(900000) + 100000}")
        self.auth_token: str = str(cfg.get("auth_token") or secrets.token_urlsafe(24))
        self.paused_device_ids: set[str] = set(str(x) for x in (cfg.get("paused_device_ids") or []) if x)
        self._save_config()

        self.devices: list[LocalSendDevice] = []
        self.scanning: bool = False
        self._pair_failures: dict[str, list[float]] = {}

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
            "pair_code": self.pair_code,
            "auth_token": self.auth_token,
            "paused_device_ids": sorted(self.paused_device_ids),
        }
        try:
            self.config_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _notify_state_changed(self) -> None:
        self.store.broadcast("state", self.get_state_dict(include_secret=False))
        if self.tray:
            self.tray.refresh()

    def get_paused_device_ids_copy(self) -> set[str]:
        with self._lock:
            return set(self.paused_device_ids)

    def get_pad_clients_summary(self) -> list[dict]:
        subs = self.store.get_pad_subscribers()
        paused = self.get_paused_device_ids_copy()
        by_id: dict[str, dict] = {}
        for s in subs:
            key = s.device_id or s.conn_id
            by_id[key] = {
                "device_id": key,
                "device_name": s.device_name or s.ip or "Android 设备",
                "ip": s.ip,
                "connected_at": s.connected_at,
                "paused": key in paused,
            }
        return list(by_id.values())

    def toggle_pad_device(self, device_id: str, paused: Optional[bool] = None) -> dict:
        if not device_id:
            return self.get_state_dict(include_secret=False)
        with self._lock:
            if paused is None:
                if device_id in self.paused_device_ids:
                    self.paused_device_ids.discard(device_id)
                else:
                    self.paused_device_ids.add(device_id)
            elif paused:
                self.paused_device_ids.add(device_id)
            else:
                self.paused_device_ids.discard(device_id)
            self._save_config()
        self._notify_state_changed()
        return self.get_state_dict(include_secret=True)

    def reset_pairing(self) -> dict:
        with self._lock:
            self.pair_code = f"{secrets.randbelow(900000) + 100000}"
            self.auth_token = secrets.token_urlsafe(24)
            self._pair_failures.clear()
            self._save_config()
        self._notify_state_changed()
        return self.get_state_dict(include_secret=True)

    def verify_pair_code(self, client_ip: str, code: str) -> tuple[bool, str, Optional[str]]:
        now = time.time()
        with self._lock:
            fails = [t for t in self._pair_failures.get(client_ip, []) if now - t < 60]
            self._pair_failures[client_ip] = fails
            if len(fails) >= 8:
                return False, "尝试次数过多，请 1 分钟后再试", None

            cleaned = (code or "").strip()
            if hmac.compare_digest(cleaned, self.pair_code):
                self._pair_failures.pop(client_ip, None)
                return True, "配对成功", self.auth_token

            fails.append(now)
            self._pair_failures[client_ip] = fails
            return False, "配对码错误", None

    def check_token(self, token: str) -> bool:
        if not token:
            return False
        with self._lock:
            return hmac.compare_digest(token, self.auth_token)

    def get_selected_device(self) -> Optional[LocalSendDevice]:
        with self._lock:
            if not self.devices:
                return None
            if self.target_fingerprint:
                for d in self.devices:
                    if d.fingerprint == self.target_fingerprint:
                        return d
            return self.devices[0]

    def get_state_dict(self, include_secret: bool = False) -> dict:
        lan_urls = [f"http://{ip}:{self.http_port}" for ip in get_local_lan_ips()]
        pad_clients = self.get_pad_clients_summary()
        active_pads = [p for p in pad_clients if not p["paused"]]

        with self._lock:
            selected = None
            if self.devices:
                if self.target_fingerprint:
                    selected = next((d for d in self.devices if d.fingerprint == self.target_fingerprint), None)
                if selected is None:
                    selected = self.devices[0]
            target_lbl = f"{selected.alias} ({selected.ip})" if selected else ""
            if pad_clients:
                target_lbl = f"ClipCast ({len(active_pads)}/{len(pad_clients)} 接收中)"
            d = {
                "auto_push_enabled": self.auto_push_enabled,
                "target_fingerprint": selected.fingerprint if selected else self.target_fingerprint,
                "target_label": target_lbl,
                "scanning": self.scanning,
                "pad_app_connected": len(pad_clients) > 0,
                "pad_app_count": len(pad_clients),
                "pad_clients": pad_clients,
                "paused_device_ids": sorted(self.paused_device_ids),
                "apk_available": resolve_apk_file() is not None,
                "lan_urls": lan_urls,
                "devices": [dev.to_dict() for dev in self.devices],
                "sender_alias": "ClipCast (PC)",
                "sender_fingerprint": self.ls_client.fingerprint,
            }
            if include_secret:
                d["pair_code"] = self.pair_code
            return d

    def notify_clients_changed(self) -> None:
        self._notify_state_changed()

    def set_auto_push(self, enabled: bool) -> dict:
        with self._lock:
            self.auto_push_enabled = bool(enabled)
            self._save_config()
        self._notify_state_changed()
        return self.get_state_dict(include_secret=True)

    def toggle_auto_push(self) -> dict:
        with self._lock:
            self.auto_push_enabled = not self.auto_push_enabled
            self._save_config()
        self._notify_state_changed()
        return self.get_state_dict(include_secret=True)

    def select_device(self, fingerprint: str) -> dict:
        with self._lock:
            self.target_fingerprint = fingerprint
            for d in self.devices:
                if d.fingerprint == fingerprint:
                    self.last_target_ip = d.ip
                    break
            self._save_config()
        self._notify_state_changed()
        return self.get_state_dict(include_secret=True)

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

        pad_clients = self.get_pad_clients_summary()
        if not force and pad_clients:
            active = [p for p in pad_clients if not p["paused"]]
            paused = [p for p in pad_clients if p["paused"]]
            if not active:
                names = "、".join(p["device_name"] for p in paused)
                msg = f"全部已连接设备均已单独暂停 ({names})"
                self.store.update_push_status(shot_id, "skipped", msg)
                return False, msg
            active_names = "、".join(p["device_name"] for p in active)
            if paused:
                paused_names = "、".join(p["device_name"] for p in paused)
                msg = f"已推送至 {active_names}（已跳过暂停设备: {paused_names}）"
            else:
                msg = f"已实时推送至 {active_names} 相册"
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
            msg = "未发现在线的 ClipCast Pad 或 LocalSend 设备"
            self.store.update_push_status(shot_id, "failed", msg)
            return False, msg

        ok, msg = self.ls_client.send_png(device, item.filename, png_bytes)
        if not ok and ("无法连接" in msg or "拒绝" not in msg):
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


def udp_discovery_worker(
    http_port: int,
    hotspot_only: bool,
    stop_event: threading.Event,
) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("0.0.0.0", DISCOVERY_PORT))
        sock.settimeout(1.0)
    except OSError:
        sock.close()
        return

    try:
        while not stop_event.is_set():
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break

            client_ip = addr[0]
            if not is_client_allowed(client_ip, hotspot_only):
                continue
            if not data.startswith(b"CLIPCAST_DISCOVER"):
                continue

            pref = route_ip_for(client_ip)
            all_ips = get_local_lan_ips(force_refresh=True)
            if pref and pref in all_ips:
                all_ips = [pref] + [x for x in all_ips if x != pref]
            elif pref and not pref.startswith("169.254."):
                all_ips = [pref] + all_ips

            payload = {
                "service": "ClipCast",
                "host": socket.gethostname(),
                "port": http_port,
                "preferred_ip": pref or (all_ips[0] if all_ips else "192.168.137.1"),
                "ips": all_ips,
                "requires_pair": not is_trusted_local(client_ip),
            }
            try:
                sock.sendto(json.dumps(payload, ensure_ascii=False).encode("utf-8"), addr)
            except OSError:
                pass
    finally:
        sock.close()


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
            paused_ids = controller.get_paused_device_ids_copy()
            item = store.add_image(
                img,
                source=src,
                push_status="pending" if auto_on else "skipped",
                push_message="正在自动推送至设备..." if auto_on else "自动推送已暂停",
                paused_device_ids=paused_ids if auto_on else None,
            )
            if item is not None and auto_on:
                threading.Thread(target=controller.push_shot, args=(item.id, False), daemon=True).start()


def make_handler(
    store: ShotStore,
    controller: ClipCastController,
    hotspot_only: bool,
    stop_event: threading.Event,
):
    class ClipCastHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            return

        def _check_network(self) -> bool:
            client_ip = self.client_address[0]
            if not is_client_allowed(client_ip, hotspot_only):
                body = b"403 Forbidden: Access limited to private LAN / hotspot."
                self.send_response(HTTPStatus.FORBIDDEN)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return False
            return True

        def _extract_token(self, query: dict) -> str:
            hdr = self.headers.get("X-ClipCast-Token", "").strip()
            if hdr:
                return hdr
            qtok = query.get("token", [""])[0].strip()
            if qtok:
                return qtok
            cookie_hdr = self.headers.get("Cookie", "")
            if cookie_hdr:
                c = http.cookies.SimpleCookie()
                try:
                    c.load(cookie_hdr)
                    if "clipcast_token" in c:
                        return c["clipcast_token"].value.strip()
                except Exception:
                    pass
            return ""

        def _is_authorized(self, query: dict) -> bool:
            client_ip = self.client_address[0]
            if is_trusted_local(client_ip):
                return True
            return controller.check_token(self._extract_token(query))

        def _require_auth(self, query: dict) -> bool:
            if not self._check_network():
                return False
            if self._is_authorized(query):
                return True
            self._send_json({"ok": False, "error": "unauthorized", "requires_pair": True}, status=HTTPStatus.UNAUTHORIZED)
            return False

        def _read_json_body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0 or length > 65536:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def _send_json(self, data: object, status: int = 200, extra_headers: Optional[dict[str, str]] = None) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if not self._check_network():
                return

            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            client_ip = self.client_address[0]
            is_local_pc = False
            try:
                is_local_pc = ipaddress.ip_address(client_ip).is_loopback
            except ValueError:
                pass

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

            if path == "/api/ping":
                self._send_json({
                    "ok": True,
                    "service": "ClipCast",
                    "host": socket.gethostname(),
                    "requires_pair": not is_trusted_local(client_ip),
                    "authorized": self._is_authorized(query),
                    "apk_available": resolve_apk_file() is not None,
                })
                return

            if path in ("/download/ClipCast.apk", "/download/ClipCastPad.apk"):
                apk_path = resolve_apk_file()
                if apk_path is None:
                    self.send_error(HTTPStatus.NOT_FOUND, "ClipCast.apk not built yet")
                    return
                apk_bytes = apk_path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/vnd.android.package-archive")
                self.send_header("Content-Disposition", 'attachment; filename="ClipCast.apk"')
                self.send_header("Content-Length", str(len(apk_bytes)))
                self.end_headers()
                self.wfile.write(apk_bytes)
                return

            if not self._require_auth(query):
                return

            if path == "/api/status":
                self._send_json({
                    "ok": True,
                    "service": "ClipCast",
                    "history_count": len(store.list_history()),
                    "client_ip": client_ip,
                    "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    **controller.get_state_dict(include_secret=is_local_pc),
                })
                return

            if path == "/api/history":
                self._send_json({
                    "items": store.list_history(),
                    "state": controller.get_state_dict(include_secret=is_local_pc),
                })
                return

            if path == "/events":
                client_type = "pad_app" if query.get("client", [""])[0] == "pad_app" else "web"
                dev_id = query.get("device_id", [""])[0].strip() or f"{client_ip}:{id(self)}"
                dev_name = query.get("device_name", [""])[0].strip() or client_ip
                conn_id = f"{client_ip}:{id(self)}:{time.monotonic_ns()}"

                sub = store.subscribe(
                    conn_id=conn_id,
                    client_type=client_type,
                    device_id=dev_id,
                    device_name=dev_name,
                    ip=client_ip,
                )
                if client_type == "pad_app":
                    controller.notify_clients_changed()

                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()

                try:
                    init_state = json.dumps(controller.get_state_dict(include_secret=is_local_pc), ensure_ascii=False)
                    self.wfile.write(f"event: state\ndata: {init_state}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while not stop_event.is_set():
                        try:
                            ev_name, payload = sub.q.get(timeout=15.0)
                            msg = f"event: {ev_name}\ndata: {payload}\n\n".encode("utf-8")
                        except queue.Empty:
                            msg = b": ping\n\n"
                        self.wfile.write(msg)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    store.unsubscribe(sub)
                    if client_type == "pad_app":
                        controller.notify_clients_changed()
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
            if not self._check_network():
                return

            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            client_ip = self.client_address[0]
            body = self._read_json_body()

            if path == "/api/pair":
                ok, msg, token = controller.verify_pair_code(client_ip, str(body.get("code") or ""))
                if not ok:
                    status = 429 if "过多" in msg else 401
                    self._send_json({"ok": False, "message": msg}, status=status)
                    return
                self._send_json(
                    {"ok": True, "message": msg, "token": token},
                    extra_headers={"Set-Cookie": f"clipcast_token={token}; Path=/; HttpOnly; SameSite=Lax"},
                )
                return

            if not self._require_auth(query):
                return

            if path == "/api/reset-pair":
                try:
                    is_local_pc = ipaddress.ip_address(client_ip).is_loopback
                except ValueError:
                    is_local_pc = False
                if not is_local_pc:
                    self._send_json({"ok": False, "message": "仅限电脑本机重置配对码"}, status=403)
                    return
                state = controller.reset_pairing()
                self._send_json({"ok": True, "state": state})
                return

            if path == "/api/toggle":
                if "enabled" in body:
                    state = controller.set_auto_push(bool(body["enabled"]))
                else:
                    state = controller.toggle_auto_push()
                self._send_json({"ok": True, "state": state})
                return

            if path == "/api/pad-toggle":
                dev_id = str(body.get("device_id") or "").strip()
                paused = body.get("paused") if "paused" in body else None
                state = controller.toggle_pad_device(dev_id, paused=paused)
                self._send_json({"ok": True, "state": state})
                return

            if path == "/api/scan":
                devices = controller.scan_devices()
                self._send_json({
                    "ok": True,
                    "devices": [d.to_dict() for d in devices],
                    "state": controller.get_state_dict(include_secret=False),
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
    parser.add_argument("--hotspot-only", action="store_true", help="Restrict access strictly to hotspot 192.168.137.0/24")
    parser.add_argument("--allow-lan", action="store_true", help="(Deprecated, LAN access with pairing code is enabled by default)")
    parser.add_argument("--no-tray", action="store_true", help="Disable Windows system tray icon")
    args = parser.parse_args()

    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")

    store = ShotStore(CACHE_DIR, max_items=MAX_HISTORY)
    ls_client = LocalSendClient(CERT_DIR)
    controller = ClipCastController(store, ls_client, CONFIG_FILE, args.port)
    stop_event = threading.Event()

    def handle_sig(*_args) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    tray: Optional[ClipCastTray] = None
    if not args.no_tray:
        tray = ClipCastTray(
            get_state=lambda: controller.get_state_dict(include_secret=True),
            on_toggle=controller.toggle_auto_push,
            on_toggle_pad=controller.toggle_pad_device,
            on_scan=controller.scan_devices,
            on_push_latest=controller.push_latest,
            on_exit=stop_event.set,
            console_url=f"http://127.0.0.1:{args.port}",
        )
        controller.tray = tray
        tray.start()

    threading.Thread(target=controller.scan_devices, daemon=True).start()
    threading.Thread(target=clipboard_watcher, args=(store, controller, stop_event), daemon=True).start()
    threading.Thread(target=udp_discovery_worker, args=(args.port, args.hotspot_only, stop_event), daemon=True).start()

    server = ReusableThreadingHTTPServer(
        (args.host, args.port),
        make_handler(store, controller, args.hotspot_only, stop_event),
    )
    server.timeout = 1.0

    print(f"[ClipCast] Listening on http://{args.host}:{args.port} (Pair code: {controller.pair_code})")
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
