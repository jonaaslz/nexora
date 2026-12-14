# Guía Rápida ASIR — Debian GNU/Linux y Redes Cisco IOS

Documento de referencia inicial para probar el motor RAG local de **Nexora**.

## 1. Administración esencial en Debian

### Red e interfaces (`iproute2` y `ss`)
- Ver direcciones IP por interfaz de forma compacta: `ip -br addr`
- Ver tabla de enrutamiento: `ip route show`
- Ver puertos TCP/UDP en escucha y procesos asociados: `ss -tulnp`
- Comprobar resolución DNS: `dig +short debian.org` o `resolvectl status`
- Archivo clásico de red en Debian: `/etc/network/interfaces`
  ```text
  auto enp3s0
  iface enp3s0 inet static
      address 192.168.10.10/24
      gateway 192.168.10.1
      dns-nameservers 1.1.1.1 8.8.8.8
  ```

### Servicios y registros (`systemd` y `journalctl`)
- Listar servicios fallidos: `systemctl --failed`
- Estado detallado de un servicio: `systemctl status ssh`
- Reiniciar servicio tras editar configuración: `sudo systemctl restart networking`
- Últimos errores del sistema: `journalctl -p err -n 40 --no-pager`
- Logs en vivo de un servicio concreto: `journalctl -u nginx -f`

### Almacenamiento y paquetes
- Uso de disco legible (sin sistemas virtuales): `df -hT --exclude-type=tmpfs --exclude-type=devtmpfs`
- Tamaño de un directorio concreto: `du -sh /var/log/*`
- Actualizar índices y paquetes en Debian: `sudo apt update && sudo apt upgrade`

---

## 2. Redes y Cisco IOS (Chuleta ASIR)

### Tabla rápida de prefijos IPv4 frecuentes
| Prefijo | Máscara | Wildcard | Hosts útiles |
| :--- | :--- | :--- | :--- |
| `/24` | `255.255.255.0` | `0.0.0.255` | 254 |
| `/25` | `255.255.255.128` | `0.0.0.127` | 126 |
| `/26` | `255.255.255.192` | `0.0.0.63` | 62 |
| `/27` | `255.255.255.224` | `0.0.0.31` | 30 |
| `/28` | `255.255.255.240` | `0.0.0.15` | 14 |
| `/29` | `255.255.255.248` | `0.0.0.7` | 6 |
| `/30` | `255.255.255.252` | `0.0.0.3` | 2 |

### VLANs y Trunk 802.1Q en Switch Cisco IOS
```cisco
vlan 10
 name ALUMNOS
vlan 20
 name PROFESORES

interface GigabitEthernet0/1
 switchport mode trunk
 switchport trunk native vlan 99
 switchport trunk allowed vlan 10,20,99
```

### Router-on-a-Stick (Subinterfaces 802.1Q)
```cisco
interface GigabitEthernet0/0
 no shutdown

interface GigabitEthernet0/0.10
 encapsulation dot1Q 10
 ip address 192.168.10.1 255.255.255.0

interface GigabitEthernet0/0.20
 encapsulation dot1Q 20
 ip address 192.168.20.1 255.255.255.0
```

### NAT / PAT (Overload) básico en Cisco IOS
```cisco
access-list 10 permit 192.168.10.0 0.0.0.255
ip nat inside source list 10 interface GigabitEthernet0/1 overload

interface GigabitEthernet0/0
 ip nat inside
interface GigabitEthernet0/1
 ip nat outside
```

### OSPF área única (Área 0)
```cisco
router ospf 1
 router-id 1.1.1.1
 network 192.168.10.0 0.0.0.255 area 0
 passive-interface GigabitEthernet0/0
```
