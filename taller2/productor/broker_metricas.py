"""Caché persistente y publicador de métricas independiente de los reintentos gRPC."""
from contextlib import closing
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import sqlite3
import threading
from uuid import uuid4


def registrar(texto):
    print(f"{datetime.now(timezone.utc).isoformat()} | {texto}", flush=True)


class ColaMetricas:
    def __init__(self, ruta, nodo):
        if not isinstance(nodo, str) or not 1 <= len(nodo) <= 128:
            raise ValueError("Identificador de agente inválido")
        self.ruta = str(ruta)
        self.nodo = nodo
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        with closing(self.conectar()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS estado (
                    id INTEGER PRIMARY KEY CHECK(id=1), nodo TEXT NOT NULL,
                    lamport INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS muestras (
                    message_id TEXT PRIMARY KEY, lamport INTEGER UNIQUE NOT NULL,
                    cuerpo TEXT NOT NULL, enviada INTEGER NOT NULL DEFAULT 0,
                    creada_utc TEXT NOT NULL, confirmada_utc TEXT
                );
            """)
            db.execute("INSERT OR IGNORE INTO estado VALUES (1, ?, 0)", (nodo,))
            identidad = db.execute("SELECT nodo FROM estado WHERE id=1").fetchone()[0]
            if identidad != nodo:
                raise ValueError("El volumen de métricas pertenece a otro agente")

    def conectar(self):
        db = sqlite3.connect(self.ruta, timeout=15)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def encolar(self, metricas, timestamp):
        for nombre in ("cpu", "memoria"):
            valor = metricas[nombre]
            if type(valor) not in (int, float) or not math.isfinite(valor) or not 0 <= valor <= 100:
                raise ValueError("Métrica de CPU o memoria inválida")
        if type(timestamp) is not int or timestamp < 0:
            raise ValueError("Timestamp inválido")
        with closing(self.conectar()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            reloj = db.execute("SELECT lamport FROM estado WHERE id=1").fetchone()[0] + 1
            if reloj >= 2**63 - 1:
                raise OverflowError("Reloj Lamport agotado")
            evento = {
                "message_id": str(uuid4()), "node_id": self.nodo,
                "lamport_time": reloj,
                "data": {
                    "timestamp": timestamp,
                    "cpu_usage": metricas["cpu"], "memory_usage": metricas["memoria"],
                    "origen": metricas.get("origen", "/host/proc"),
                },
            }
            cuerpo = json.dumps(evento, sort_keys=True, ensure_ascii=False, allow_nan=False)
            db.execute("UPDATE estado SET lamport=? WHERE id=1", (reloj,))
            db.execute("INSERT INTO muestras (message_id,lamport,cuerpo,creada_utc) VALUES (?,?,?,?)",
                       (evento["message_id"], reloj, cuerpo, datetime.now(timezone.utc).isoformat()))
        return evento

    def pendiente(self):
        with closing(self.conectar()) as db:
            return db.execute("SELECT message_id, cuerpo FROM muestras WHERE enviada=0 ORDER BY lamport LIMIT 1").fetchone()

    def confirmar(self, identificador):
        with closing(self.conectar()) as db, db:
            cursor = db.execute("UPDATE muestras SET enviada=1, confirmada_utc=? WHERE message_id=?",
                                (datetime.now(timezone.utc).isoformat(), identificador))
            if cursor.rowcount != 1:
                raise ValueError("La confirmación no corresponde a una muestra guardada")
            # Retiene las últimas 1000 muestras confirmadas y todas las pendientes.
            db.execute("""DELETE FROM muestras WHERE enviada=1 AND message_id NOT IN (
                SELECT message_id FROM muestras WHERE enviada=1 ORDER BY lamport DESC LIMIT 1000
            )""")


def publicar_uno(canal, cola, pika):
    pendiente = cola.pendiente()
    if pendiente is None:
        return None
    identificador, cuerpo = pendiente
    resultado = canal.basic_publish(
        exchange="", routing_key="metrics", body=cuerpo.encode("utf-8"), mandatory=True,
        properties=pika.BasicProperties(
            content_type="application/json", delivery_mode=2, message_id=identificador,
        ),
    )
    if resultado is False:
        raise pika.exceptions.AMQPError("RabbitMQ no confirmó la publicación")
    # El canal debe tener publisher confirms activados antes de llamar a esta función.
    cola.confirmar(identificador)
    return json.loads(cuerpo)


class Publicador:
    def __init__(self, cola, clave):
        self.cola = cola
        self.clave = clave
        self.error = None
        self.parar = threading.Event()
        self.despertar = threading.Event()
        self.hilo = threading.Thread(target=self.ejecutar, name="publicador-metricas", daemon=True)

    def ejecutar(self):
        try:
            self.bucle()
        except Exception as error:
            self.error = error
            registrar(f"ERROR_PUBLICADOR | error={type(error).__name__} | cache_conservada")

    def bucle(self):
        import pika
        espera = 2
        while not self.parar.is_set():
            try:
                parametros = pika.ConnectionParameters(
                    host=os.environ.get("RABBITMQ_HOST", "100.125.242.122"),
                    credentials=pika.PlainCredentials("taller", self.clave),
                    heartbeat=30, socket_timeout=5, stack_timeout=10,
                    blocked_connection_timeout=10,
                )
                with pika.BlockingConnection(parametros) as conexion:
                    canal = conexion.channel()
                    canal.queue_declare(queue="metrics", durable=True)
                    canal.confirm_delivery()
                    registrar(f"PUBLICADOR_ACTIVO | nodo={self.cola.nodo} | cola=metrics")
                    espera = 2
                    while not self.parar.is_set():
                        self.despertar.clear()
                        evento = publicar_uno(canal, self.cola, pika)
                        if evento is not None:
                            registrar(f"PUBLICACION_CONFIRMADA | cola=metrics | nodo={evento['node_id']} "
                                      f"| id={evento['message_id']} | lamport={evento['lamport_time']}")
                        else:
                            self.despertar.wait(timeout=0.5)
                        conexion.process_data_events(time_limit=0)
            except (pika.exceptions.AMQPError, OSError) as error:
                registrar(f"BROKER_REINTENTO | nodo={self.cola.nodo} | error={type(error).__name__} "
                          f"| espera={espera}s | cache_conservada")
                self.parar.wait(timeout=espera)
                espera = min(espera * 2, 30)


_publicador = None
_cerrojo = threading.Lock()


def encolar_metricas(metricas, nodo, timestamp):
    global _publicador
    with _cerrojo:
        if _publicador is None:
            ruta = os.environ.get("AGENTE_METRICAS_DB")
            if not ruta:
                raise RuntimeError("Falta compose.agente-broker.yml y su volumen de datos")
            clave = Path("/run/secrets/rabbitmq_password").read_text(encoding="utf-8")
            if not clave:
                raise RuntimeError("La contraseña RabbitMQ está vacía")
            _publicador = Publicador(ColaMetricas(ruta, nodo), clave)
        if _publicador.cola.nodo != nodo:
            raise RuntimeError("Se intentó cambiar la identidad del publicador")
        if _publicador.error is not None:
            raise RuntimeError("El publicador falló; se conserva la caché para el reinicio") from _publicador.error
        evento = _publicador.cola.encolar(metricas, timestamp)
        registrar(f"METRICA_EN_CACHE | nodo={nodo} | id={evento['message_id']} | lamport={evento['lamport_time']}")
        if not _publicador.hilo.is_alive():
            _publicador.hilo.start()
        _publicador.despertar.set()
    return evento
