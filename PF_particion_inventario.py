"""Partición temporal del inventario del nodo3; ejecutar con sudo en esa VM."""
import argparse
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from uuid import uuid4

CADENA = "PF_INV_ISO_V1"
ETIQUETA = "pf-final-inventario-v1"
PARES = ("100.101.47.119", "100.92.63.103")
IP_LOCAL = "100.98.74.61"
ESTADO = Path("/run/pf-particion-inventario-v1.json")


def saltos():
    resultado = []
    for par in PARES:
        resultado.append(("INPUT", ("-i", "tailscale0", "-s", par + "/32", "-p", "tcp",
                                   "-m", "comment", "--comment", ETIQUETA, "-j", CADENA)))
        resultado.append(("OUTPUT", ("-o", "tailscale0", "-d", par + "/32", "-p", "tcp",
                                    "-m", "comment", "--comment", ETIQUETA, "-j", CADENA)))
    return resultado


def reglas_cadena():
    reglas = [ ("-p", "tcp", "--sport", "22", "-j", "RETURN"),
               ("-p", "tcp", "--dport", "22", "-j", "RETURN") ]
    for puerto in ("5000", "6379"):
        for lado in ("--sport", "--dport"):
            reglas.append(("-p", "tcp", lado, puerto, "-j", "DROP"))
    return reglas


def ejecutar(argumentos, comprobar=True):
    return subprocess.run(argumentos, check=comprobar, text=True, capture_output=True)


def buscar(nombre):
    encontrado = shutil.which(nombre)
    if encontrado:
        return encontrado
    for carpeta in ("/usr/sbin", "/sbin", "/usr/bin", "/bin"):
        ruta = Path(carpeta) / nombre
        if ruta.is_file() and os.access(ruta, os.X_OK):
            return str(ruta)
    raise RuntimeError(f"No se encuentra {nombre}")


def texto_reversion(iptables):
    # Copia congelada en /run, propiedad de root: el temporizador no depende del repositorio.
    return '''import subprocess
from datetime import datetime, timezone

IPTABLES = __IPTABLES__
CADENA = __CADENA__
SALTOS = __SALTOS__

def comando(*argumentos, comprobar=True):
    return subprocess.run([IPTABLES, "-w", "5", *argumentos],
                          check=comprobar, text=True, capture_output=True)

def restaurar():
    for cadena, regla in SALTOS:
        while comando("-C", cadena, *regla, comprobar=False).returncode == 0:
            comando("-D", cadena, *regla)
    if comando("-S", CADENA, comprobar=False).returncode == 0:
        comando("-F", CADENA)
        comando("-X", CADENA)
    print(datetime.now(timezone.utc).isoformat(), "| REGLAS_RETIRADAS |", CADENA, flush=True)

if __name__ == "__main__":
    restaurar()
'''.replace("__IPTABLES__", repr(iptables)).replace("__CADENA__", repr(CADENA)).replace("__SALTOS__", repr(saltos()))


def presente(iptables):
    return ejecutar([iptables, "-w", "5", "-S", CADENA], False).returncode == 0


def archivo_privado(ruta):
    datos = ruta.lstat()
    if not stat.S_ISREG(datos.st_mode) or datos.st_uid != 0 or stat.S_IMODE(datos.st_mode) & 0o022:
        raise RuntimeError(f"Archivo de control inseguro: {ruta}")


def leer_estado():
    archivo_privado(ESTADO)
    datos = json.loads(ESTADO.read_text(encoding="utf-8"))
    if not re.fullmatch(r"pf-particion-inventario-[0-9a-f]{12}", datos["unidad"]):
        raise RuntimeError("Nombre de temporizador inesperado")
    ruta = Path(datos["reversion"])
    if ruta.parent != Path("/run") or ruta.name != datos["unidad"] + ".py":
        raise RuntimeError("Ruta de reversión inesperada")
    archivo_privado(ruta)
    return datos


def aplicar(iptables, segundos):
    if presente(iptables):
        raise RuntimeError("Ya existe la cadena de esta prueba. Usa estado o retirar antes de repetir.")
    ip = buscar("ip")
    interfaces = json.loads(ejecutar([ip, "-4", "-j", "addr", "show", "dev", "tailscale0"]).stdout)
    direcciones = {d["local"] for i in interfaces for d in i.get("addr_info", [])}
    if IP_LOCAL not in direcciones:
        raise RuntimeError("La IP Tailscale no coincide con la del nodo3. No se aplicó el bloqueo.")
    systemd_run = buscar("systemd-run")
    systemctl = buscar("systemctl")
    unidad = "pf-particion-inventario-" + uuid4().hex[:12]
    reversion = Path("/run") / (unidad + ".py")
    texto = texto_reversion(iptables)
    compile(texto, str(reversion), "exec")
    fd = os.open(reversion, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(fd, "w", encoding="utf-8") as archivo:
        archivo.write(texto)
    datos = {"unidad": unidad, "reversion": str(reversion),
             "inicio_utc": datetime.now(timezone.utc).isoformat(), "segundos": segundos}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir="/run", delete=False) as archivo:
        json.dump(datos, archivo)
        temporal = archivo.name
    os.replace(temporal, ESTADO)

    # Programar y comprobar la reversión ANTES de modificar el cortafuegos.
    ejecutar([systemd_run, "--quiet", "--unit=" + unidad, f"--on-active={segundos}s",
              "--timer-property=AccuracySec=1s", "--property=Type=oneshot", "--",
              sys.executable, str(reversion)])
    ejecutar([systemctl, "is-active", unidad + ".timer"])
    try:
        ejecutar([iptables, "-w", "5", "-N", CADENA])
        for regla in reglas_cadena():
            ejecutar([iptables, "-w", "5", "-A", CADENA, *regla])
        for cadena, regla in saltos():
            ejecutar([iptables, "-w", "5", "-I", cadena, "1", *regla])
    except BaseException:
        ejecutar([sys.executable, str(reversion)], False)
        raise
    fin = datetime.now(timezone.utc) + timedelta(seconds=segundos)
    print("PARTICION_APLICADA | nodo3 <-> nodo1,nodo2 | TCP 5000,6379", flush=True)
    print("SSH_PUERTO_22_EXCLUIDO", flush=True)
    print("TEMPORIZADOR:", unidad + ".timer", flush=True)
    print("RETIRADA_AUTOMATICA_APROX_UTC:", fin.isoformat(), flush=True)
    print("Retirada anticipada: sudo python3 PF_particion_inventario.py retirar", flush=True)


def retirar(iptables):
    if not ESTADO.exists():
        if presente(iptables):
            raise RuntimeError("Existe una cadena sin archivo de control; comparte la salida antes de modificarla.")
        print("SIN_PARTICION_ACTIVA")
        return
    datos = leer_estado()
    ejecutar([sys.executable, datos["reversion"]])
    if presente(iptables):
        raise RuntimeError("La cadena sigue presente; revisa el temporizador y no repitas la prueba.")
    ejecutar([buscar("systemctl"), "stop", datos["unidad"] + ".timer"], False)
    print("PARTICION_RETIRADA")


def estado(iptables):
    activa = presente(iptables)
    print("PARTICION_ACTIVA:", activa)
    if activa:
        print(ejecutar([iptables, "-w", "5", "-S", CADENA]).stdout)
    if ESTADO.exists():
        datos = leer_estado()
        print("TEMPORIZADOR:", datos["unidad"] + ".timer")
        print("LOG_REVERSION: sudo journalctl -u", datos["unidad"] + ".service", "--no-pager")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("accion", choices=("aplicar", "retirar", "estado"))
    parser.add_argument("--segundos", type=int, default=180)
    opciones = parser.parse_args()
    if os.name != "posix" or os.geteuid() != 0:
        parser.error("Ejecuta con sudo dentro del nodo3 Linux")
    if socket.gethostname().split(".")[0] != "nodo3":
        parser.error("Este script está preparado exclusivamente para nodo3")
    if not 60 <= opciones.segundos <= 300:
        parser.error("La duración debe estar entre 60 y 300 segundos")
    for par in (*PARES, IP_LOCAL):
        ipaddress.IPv4Address(par)
    iptables = buscar("iptables")
    if opciones.accion == "aplicar":
        aplicar(iptables, opciones.segundos)
    elif opciones.accion == "retirar":
        retirar(iptables)
    else:
        estado(iptables)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print("ERROR:", str(error), file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError):
            print(error.stderr or "", file=sys.stderr)
        raise SystemExit(1)
