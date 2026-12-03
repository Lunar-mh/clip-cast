import concurrent.futures
import datetime
import hashlib
import ipaddress
import json
import socket
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

LOCALSEND_PORT = 53317
SENDER_ALIAS = "ClipCast (PC)"


@dataclass
class LocalSendDevice:
    ip: str
    port: int
    protocol: str
    alias: str
    version: str
    device_model: str
    device_type: str
    fingerprint: str
    last_seen: str

    def to_dict(self) -> dict:
        return asdict(self)


class LocalSendClient:
    def __init__(self, cert_dir: Path) -> None:
        self.cert_dir = cert_dir
        self.cert_file = cert_dir / "client.crt"
        self.key_file = cert_dir / "client.key"
        self.fingerprint = self._ensure_cert()
        self._ssl_ctx = self._build_ssl_context()
        self._https_opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=self._ssl_ctx),
        )
        self._http_opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
        )

    def _ensure_cert(self) -> str:
        self.cert_dir.mkdir(parents=True, exist_ok=True)
        if not self.cert_file.exists() or not self.key_file.exists():
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ClipCast")])
            now = datetime.datetime.now(datetime.timezone.utc)
            cert = (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(issuer)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=3650))
                .sign(key, hashes.SHA256())
            )
            self.key_file.write_bytes(
                key.private_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PrivateFormat.TraditionalOpenSSL,
                    encryption_algorithm=serialization.NoEncryption(),
                )
            )
            self.cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        else:
            cert = x509.load_pem_x509_certificate(self.cert_file.read_bytes())

        return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest().upper()

    def _build_ssl_context(self) -> ssl.SSLContext:
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except FileNotFoundError:
            ctx = ssl._SSLContext.__new__(ssl.SSLContext, ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.load_cert_chain(certfile=str(self.cert_file), keyfile=str(self.key_file))
        return ctx

    def _opener_for(self, protocol: str):
        return self._https_opener if protocol == "https" else self._http_opener

    def _sender_info(self, protocol: str) -> dict:
        return {
            "alias": SENDER_ALIAS,
            "version": "2.1",
            "deviceModel": "Windows PC",
            "deviceType": "desktop",
            "fingerprint": self.fingerprint,
            "port": LOCALSEND_PORT,
            "protocol": protocol,
            "download": False,
        }

    def probe_ip(self, ip: str, timeout: float = 0.6) -> Optional[LocalSendDevice]:
        try:
            with socket.create_connection((ip, LOCALSEND_PORT), timeout=timeout):
                pass
        except OSError:
            return None

        for proto in ("https", "http"):
            url = f"{proto}://{ip}:{LOCALSEND_PORT}/api/localsend/v2/info"
            try:
                with self._opener_for(proto).open(url, timeout=1.8) as resp:
                    if resp.status != 200:
                        continue
                    data = json.loads(resp.read().decode("utf-8"))
                    return LocalSendDevice(
                        ip=ip,
                        port=LOCALSEND_PORT,
                        protocol=proto,
                        alias=str(data.get("alias") or ip),
                        version=str(data.get("version") or "2.0"),
                        device_model=str(data.get("deviceModel") or ""),
                        device_type=str(data.get("deviceType") or "mobile"),
                        fingerprint=str(data.get("fingerprint") or ip),
                        last_seen=datetime.datetime.now().strftime("%H:%M:%S"),
                    )
            except Exception:
                continue
        return None

    @staticmethod
    def _fast_neighbor_ips(preferred_ips: Optional[list[str]] = None) -> list[str]:
        candidates: list[str] = []
        seen: set[str] = set()

        def add_ip(raw: str) -> None:
            try:
                ip_obj = ipaddress.ip_address(raw)
            except ValueError:
                return
            if raw not in seen and ip_obj in ipaddress.ip_network("192.168.137.0/24") and raw not in ("192.168.137.1", "192.168.137.255"):
                seen.add(raw)
                candidates.append(raw)

        for ip in (preferred_ips or []):
            add_ip(ip)

        try:
            arp_out = subprocess.check_output(["arp", "-a"], text=True, encoding="gbk", errors="replace", timeout=2)
            for line in arp_out.splitlines():
                parts = line.split()
                if parts and parts[0].startswith("192.168.137."):
                    add_ip(parts[0])
        except Exception:
            pass
        return candidates

    def discover_devices(self, preferred_ips: Optional[list[str]] = None) -> list[LocalSendDevice]:
        fast_ips = self._fast_neighbor_ips(preferred_ips)
        devices: list[LocalSendDevice] = []
        if fast_ips:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(24, len(fast_ips))) as pool:
                for dev in pool.map(lambda ip: self.probe_ip(ip, 0.4), fast_ips):
                    if dev is not None:
                        devices.append(dev)

        if not devices:
            fast_set = set(fast_ips)
            rest_ips = [f"192.168.137.{host}" for host in range(2, 255) if f"192.168.137.{host}" not in fast_set]
            with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
                for dev in pool.map(lambda ip: self.probe_ip(ip, 0.3), rest_ips):
                    if dev is not None:
                        devices.append(dev)

        def rank(d: LocalSendDevice):
            name_l = d.alias.lower()
            is_pad = ("pad" in name_l) or ("tablet" in d.device_type.lower())
            return (0 if is_pad else 1, d.alias.lower(), d.ip)

        devices.sort(key=rank)
        return devices

    def send_png(self, device: LocalSendDevice, filename: str, png_bytes: bytes) -> tuple[bool, str]:
        file_id = uuid.uuid4().hex[:12]
        sha256_hex = hashlib.sha256(png_bytes).hexdigest()
        prepare_payload = {
            "info": self._sender_info(device.protocol),
            "files": {
                file_id: {
                    "id": file_id,
                    "fileName": filename,
                    "size": len(png_bytes),
                    "fileType": "image/png",
                    "sha256": sha256_hex,
                }
            },
        }
        opener = self._opener_for(device.protocol)
        base_url = f"{device.protocol}://{device.ip}:{device.port}"

        req_prepare = urllib.request.Request(
            f"{base_url}/api/localsend/v2/prepare-upload",
            data=json.dumps(prepare_payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with opener.open(req_prepare, timeout=6) as resp:
                if resp.status == 204:
                    return True, f"已接收 ({device.alias})"
                prep_data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 403:
                return False, "平板拒绝自动接收：请在 LocalSend 打开「快速保存」"
            if e.code == 409:
                return False, "平板 LocalSend 正在忙碌/已有弹窗等待确认"
            return False, f"平板返回 HTTP {e.code}"
        except (TimeoutError, socket.timeout):
            return False, f"等待 {device.alias} 响应超时：可能未开「快速保存」，或切后台后 LocalSend 被系统冻结"
        except urllib.error.URLError as e:
            reason = str(e.reason)
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                return False, f"连接 {device.alias} 超时：可能平板已息屏，或切后台后 LocalSend 被系统冻结"
            if "10061" in reason or "refused" in reason.lower():
                return False, f"{device.alias} 拒绝连接：平板端 LocalSend 未运行或已被系统清理"
            return False, f"无法连接 {device.alias} ({device.ip}): {reason}"
        except OSError as e:
            return False, f"连接 {device.alias} 异常: {e}"
        except Exception as e:
            return False, f"握手失败: {e}"

        session_id = prep_data.get("sessionId")
        files_map = prep_data.get("files") or {}
        token = files_map.get(file_id)
        if not session_id or not token:
            return False, "平板未返回上传令牌（可能已在平板取消）"

        qs = urllib.parse.urlencode({
            "sessionId": session_id,
            "fileId": file_id,
            "token": token,
        })
        req_upload = urllib.request.Request(
            f"{base_url}/api/localsend/v2/upload?{qs}",
            data=png_bytes,
            headers={"Content-Type": "application/octet-stream"},
            method="POST",
        )
        try:
            with opener.open(req_upload, timeout=20) as resp:
                if 200 <= resp.status < 300:
                    return True, f"已自动送达 {device.alias}"
                return False, f"上传返回 HTTP {resp.status}"
        except urllib.error.HTTPError as e:
            return False, f"上传被拒绝 (HTTP {e.code})"
        except Exception as e:
            return False, f"上传中断: {e}"
