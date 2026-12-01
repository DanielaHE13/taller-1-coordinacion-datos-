"""Consumidor permanente de métricas; ordena ventanas locales, no un flujo global."""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import signal
import sqlite3
import time
from uuid import UUID, uuid4

COLA = "metrics"
COLA_INVALIDOS = "metrics.invalid"
ACTIVO = True


class EventoInvalido(ValueError):
    pass


def registrar(texto):
    print(f"{datetime.now(timezone.utc).isoformat()} | {texto}", flush=True)


def validar(cuerpo, message_id):
    try:
        if len(cuerpo) > 65536:
            raise ValueError()
        evento = json.loads(cuerpo)
        if not isinstance(evento, dict):
            raise ValueError()
        identificador = str(UUID(evento["message_id"]))
        if message_id != evento["message_id"] or identificador != evento["message_id"]:
            raise ValueError()
        nodo = evento["node_id"]
        reloj = evento["lamport_time"]
        datos = evento["data"]
        if not isinstance(nodo, str) or not 1 <= len(nodo) <= 128:
            raise ValueError()
        if type(reloj) is not int or not 1 <= reloj < 2**63 - 1:
            raise ValueError()
        if not isinstance(datos, dict):
            raise ValueError()
        for campo in ("cpu_usage", "memory_usage"):
            valor = datos[campo]
            if type(valor) not in (int, float) or not math.isfinite(valor) or not 0 <= valor <= 100:
                raise ValueError()
        if type(datos["timestamp"]) is not int or datos["timestamp"] < 0:
            raise ValueError()
        json.dumps(evento, allow_nan=False)
        return evento
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        raise EventoInvalido("Contrato de métrica inválido o message_id AMQP distinto") from error


def abrir_base(ruta):
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(ruta, timeout=10)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS eventos_procesados (
            message_id TEXT PRIMARY KEY,
            cuerpo TEXT NOT NULL,
            nodo TEXT NOT NULL,
            lamport INTEGER NOT NULL,
            reloj_receptor INTEGER NOT NULL,
            lote TEXT NOT NULL,
            posicion INTEGER NOT NULL,
            procesado_utc TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS metricas_actuales (
            nodo TEXT PRIMARY KEY,
            lamport INTEGER NOT NULL,
            message_id TEXT NOT NULL,
            cpu REAL NOT NULL,
            memoria REAL NOT NULL,
            timestamp INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS reloj (
            id INTEGER PRIMARY KEY CHECK (id=1), valor INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO reloj VALUES (1, 0);
    """)
    db.commit()
    return db


def guardar(db, evento, lote, posicion):
    cuerpo = json.dumps(evento, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with db:
        db.execute("BEGIN IMMEDIATE")
        anterior = db.execute(
            "SELECT cuerpo, reloj_receptor FROM eventos_procesados WHERE message_id=?",
            (evento["message_id"],),
        ).fetchone()
        if anterior:
            if anterior[0] != cuerpo:
                raise EventoInvalido("UUID reutilizado con otro contenido")
            return False, anterior[1]
        reloj = max(db.execute("SELECT valor FROM reloj WHERE id=1").fetchone()[0], evento["lamport_time"]) + 1
        db.execute("UPDATE reloj SET valor=? WHERE id=1", (reloj,))
        db.execute("INSERT INTO eventos_procesados VALUES (?,?,?,?,?,?,?,?)", (
            evento["message_id"], cuerpo, evento["node_id"], evento["lamport_time"],
            reloj, lote, posicion, datetime.now(timezone.utc).isoformat(),
        ))
        datos = evento["data"]
        db.execute("""
            INSERT INTO metricas_actuales VALUES (?,?,?,?,?,?)
            ON CONFLICT(nodo) DO UPDATE SET
                lamport=excluded.lamport, message_id=excluded.message_id,
                cpu=excluded.cpu, memoria=excluded.memoria, timestamp=excluded.timestamp
            WHERE excluded.lamport > metricas_actuales.lamport
        """, (evento["node_id"], evento["lamport_time"], evento["message_id"],
              datos["cpu_usage"], datos["memory_usage"], datos["timestamp"]))
    return True, reloj


def procesar_lote(db, canal, lote):
    identificador = str(uuid4())
    for posicion, (tag, evento) in enumerate(sorted(lote, key=lambda item: (
        item[1]["lamport_time"], item[1]["node_id"], item[1]["message_id"]
    )), 1):
        try:
            nuevo, reloj = guardar(db, evento, identificador, posicion)
        except EventoInvalido as error:
            yield tag, json.dumps(evento).encode(), evento["message_id"], str(error)
            continue
        # guardar() sale del contexto transaccional antes de enviar el ACK.
        canal.basic_ack(delivery_tag=tag)
        datos = evento["data"]
        registrar(f"{'METRICA_PROCESADA' if nuevo else 'DUPLICADO_OMITIDO'} | nodo={evento['node_id']} "
                  f"| id={evento['message_id']} | lamport={evento['lamport_time']} "
                  f"| reloj_receptor={reloj} | cpu={datos['cpu_usage']} "
                  f"| memoria={datos['memory_usage']} | lote={identificador} "
                  f"| posicion={posicion} | ACK_ENVIADO")


def detener(*_):
    global ACTIVO
    ACTIVO = False


def ejecutar():
    import pika
    signal.signal(signal.SIGTERM, detener)
    signal.signal(signal.SIGINT, detener)
    clave = Path("/run/secrets/rabbitmq_password").read_text(encoding="utf-8")
    if not clave:
        raise RuntimeError("Contraseña RabbitMQ vacía")
    db = abrir_base(os.environ.get("EVENTOS_DB", "/app/datos/metricas.sqlite3"))
    espera = 2
    try:
        while ACTIVO:
            try:
                parametros = pika.ConnectionParameters(
                    host=os.environ.get("RABBITMQ_HOST", "100.125.242.122"),
                    credentials=pika.PlainCredentials("taller", clave),
                    heartbeat=30, socket_timeout=5, stack_timeout=10,
                    blocked_connection_timeout=10,
                )
                with pika.BlockingConnection(parametros) as conexion:
                    canal = conexion.channel()
                    cuarentena = conexion.channel()
                    canal.queue_declare(queue=COLA, durable=True)
                    cuarentena.queue_declare(queue=COLA_INVALIDOS, durable=True)
                    cuarentena.confirm_delivery()
                    canal.basic_qos(prefetch_count=100)
                    pendientes = []

                    def aislar(tag, cuerpo, identificador, motivo):
                        cuarentena.basic_publish(
                            exchange="", routing_key=COLA_INVALIDOS, body=cuerpo,
                            properties=pika.BasicProperties(
                                delivery_mode=2, message_id=identificador or str(uuid4()),
                                headers={"motivo": motivo},
                            ), mandatory=True,
                        )
                        canal.basic_ack(delivery_tag=tag)
                        registrar(f"EVENTO_EN_CUARENTENA | id={identificador} | {motivo}")

                    def recibir(ch, entrega, propiedades, cuerpo):
                        try:
                            evento = validar(cuerpo, propiedades.message_id)
                        except EventoInvalido as error:
                            pendientes.append((entrega.delivery_tag, None, cuerpo, propiedades.message_id, str(error)))
                        else:
                            pendientes.append((entrega.delivery_tag, evento, cuerpo, propiedades.message_id, None))

                    canal.basic_consume(queue=COLA, on_message_callback=recibir, auto_ack=False)
                    registrar("CONSUMIDOR_ACTIVO | cola=metrics | orden=por_ventana_de_1s | ACK=despues_de_commit")
                    espera = 2
                    limite = time.monotonic() + 1
                    while ACTIVO:
                        conexion.process_data_events(time_limit=max(0, limite - time.monotonic()))
                        if time.monotonic() < limite and len(pendientes) < 100:
                            continue
                        lote, pendientes = pendientes, []
                        validos = []
                        for tag, evento, cuerpo, identificador, motivo in lote:
                            if evento is None:
                                aislar(tag, cuerpo, identificador, motivo)
                            else:
                                validos.append((tag, evento))
                        for invalido in procesar_lote(db, canal, validos):
                            aislar(*invalido)
                        limite = time.monotonic() + 1
                    # Al cerrar, las entregas que quedaron sin ACK vuelven a la cola.
            except (pika.exceptions.AMQPError, OSError) as error:
                registrar(f"BROKER_DESCONECTADO | error={type(error).__name__} | reintento_en={espera}s")
                limite = time.monotonic() + espera
                while ACTIVO and time.monotonic() < limite:
                    time.sleep(0.2)
                espera = min(espera * 2, 30)
    finally:
        db.close()


if __name__ == "__main__":
    ejecutar()
