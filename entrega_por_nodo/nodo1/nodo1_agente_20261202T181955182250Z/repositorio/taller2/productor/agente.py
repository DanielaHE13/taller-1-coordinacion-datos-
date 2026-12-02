# PF_METRICAS_BROKER_V1
import time
import grpc
import telematica_pb2
import telematica_pb2_grpc

COORDINATOR_IP = "100.74.54.112"
NODE_ID = "Agente-Node-02"
lamport_clock = 0

def tick_lamport():
    global lamport_clock
    lamport_clock += 1
    return lamport_clock

# PF_METRICAS_REALES_V1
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


def report_metrics_with_retry():
    from .broker_metricas import encolar_metricas
    metricas = leer_metricas_vm()
    timestamp_muestra = int(time.time())
    encolar_metricas(metricas, NODE_ID, timestamp_muestra)
    print(f"[METRICAS_REALES] nodo={NODE_ID} | CPU={metricas['cpu']}% | "
          f"Memoria={metricas['memoria']}% | origen={metricas['origen']}", flush=True)
    target = f"{COORDINATOR_IP}:50051"
    for attempt in range(1, 6):
        try:
            with grpc.insecure_channel(target) as channel:
                stub = telematica_pb2_grpc.CoordinatorServiceStub(channel)
                req = telematica_pb2.MetricsReportRequest(
                    node_id=NODE_ID,
                    timestamp=timestamp_muestra,
                    cpu_usage=metricas["cpu"],
                    memory_usage=metricas["memoria"],
                    status="OK"
                )
                resp = stub.ReportMetrics(req, timeout=3)
                print(f"[MÉTRICAS] ack={resp.acknowledged} | msg={resp.message}")
                return resp
        except grpc.RpcError as e:
            wait = 2 ** attempt
            print(f"[REINTENTO {attempt}] Fallo gRPC ({e.code()}). Esperando {wait}s...")
            time.sleep(wait)

def request_resource(resource_type="CPU", amount=2):
    target = f"{COORDINATOR_IP}:50051"
    lc = tick_lamport()
    with grpc.insecure_channel(target) as channel:
        stub = telematica_pb2_grpc.CoordinatorServiceStub(channel)
        req = telematica_pb2.AllocationRequest(
            node_id=NODE_ID,
            resource_type=resource_type,
            requested_amount=amount,
            lamport_timestamp=lc
        )
        print(f"[ASIGNACIÓN] Solicitando {amount} {resource_type} | Lamport={lc}...")
        resp = stub.RequestAllocation(req, timeout=3)
        print(f"[RESPUESTA ASIGNACIÓN] success={resp.success} | id={resp.allocation_id} | nodo={resp.assigned_node} | motivo={resp.reason}")
        return resp

if __name__ == '__main__':
    report_metrics_with_retry()
    request_resource("CPU", 2)
    request_resource("CPU", 4)
