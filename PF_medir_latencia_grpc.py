"""Mide ReportMetrics con canal establecido; ejecutar dentro del contenedor agente."""
from datetime import datetime, timezone
import json
import math
import os
import statistics
import sys
import time


def resumir(filas):
    correctas = [f["latencia_ms"] for f in filas if f["ack"]]
    ordenadas = sorted(correctas)
    return {
        "solicitudes": len(filas),
        "correctas": len(correctas),
        "fallidas": len(filas) - len(correctas),
        "exito_pct": round(100 * len(correctas) / len(filas), 2) if filas else None,
        "min_ms": min(correctas) if correctas else None,
        "media_ms": round(statistics.mean(correctas), 3) if correctas else None,
        "p50_ms": round(statistics.median(correctas), 3) if correctas else None,
        "p95_ms": ordenadas[math.ceil(0.95 * len(ordenadas)) - 1] if correctas else None,
        "max_ms": max(correctas) if correctas else None,
    }


def medir():
    import grpc
    import telematica_pb2
    import telematica_pb2_grpc
    from productor.agente import leer_metricas_vm

    destino = os.environ["COORDINADOR_HOST"] + ":50051"
    nodo = os.environ["NODE_ID"]
    inicio = datetime.now(timezone.utc).isoformat()
    filas = []
    error_preparacion = None
    preparacion_ms = None
    with grpc.insecure_channel(destino) as canal:
        t0 = time.perf_counter_ns()
        try:
            grpc.channel_ready_future(canal).result(timeout=8)
            preparacion_ms = round((time.perf_counter_ns() - t0) / 1_000_000, 3)
        except grpc.FutureTimeoutError:
            error_preparacion = "El canal no estuvo listo dentro de 8 segundos"

        if error_preparacion is None:
            cliente = telematica_pb2_grpc.CoordinatorServiceStub(canal)
            for numero in range(1, 31):
                metricas = leer_metricas_vm()
                peticion = telematica_pb2.MetricsReportRequest(
                    node_id=nodo, timestamp=int(time.time()),
                    cpu_usage=metricas["cpu"], memory_usage=metricas["memoria"], status="OK",
                )
                fecha = datetime.now(timezone.utc).isoformat()
                ack = False
                error = None
                t0 = time.perf_counter_ns()
                try:
                    respuesta = cliente.ReportMetrics(peticion, timeout=3)
                    ack = bool(respuesta.acknowledged)
                    if not ack:
                        error = "ACK_FALSE"
                except grpc.RpcError as fallo:
                    error = fallo.code().name
                milisegundos = round((time.perf_counter_ns() - t0) / 1_000_000, 3)
                filas.append({
                    "numero": numero, "fecha_utc": fecha,
                    "latencia_ms": milisegundos, "ack": ack, "error": error,
                    "cpu_pct": metricas["cpu"], "memoria_pct": metricas["memoria"],
                })
                if numero < 30:
                    time.sleep(0.2)

    resultado = {
        "prueba": "latencia_ReportMetrics",
        "nodo": nodo, "destino": destino,
        "inicio_utc": inicio, "fin_utc": datetime.now(timezone.utc).isoformat(),
        "metodologia": {
            "muestras_previstas": 30,
            "timeout_rpc_s": 3,
            "intervalo_tras_respuesta_s": 0.2,
            "canal_reutilizado": True,
            "muestreo_cpu_y_memoria_fuera_del_cronometro": True,
            "preparacion_canal_ms": preparacion_ms,
            "percentiles": "Sobre solicitudes con ACK; p50 mediana, p95 rango más próximo",
            "alcance": "RPC ReportMetrics; excluye el recorrido por RabbitMQ y la Saga",
        },
        "error_preparacion": error_preparacion,
        "resumen": resumir(filas), "muestras": filas,
    }
    print(json.dumps(resultado, indent=2, ensure_ascii=False, allow_nan=False), flush=True)
    return 0 if len(filas) == 30 and all(f["ack"] for f in filas) else 1


if __name__ == "__main__":
    sys.exit(medir())
