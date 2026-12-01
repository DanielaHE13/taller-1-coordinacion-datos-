import json
from time import monotonic, sleep
from urllib.request import Request, urlopen


def consultar_api(base_url, ruta, token, datos=None):
    solicitud = Request(
        base_url.rstrip("/") + ruta,
        data=None if datos is None else json.dumps(datos).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    with urlopen(solicitud, timeout=3) as respuesta:
        return json.load(respuesta)


def replicar_cpu(saga_id, *, lider_url, replica_url, token, recurso, cantidad):
    lider_url, replica_url = descubrir_inventario(token)
    resultado = consultar_api(lider_url, "/asignar", token, {
        "request_id": saga_id,
        "request": {
            "resource": recurso,
            "amounts": {
                "cpu": cantidad,
                "memory_mb": 0,
                "bandwidth_mbps": 0,
            },
        },
    })

    if not resultado.get("accepted") or resultado["operation"]["id"] != saga_id:
        raise RuntimeError("El maestro no confirmó la operación esperada.")

    limite = monotonic() + 10
    while monotonic() < limite:
        copia = consultar_api(replica_url, "/inventario", token)
        recurso_replicado = copia["inventory"].get(recurso, {})
        if recurso_replicado.get("winner_operation") == saga_id:
            return recurso_replicado
        sleep(0.5)

    raise TimeoutError(f"La réplica todavía no confirma la Saga {saga_id}.")

# PF_DESCUBRIMIENTO_V1
import os

def descubrir_inventario(token):
    """Selecciona el líder de la mayor época observada y una réplica conectada.

    Consulta miembros conocidos y confiables; no implementa consenso ni autentica
    comprobantes de elección. Ante estados ambiguos no permite una asignación.
    """
    urls = list(dict.fromkeys(
        u.strip().rstrip("/") for u in os.environ.get("SAGA_NODOS_URLS", "").split(",")
        if u.strip()
    ))
    if len(urls) < 3:
        raise RuntimeError("Configurar al menos tres URLs en SAGA_NODOS_URLS.")
    estados = []
    for url in urls:
        try:
            estado = consultar_api(url, "/estado", token)
            if (not isinstance(estado, dict)
                    or type(estado.get("nodo")) is not int
                    or type(estado.get("epoca")) is not int
                    or type(estado.get("lider")) is not int):
                continue
            estados.append((url, estado))
        except (OSError, ValueError, KeyError):
            continue
    if not estados:
        raise RuntimeError("Ningún nodo ofrece un estado de elección válido.")
    if len({e["nodo"] for _, e in estados}) != len(estados):
        raise RuntimeError("Dos URLs responden con el mismo ID de nodo; revisar configuración.")
    epoca = max(e["epoca"] for _, e in estados)
    actuales = [(u, e) for u, e in estados if e["epoca"] == epoca]
    lideres = {e["lider"] for _, e in actuales}
    if len(lideres) != 1:
        raise RuntimeError("Hay líderes distintos en la misma época; esperar convergencia.")
    lider_id = lideres.pop()
    candidatos = [(u, e) for u, e in actuales
                  if e["nodo"] == lider_id and e["rol"] in {"líder", "leader"}]
    if len(candidatos) != 1:
        raise RuntimeError("El líder de la mayor época observada no está accesible o confirmado.")
    lider_url = candidatos[0][0]
    inventario = consultar_api(lider_url, "/inventario", token)
    if (inventario.get("source") != "local_redis"
            or inventario.get("backend", {}).get("role") != "master"):
        raise RuntimeError("El líder elegido todavía no tiene Redis maestro operativo.")
    replid = inventario["backend"].get("master_replid")
    if not replid:
        raise RuntimeError("El maestro no informa su identificador de replicación.")
    seguidores = sorted(
        ((u, e) for u, e in actuales if e["nodo"] != lider_id
         and e["rol"] in {"seguidor", "follower"}), key=lambda par: par[1]["nodo"]
    )
    for url, _ in seguidores:
        try:
            copia = consultar_api(url, "/inventario", token)
            backend = copia.get("backend", {})
            if (copia.get("source") == "local_redis"
                    and backend.get("role") in {"slave", "replica"}
                    and backend.get("master_link_status") == "up"
                    and backend.get("master_replid") == replid):
                return lider_url, url
        except (OSError, ValueError, KeyError):
            continue
    raise RuntimeError("No hay una réplica accesible y conectada en la época vigente.")
