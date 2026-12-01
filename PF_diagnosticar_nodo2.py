"""Compara conectividad TCP y respuesta HTTP del nodo2 sin modificar servicios."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import time
import urllib.request

DESTINO = "100.92.63.103"


def sondear(host, puerto, origen, ronda):
    registro = {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "origen": origen, "destino": host, "puerto": puerto, "ronda": ronda,
        "tcp_ok": False, "tcp_ms": None, "tcp_error": None,
        "http_ok": None, "http_ms": None, "http_error": None,
    }
    inicio = time.perf_counter()
    try:
        with socket.create_connection((host, puerto), timeout=2):
            registro["tcp_ok"] = True
    except OSError as error:
        registro["tcp_error"] = f"{type(error).__name__}: {error}"
    registro["tcp_ms"] = round((time.perf_counter() - inicio) * 1000, 3)
    if puerto == 5000 and registro["tcp_ok"]:
        inicio = time.perf_counter()
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://{host}:5000/estado", timeout=2) as respuesta:
                datos = json.load(respuesta)
            if datos.get("nodo") != 2:
                raise ValueError("La API no se identifica como nodo2")
            registro.update(http_ok=True, nodo=datos["nodo"], lider=datos.get("lider"), epoca=datos.get("epoca"))
        except (OSError, ValueError) as error:
            registro["http_ok"] = False
            registro["http_error"] = f"{type(error).__name__}: {error}"
        registro["http_ms"] = round((time.perf_counter() - inicio) * 1000, 3)
    return registro


def resumir(registros):
    acumulados = defaultdict(lambda: {"sondeos_tcp": 0, "fallos_tcp": 0, "consultas_http": 0, "fallos_http": 0})
    for registro in registros:
        fila = acumulados[f"{registro['destino']}:{registro['puerto']}"]
        fila["sondeos_tcp"] += 1
        fila["fallos_tcp"] += int(not registro["tcp_ok"])
        if registro["http_ok"] is not None:
            fila["consultas_http"] += 1
            fila["fallos_http"] += int(not registro["http_ok"])
    return dict(acumulados)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duracion", type=int, default=60)
    args = parser.parse_args()
    if not 10 <= args.duracion <= 180:
        parser.error("La duración debe estar entre 10 y 180 segundos")
    origen = socket.gethostname().split(".")[0]
    if origen not in {"nodo2", "nodo3"}:
        parser.error("Ejecuta desde el nodo2 o nodo3")
    configurado = None
    configuracion = Path("coordinador/nodos.json")
    if configuracion.is_file():
        peer = json.loads(configuracion.read_text(encoding="utf-8-sig"))["2"]
        configurado = {"host": peer.get("host"), "puerto": peer.get("puerto")}
        print("NODO2_EN_CONFIG:", json.dumps(configurado), flush=True)
        if configurado != {"host": DESTINO, "puerto": 5000}:
            parser.error("El destino configurado difiere del probado. Comparte esta salida antes de seguir.")
    hosts = ("127.0.0.1", DESTINO) if origen == "nodo2" else (DESTINO,)
    destinos = [(host, puerto) for host in hosts for puerto in (22, 5000, 6379)]
    carpeta = Path("evidencias/proyecto_final/diagnostico_nodo2")
    carpeta.mkdir(parents=True, exist_ok=True)
    marca = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    ruta = carpeta / f"monitor_{origen}_{marca}.jsonl"
    inicio = time.monotonic()
    registros = []
    ronda = 0
    print(f"MONITOR_INICIADO | origen={origen} | duracion_aprox={args.duracion}s | archivo={ruta}", flush=True)
    with ruta.open("x", encoding="utf-8") as archivo, ThreadPoolExecutor(max_workers=3) as pool:
        while time.monotonic() - inicio < args.duracion:
            ronda += 1
            comienzo_ronda = time.monotonic()
            futuros = [pool.submit(sondear, host, puerto, origen, ronda) for host, puerto in destinos]
            for futuro in futuros:
                registro = futuro.result()
                registros.append(registro)
                archivo.write(json.dumps(registro, ensure_ascii=False) + "\n")
                archivo.flush()
                if not registro["tcp_ok"] or registro["http_ok"] is False:
                    print("INCIDENCIA:", json.dumps(registro, ensure_ascii=False), flush=True)
            pendiente = min(2 - (time.monotonic() - comienzo_ronda), args.duracion - (time.monotonic() - inicio))
            if pendiente > 0:
                time.sleep(pendiente)
    resumen = {"origen": origen, "nodo2_en_config": configurado,
               "duracion_real_s": round(time.monotonic() - inicio, 2),
               "archivo_detalle": str(ruta), "resultados": resumir(registros)}
    ruta.with_suffix(".resumen.json").write_text(json.dumps(resumen, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(resumen, indent=2, ensure_ascii=False), flush=True)
    print("MONITOR_FINALIZADO | Un resultado sin fallos solo describe el intervalo observado.", flush=True)


if __name__ == "__main__":
    main()
