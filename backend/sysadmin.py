"""Módulo de telemetría, diagnósticos rápidos y ejecución segura en Debian."""

from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil
import requests

from backend.database import PROJECT_ROOT
from backend.media_handler import get_temp_dir, process_image_bytes

DIAGNOSTIC_COMMANDS: dict[str, dict[str, str]] = {
    "net": {
        "label": "Estado Red",
        "linux": "ip -br addr && echo '--- RUTAS ---' && ip route && echo '--- DNS ---' && cat /etc/resolv.conf",
        "fallback": "ipconfig",
    },
    "services": {
        "label": "Servicios fallidos",
        "linux": "systemctl --failed --no-pager || systemctl list-units --state=failed --no-pager",
        "fallback": "echo 'systemctl solo está disponible en sistemas Linux con systemd.'",
    },
    "ports": {
        "label": "Puertos abiertos",
        "linux": "ss -tulnp",
        "fallback": "netstat -an",
    },
    "disk": {
        "label": "Uso de disco",
        "linux": "df -hT --exclude-type=tmpfs --exclude-type=devtmpfs",
        "fallback": "df -h",
    },
}

BLOCKED_PATTERNS = (
    "rm -rf /",
    "rm -rf /*",
    "mkfs.",
    ":(){ :|:& };:",
    "dd if=/dev/zero of=/dev/sd",
    "dd if=/dev/zero of=/dev/nvme",
    "> /dev/sda",
    "> /dev/nvme",
)


def _format_uptime(boot_ts: float) -> str:
    elapsed = max(0, int(time.time() - boot_ts))
    days, rem = divmod(elapsed, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)


def _check_ollama_status(ollama_url: str) -> dict[str, Any]:
    url = ollama_url.rstrip("/")
    try:
        resp = requests.get(f"{url}/api/tags", timeout=1.5)
        if resp.status_code == 200:
            data = resp.json()
            models = data.get("models", []) or []
            return {
                "online": True,
                "url": url,
                "model_count": len(models),
            }
        return {"online": False, "url": url, "model_count": 0, "detail": f"HTTP {resp.status_code}"}
    except requests.RequestException as exc:
        return {"online": False, "url": url, "model_count": 0, "detail": str(exc)}


def get_telemetry(ollama_url: str) -> dict[str, Any]:
    """Recopila métricas en tiempo real de CPU, RAM, disco, red y estado de Ollama."""
    cpu_percent = psutil.cpu_percent(interval=0.1)
    freq = psutil.cpu_freq()
    vm = psutil.virtual_memory()

    disk_target = "/" if os.name != "nt" else str(PROJECT_ROOT.anchor or Path.cwd().anchor)
    try:
        disk = psutil.disk_usage(disk_target)
    except OSError:
        disk = psutil.disk_usage(str(PROJECT_ROOT))

    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()
    interfaces: list[dict[str, Any]] = []
    primary_ip = "127.0.0.1"

    for if_name, addr_list in addrs.items():
        if if_name.lower().startswith("lo"):
            continue
        is_up = bool(stats.get(if_name) and stats[if_name].isup)
        for addr in addr_list:
            if addr.family == socket.AF_INET and not addr.address.startswith("127."):
                interfaces.append(
                    {
                        "name": if_name,
                        "ip": addr.address,
                        "netmask": addr.netmask or "",
                        "up": is_up,
                    }
                )
                if primary_ip == "127.0.0.1" and is_up:
                    primary_ip = addr.address

    if primary_ip == "127.0.0.1" and interfaces:
        primary_ip = interfaces[0]["ip"]

    load_avg: list[float] = []
    if hasattr(os, "getloadavg"):
        try:
            load_avg = [round(v, 2) for v in os.getloadavg()]
        except OSError:
            load_avg = []

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "host": {
            "hostname": socket.gethostname(),
            "system": platform.system(),
            "release": platform.release(),
            "arch": platform.machine(),
            "uptime": _format_uptime(psutil.boot_time()),
        },
        "cpu": {
            "percent": round(cpu_percent, 1),
            "cores_physical": psutil.cpu_count(logical=False) or 0,
            "cores_logical": psutil.cpu_count(logical=True) or 0,
            "freq_mhz": round(freq.current, 0) if freq else 0,
            "load_avg": load_avg,
        },
        "ram": {
            "total_gb": round(vm.total / (1024**3), 2),
            "used_gb": round(vm.used / (1024**3), 2),
            "available_gb": round(vm.available / (1024**3), 2),
            "percent": round(vm.percent, 1),
        },
        "disk": {
            "mount": disk_target,
            "total_gb": round(disk.total / (1024**3), 1),
            "used_gb": round(disk.used / (1024**3), 1),
            "free_gb": round(disk.free / (1024**3), 1),
            "percent": round(disk.percent, 1),
        },
        "network": {
            "local_ip": primary_ip,
            "interfaces": interfaces,
        },
        "ollama": _check_ollama_status(ollama_url),
    }


def _run_shell(command: str, timeout: int) -> dict[str, Any]:
    started = time.perf_counter()
    if os.name != "nt":
        shell_bin = "/bin/bash" if Path("/bin/bash").exists() else "/bin/sh"
        argv = [shell_bin, "-lc", command]
    else:
        argv = ["powershell", "-NoProfile", "-Command", command]

    try:
        proc = subprocess.run(
            argv,
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        return {
            "command": command,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "returncode": proc.returncode,
            "duration_ms": duration_ms,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        stdout_text = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr_text = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return {
            "command": command,
            "stdout": stdout_text,
            "stderr": (stderr_text + f"\n[Timeout superado tras {timeout}s]").strip(),
            "returncode": 124,
            "duration_ms": duration_ms,
            "timed_out": True,
        }


def run_quick_diagnostic(kind: str, timeout: int = 15) -> dict[str, Any]:
    """Ejecuta uno de los diagnósticos rápidos de solo lectura."""
    spec = DIAGNOSTIC_COMMANDS.get(kind)
    if not spec:
        raise ValueError(f"Diagnóstico desconocido: {kind}")

    command = spec["linux"] if os.name != "nt" else spec["fallback"]
    result = _run_shell(command, timeout=timeout)
    result["kind"] = kind
    result["label"] = spec["label"]
    return result


def execute_confirmed_command(command: str, confirmed: bool, timeout: int = 25) -> dict[str, Any]:
    """Ejecuta un comando del sistema únicamente si confirmed=True."""
    if confirmed is not True:
        raise PermissionError(
            "Ejecución denegada: se requiere confirmación explícita del usuario (confirmed=true)."
        )

    clean_cmd = (command or "").strip()
    if not clean_cmd:
        raise ValueError("El comando está vacío.")

    lowered = " ".join(clean_cmd.lower().split())
    for pattern in BLOCKED_PATTERNS:
        if pattern in lowered:
            raise ValueError(
                f"Comando bloqueado por seguridad preventiva (patrón destructivo detectado: '{pattern}')."
            )

    return _run_shell(clean_cmd, timeout=max(3, min(timeout, 120)))


def capture_desktop_screenshot() -> dict[str, Any]:
    """Captura la pantalla actual en Debian/escritorio como respaldo del navegador."""
    temp_png = get_temp_dir() / f"nexora_screen_{uuid.uuid4().hex}.png"
    try:
        captured = False
        if os.name != "nt":
            if shutil.which("grim") and os.environ.get("WAYLAND_DISPLAY"):
                proc = subprocess.run(["grim", str(temp_png)], capture_output=True, timeout=8)
                captured = proc.returncode == 0 and temp_png.is_file()
            if not captured and shutil.which("scrot"):
                proc = subprocess.run(["scrot", "-o", str(temp_png)], capture_output=True, timeout=8)
                captured = proc.returncode == 0 and temp_png.is_file()
            if not captured and shutil.which("gnome-screenshot"):
                proc = subprocess.run(["gnome-screenshot", "-f", str(temp_png)], capture_output=True, timeout=8)
                captured = proc.returncode == 0 and temp_png.is_file()
            if not captured and shutil.which("import"):
                proc = subprocess.run(["import", "-window", "root", str(temp_png)], capture_output=True, timeout=8)
                captured = proc.returncode == 0 and temp_png.is_file()

        if not captured:
            from PIL import ImageGrab

            img = ImageGrab.grab()
            img.save(str(temp_png), format="PNG")
            captured = temp_png.is_file()

        if not captured:
            raise RuntimeError(
                "No se pudo capturar el escritorio desde el sistema. Usa el botón 'Compartir pantalla' del navegador."
            )

        raw_bytes = temp_png.read_bytes()
        item = process_image_bytes("captura_pantalla.png", raw_bytes)
        item["summary"] = f"Captura de pantalla ({item['width']}×{item['height']}px)"
        return item
    finally:
        try:
            if temp_png.exists():
                temp_png.unlink()
        except OSError:
            pass
