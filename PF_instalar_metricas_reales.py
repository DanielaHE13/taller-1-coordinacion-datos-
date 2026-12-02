"""Instala medición de CPU/memoria de la VM sin cambiar el contrato gRPC."""
import ast
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import tempfile


MARCADOR = "# PF_METRICAS_REALES_V1"
AYUDA = '''# PF_METRICAS_REALES_V1
def _leer_cpu_vm(ruta):
    with (ruta / "stat").open(encoding="ascii") as archivo:
        campos = archivo.readline().split()
    if not campos or campos[0] != "cpu" or len(campos) < 9:
        raise RuntimeError("Formato de CPU no reconocido en /proc/stat")
    # user, nice, system, idle, iowait, irq, softirq, steal.
    # guest y guest_nice ya están incluidos en user y nice.
    valores = [int(valor) for valor in campos[1:9]]
    return sum(valores), valores[3] + valores[4]


def _porcentaje_cpu_vm(antes, despues):
    total = despues[0] - antes[0]
    inactivo = despues[1] - antes[1]
    if total <= 0 or not 0 <= inactivo <= total:
        raise RuntimeError("No se pudo calcular un intervalo válido de CPU")
    return round(100.0 * (total - inactivo) / total, 2)


def _porcentaje_memoria_vm(texto):
    valores = {}
    for linea in texto.splitlines():
        clave, _, contenido = linea.partition(":")
        if clave in {"MemTotal", "MemAvailable"}:
            valores[clave] = int(contenido.split()[0])
    total = valores["MemTotal"]
    disponible = valores["MemAvailable"]
    if total <= 0 or not 0 <= disponible <= total:
        raise RuntimeError("Memoria total o disponible inválida")
    return round(100.0 * (total - disponible) / total, 2)


def leer_metricas_vm():
    import os
    from pathlib import Path
    ruta = Path(os.environ.get("METRICAS_PROC", "/proc"))
    antes = _leer_cpu_vm(ruta)
    time.sleep(0.5)
    despues = _leer_cpu_vm(ruta)
    memoria = _porcentaje_memoria_vm((ruta / "meminfo").read_text(encoding="ascii"))
    return {"cpu": _porcentaje_cpu_vm(antes, despues), "memoria": memoria, "origen": str(ruta)}


'''

COMPOSE = '''# PF_METRICAS_REALES_V1
services:
  agente:
    environment:
      METRICAS_PROC: /host/proc
    volumes:
      - /proc:/host/proc:ro
'''


def preparar(texto):
    ast.parse(texto)
    cambios = (
        ("def report_metrics_with_retry():", AYUDA + "def report_metrics_with_retry():\n"
         "    metricas = leer_metricas_vm()\n"
         "    print(f\"[METRICAS_REALES] nodo={NODE_ID} | CPU={metricas['cpu']}% | \"\n"
         "          f\"Memoria={metricas['memoria']}% | origen={metricas['origen']}\", flush=True)"),
        ("cpu_usage=45.5", 'cpu_usage=metricas["cpu"]'),
        ("memory_usage=60.2", 'memory_usage=metricas["memoria"]'),
    )
    for antes, despues in cambios:
        if texto.count(antes) != 1:
            raise ValueError(f"El archivo cambió: se esperaba una aparición de {antes!r}. No se modificó ningún archivo.")
        texto = texto.replace(antes, despues, 1)
    ast.parse(texto)
    return texto


def escribir_atomico(ruta, texto):
    temporal = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=ruta.parent, delete=False) as archivo:
            temporal = Path(archivo.name)
            archivo.write(texto)
        if ruta.exists():
            shutil.copymode(ruta, temporal)
        os.replace(temporal, ruta)
    finally:
        if temporal is not None and temporal.exists():
            temporal.unlink()


def main():
    if os.name != "posix":
        raise SystemExit("Ejecuta este instalador en la VM Linux, desde la raíz del repositorio.")
    raiz = Path.cwd()
    agente = raiz / "taller2/productor/agente.py"
    dockerfile = raiz / "taller2/Dockerfile.agente"
    compose = raiz / "taller2/compose.agente.yml"
    override = raiz / "taller2/compose.metricas-reales.yml"
    for ruta in (agente, dockerfile, compose):
        if not ruta.is_file():
            raise SystemExit(f"Falta {ruta}. Ejecuta desde el repositorio correcto.")
    original = agente.read_text(encoding="utf-8")
    if MARCADOR in original:
        if override.is_file() and override.read_text(encoding="utf-8") == COMPOSE:
            print("METRICAS_REALES_YA_INSTALADAS")
            return
        raise SystemExit("Se detectó una instalación parcial. Comparte esta salida antes de continuar.")
    if override.exists():
        raise SystemExit("Ya existe compose.metricas-reales.yml. No se reemplazó; comparte su contenido.")
    nuevo = preparar(original)
    respaldo = Path.home() / "respaldos_taller" / ("metricas_reales_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    respaldo.mkdir(parents=True, mode=0o700)
    shutil.copy2(agente, respaldo / "agente.py")
    escribir_atomico(override, COMPOSE)
    escribir_atomico(agente, nuevo)
    print(f"RESPALDO={respaldo}")
    print("METRICAS_REALES_INSTALADAS")
    print("Todavía debes reconstruir y recrear únicamente el servicio agente.")


if __name__ == "__main__":
    main()
