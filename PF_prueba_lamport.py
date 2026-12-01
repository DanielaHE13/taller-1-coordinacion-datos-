"""Experimento finito de Lamport. No modifica inventarios ni asignaciones."""
import argparse
from datetime import datetime, timezone
from getpass import getpass
import json
import os
from pathlib import Path
import sqlite3
import time
from uuid import UUID, uuid4


def log(texto):
    print(f"{datetime.now(timezone.utc).isoformat()} | {texto}", flush=True)


def validar(evento, cola):
    UUID(evento["message_id"])
    if evento["node_id"] not in {"nodo2", "nodo5"}:
        raise ValueError("Origen inesperado")
    if type(evento["lamport_time"]) is not int or not 1 <= evento["lamport_time"] <= 3:
        raise ValueError("Reloj inesperado")
    if evento["data"]["experimento"] != cola:
        raise ValueError("Evento de otro experimento")
    return evento["lamport_time"], evento["node_id"]


def conectar():
    import pika
    ruta = Path("/run/secrets/rabbitmq_password")
    clave = os.environ.get("RABBITMQ_PASSWORD")
    if not clave:
        clave = ruta.read_text(encoding="utf-8") if ruta.exists() else getpass("Contraseña de RabbitMQ del usuario taller: ")
    return pika.BlockingConnection(pika.ConnectionParameters(
        host=os.environ.get("RABBITMQ_HOST", "100.125.242.122"),
        credentials=pika.PlainCredentials("taller", clave),
        socket_timeout=5, stack_timeout=10, heartbeat=60,
        blocked_connection_timeout=10,
    ))


def publicar(canal, opciones):
    import pika
    log(f"PRODUCTOR_LISTO | nodo={opciones.nodo} | cola={opciones.cola}")
    input("Con ambos productores listos, presionen Enter en ambas terminales: ")
    canal.confirm_delivery()
    reloj = 0
    for _ in range(3):
        reloj += 1
        evento = {
            "message_id": str(uuid4()), "node_id": opciones.nodo,
            "lamport_time": reloj,
            "data": {"experimento": opciones.cola},
        }
        canal.basic_publish(
            exchange="", routing_key=opciones.cola,
            body=json.dumps(evento).encode("utf-8"), mandatory=True,
            properties=pika.BasicProperties(
                message_id=evento["message_id"], delivery_mode=2,
                content_type="application/json",
            ),
        )
        log(f"PUBLICACION_CONFIRMADA | nodo={opciones.nodo} | lamport={reloj} | id={evento['message_id']}")
        time.sleep(0.7)


def consumir(canal, opciones):
    lote = []
    limite = time.monotonic() + 20
    while len(lote) < 6 and time.monotonic() < limite:
        entrega, propiedades, cuerpo = canal.basic_get(opciones.cola, auto_ack=False)
        if entrega is None:
            time.sleep(0.2)
            continue
        evento = json.loads(cuerpo)
        clave = validar(evento, opciones.cola)
        if propiedades.message_id != evento["message_id"]:
            raise ValueError("El identificador AMQP no coincide con el cuerpo")
        log(f"LLEGADA={len(lote) + 1} | par={clave} | id={evento['message_id']}")
        lote.append((entrega.delivery_tag, evento))

    if len(lote) != 6:
        raise RuntimeError(f"Se esperaban 6 eventos y llegaron {len(lote)}. No se envió ningún ACK; cierre de conexión los devuelve a la cola.")
    claves = [validar(evento, opciones.cola) for _, evento in lote]
    esperadas = [(reloj, nodo) for reloj in (1, 2, 3) for nodo in ("nodo2", "nodo5")]
    if sorted(claves) != esperadas or len({e["message_id"] for _, e in lote}) != 6:
        raise ValueError("El lote no contiene exactamente los seis eventos esperados; no se envió ningún ACK")

    ruta = Path(opciones.base)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(ruta)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS eventos (message_id TEXT PRIMARY KEY, experimento TEXT NOT NULL, posicion INTEGER NOT NULL, cuerpo TEXT NOT NULL, reloj_receptor INTEGER NOT NULL)")
        db.commit()
        reloj_receptor = 0
        for posicion, (tag, evento) in enumerate(sorted(lote, key=lambda item: validar(item[1], opciones.cola)), 1):
            reloj_receptor = max(reloj_receptor, evento["lamport_time"]) + 1
            cuerpo = json.dumps(evento, sort_keys=True)
            with db:
                anterior = db.execute("SELECT cuerpo, posicion FROM eventos WHERE message_id = ?", (evento["message_id"],)).fetchone()
                if anterior is not None and anterior != (cuerpo, posicion):
                    raise ValueError("UUID repetido con otro cuerpo o posición")
                db.execute("INSERT OR IGNORE INTO eventos VALUES (?, ?, ?, ?, ?)", (evento["message_id"], opciones.cola, posicion, cuerpo, reloj_receptor))
            canal.basic_ack(delivery_tag=tag)
            log(f"PROCESADO={posicion} | par={validar(evento, opciones.cola)} | reloj_receptor={reloj_receptor} | {'NUEVO' if anterior is None else 'DUPLICADO_OMITIDO'} | ACK_ENVIADO")
        total = db.execute("SELECT COUNT(*) FROM eventos WHERE experimento = ?", (opciones.cola,)).fetchone()[0]
        if total != 6:
            raise ValueError(f"Número de registros persistidos inesperado: {total}")
        log("ORDEN_LAMPORT_VERIFICADO | lote_cerrado=6 | registros_persistidos=6")
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("modo", choices=("publicar", "consumir"))
    parser.add_argument("--cola", required=True)
    parser.add_argument("--nodo", choices=("nodo2", "nodo5"))
    parser.add_argument("--base", default="/app/datos/pf_lamport.sqlite3")
    opciones = parser.parse_args()
    if not opciones.cola.startswith("pf.lamport."):
        parser.error("Usa una cola exclusiva con prefijo pf.lamport.")
    if opciones.modo == "publicar" and not opciones.nodo:
        parser.error("publicar requiere --nodo")
    with conectar() as conexion:
        canal = conexion.channel()
        canal.queue_declare(queue=opciones.cola, durable=True)
        (publicar if opciones.modo == "publicar" else consumir)(canal, opciones)


if __name__ == "__main__":
    main()
