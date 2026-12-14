"""Módulo determinista de redes IPv4 y subredes para ASIR / Cisco IOS.

Realiza todos los cálculos con la biblioteca estándar `ipaddress` de Python
para evitar errores o alucinaciones aritméticas al planificar subredes.
"""

from __future__ import annotations

import ipaddress
import math
from typing import Any


def _to_binary_dotted(ipv4: ipaddress.IPv4Address) -> str:
    bits = f"{int(ipv4):032b}"
    return ".".join(bits[i : i + 8] for i in range(0, 32, 8))


def _historical_class(ipv4: ipaddress.IPv4Address) -> str:
    first_octet = int(ipv4) >> 24
    if first_octet < 128:
        return "A (0–127)"
    if first_octet < 192:
        return "B (128–191)"
    if first_octet < 224:
        return "C (192–223)"
    if first_octet < 240:
        return "D - Multicast (224–239)"
    return "E - Experimental (240–255)"


def _parse_interface_and_network(
    cidr: str, netmask: str | None = None
) -> tuple[ipaddress.IPv4Interface, ipaddress.IPv4Network]:
    raw = (cidr or "").strip()
    if not raw:
        raise ValueError("Debes indicar una dirección IP o red CIDR (ej. 192.168.10.0/24).")

    if "/" in raw:
        iface = ipaddress.IPv4Interface(raw)
        return iface, iface.network

    if netmask and netmask.strip():
        mask_str = netmask.strip().lstrip("/")
        iface = ipaddress.IPv4Interface(f"{raw}/{mask_str}")
        return iface, iface.network

    iface = ipaddress.IPv4Interface(f"{raw}/24")
    return iface, iface.network


def _summarize_network(net: ipaddress.IPv4Network) -> dict[str, Any]:
    total = net.num_addresses
    prefix = net.prefixlen
    if prefix == 32:
        first_host = str(net.network_address)
        last_host = str(net.network_address)
        usable = 1
    elif prefix == 31:
        first_host = str(net.network_address)
        last_host = str(net.broadcast_address)
        usable = 2
    else:
        first_host = str(ipaddress.IPv4Address(int(net.network_address) + 1))
        last_host = str(ipaddress.IPv4Address(int(net.broadcast_address) - 1))
        usable = max(0, total - 2)

    return {
        "cidr": str(net),
        "network_address": str(net.network_address),
        "broadcast_address": str(net.broadcast_address),
        "netmask": str(net.netmask),
        "wildcard_mask": str(net.hostmask),
        "prefix_length": prefix,
        "first_host": first_host,
        "last_host": last_host,
        "total_addresses": total,
        "usable_hosts": usable,
    }


def calculate_ipv4(
    cidr: str,
    netmask: str | None = None,
    split_prefix: int | None = None,
    num_subnets: int | None = None,
) -> dict[str, Any]:
    """Calcula propiedades exactas de una red IPv4 y divisiones en subredes."""
    iface, net = _parse_interface_and_network(cidr, netmask)
    summary = _summarize_network(net)

    ip_obj = iface.ip
    example_gateway = summary["first_host"]
    result: dict[str, Any] = {
        "input": cidr.strip(),
        "ip_address": str(ip_obj),
        "network_cidr": summary["cidr"],
        "network_address": summary["network_address"],
        "broadcast_address": summary["broadcast_address"],
        "netmask": summary["netmask"],
        "wildcard_mask": summary["wildcard_mask"],
        "prefix_length": summary["prefix_length"],
        "first_host": summary["first_host"],
        "last_host": summary["last_host"],
        "total_addresses": summary["total_addresses"],
        "usable_hosts": summary["usable_hosts"],
        "ip_class": _historical_class(ip_obj),
        "is_private": ip_obj.is_private,
        "is_global": ip_obj.is_global,
        "is_loopback": ip_obj.is_loopback,
        "is_multicast": ip_obj.is_multicast,
        "binary_ip": _to_binary_dotted(ip_obj),
        "binary_netmask": _to_binary_dotted(net.netmask),
        "cisco_interface_cmd": f"ip address {example_gateway} {summary['netmask']}",
        "cisco_wildcard_acl": f"{summary['network_address']} {summary['wildcard_mask']}",
        "cisco_ospf_cmd": f"network {summary['network_address']} {summary['wildcard_mask']} area 0",
        "debian_netplan_cidr": f"{example_gateway}/{summary['prefix_length']}",
        "subnets": [],
        "subnets_note": "",
    }

    target_prefix: int | None = None
    if split_prefix is not None and split_prefix > net.prefixlen:
        if split_prefix > 32:
            raise ValueError("El prefijo de división no puede ser mayor que /32.")
        target_prefix = split_prefix
    elif num_subnets is not None and num_subnets > 1:
        extra_bits = math.ceil(math.log2(num_subnets))
        candidate = net.prefixlen + extra_bits
        if candidate > 32:
            raise ValueError(
                f"No es posible dividir /{net.prefixlen} en {num_subnets} subredes IPv4."
            )
        target_prefix = candidate

    if target_prefix is not None:
        max_preview = 64
        all_subs = list(net.subnets(new_prefix=target_prefix))
        preview = [_summarize_network(s) for s in all_subs[:max_preview]]
        result["subnets"] = preview
        if len(all_subs) > max_preview:
            result["subnets_note"] = (
                f"Mostrando las primeras {max_preview} subredes de {len(all_subs)} totales (/{target_prefix})."
            )
        else:
            result["subnets_note"] = f"Total: {len(all_subs)} subredes con prefijo /{target_prefix}."

    return result
