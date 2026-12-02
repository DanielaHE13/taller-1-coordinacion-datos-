"""Configura publicación automática de métricas y caché persistente del agente."""
import ast
from datetime import datetime, timezone
from getpass import getpass
import os
from pathlib import Path
import shutil
import tempfile

PAYLOAD = {'taller2/productor/broker_metricas.py': '"""Caché persistente y publicador de métricas independiente de los reintentos gRPC."""\nfrom contextlib import closing\nfrom datetime import datetime, timezone\nimport json\nimport math\nimport os\nfrom pathlib import Path\nimport sqlite3\nimport threading\nfrom uuid import uuid4\n\n\ndef registrar(texto):\n    print(f"{datetime.now(timezone.utc).isoformat()} | {texto}", flush=True)\n\n\nclass ColaMetricas:\n    def __init__(self, ruta, nodo):\n        if not isinstance(nodo, str) or not 1 <= len(nodo) <= 128:\n            raise ValueError("Identificador de agente inválido")\n        self.ruta = str(ruta)\n        self.nodo = nodo\n        Path(ruta).parent.mkdir(parents=True, exist_ok=True)\n        with closing(self.conectar()) as db, db:\n            db.execute("PRAGMA journal_mode=WAL")\n            db.executescript("""\n                CREATE TABLE IF NOT EXISTS estado (\n                    id INTEGER PRIMARY KEY CHECK(id=1), nodo TEXT NOT NULL,\n                    lamport INTEGER NOT NULL\n                );\n                CREATE TABLE IF NOT EXISTS muestras (\n                    message_id TEXT PRIMARY KEY, lamport INTEGER UNIQUE NOT NULL,\n                    cuerpo TEXT NOT NULL, enviada INTEGER NOT NULL DEFAULT 0,\n                    creada_utc TEXT NOT NULL, confirmada_utc TEXT\n                );\n            """)\n            db.execute("INSERT OR IGNORE INTO estado VALUES (1, ?, 0)", (nodo,))\n            identidad = db.execute("SELECT nodo FROM estado WHERE id=1").fetchone()[0]\n            if identidad != nodo:\n                raise ValueError("El volumen de métricas pertenece a otro agente")\n\n    def conectar(self):\n        db = sqlite3.connect(self.ruta, timeout=15)\n        db.execute("PRAGMA synchronous=FULL")\n        return db\n\n    def encolar(self, metricas, timestamp):\n        for nombre in ("cpu", "memoria"):\n            valor = metricas[nombre]\n            if type(valor) not in (int, float) or not math.isfinite(valor) or not 0 <= valor <= 100:\n                raise ValueError("Métrica de CPU o memoria inválida")\n        if type(timestamp) is not int or timestamp < 0:\n            raise ValueError("Timestamp inválido")\n        with closing(self.conectar()) as db, db:\n            db.execute("BEGIN IMMEDIATE")\n            reloj = db.execute("SELECT lamport FROM estado WHERE id=1").fetchone()[0] + 1\n            if reloj >= 2**63 - 1:\n                raise OverflowError("Reloj Lamport agotado")\n            evento = {\n                "message_id": str(uuid4()), "node_id": self.nodo,\n                "lamport_time": reloj,\n                "data": {\n                    "timestamp": timestamp,\n                    "cpu_usage": metricas["cpu"], "memory_usage": metricas["memoria"],\n                    "origen": metricas.get("origen", "/host/proc"),\n                },\n            }\n            cuerpo = json.dumps(evento, sort_keys=True, ensure_ascii=False, allow_nan=False)\n            db.execute("UPDATE estado SET lamport=? WHERE id=1", (reloj,))\n            db.execute("INSERT INTO muestras (message_id,lamport,cuerpo,creada_utc) VALUES (?,?,?,?)",\n                       (evento["message_id"], reloj, cuerpo, datetime.now(timezone.utc).isoformat()))\n        return evento\n\n    def pendiente(self):\n        with closing(self.conectar()) as db:\n            return db.execute("SELECT message_id, cuerpo FROM muestras WHERE enviada=0 ORDER BY lamport LIMIT 1").fetchone()\n\n    def confirmar(self, identificador):\n        with closing(self.conectar()) as db, db:\n            cursor = db.execute("UPDATE muestras SET enviada=1, confirmada_utc=? WHERE message_id=?",\n                                (datetime.now(timezone.utc).isoformat(), identificador))\n            if cursor.rowcount != 1:\n                raise ValueError("La confirmación no corresponde a una muestra guardada")\n            # Retiene las últimas 1000 muestras confirmadas y todas las pendientes.\n            db.execute("""DELETE FROM muestras WHERE enviada=1 AND message_id NOT IN (\n                SELECT message_id FROM muestras WHERE enviada=1 ORDER BY lamport DESC LIMIT 1000\n            )""")\n\n\ndef publicar_uno(canal, cola, pika):\n    pendiente = cola.pendiente()\n    if pendiente is None:\n        return None\n    identificador, cuerpo = pendiente\n    resultado = canal.basic_publish(\n        exchange="", routing_key="metrics", body=cuerpo.encode("utf-8"), mandatory=True,\n        properties=pika.BasicProperties(\n            content_type="application/json", delivery_mode=2, message_id=identificador,\n        ),\n    )\n    if resultado is False:\n        raise pika.exceptions.AMQPError("RabbitMQ no confirmó la publicación")\n    # El canal debe tener publisher confirms activados antes de llamar a esta función.\n    cola.confirmar(identificador)\n    return json.loads(cuerpo)\n\n\nclass Publicador:\n    def __init__(self, cola, clave):\n        self.cola = cola\n        self.clave = clave\n        self.error = None\n        self.parar = threading.Event()\n        self.despertar = threading.Event()\n        self.hilo = threading.Thread(target=self.ejecutar, name="publicador-metricas", daemon=True)\n\n    def ejecutar(self):\n        try:\n            self.bucle()\n        except Exception as error:\n            self.error = error\n            registrar(f"ERROR_PUBLICADOR | error={type(error).__name__} | cache_conservada")\n\n    def bucle(self):\n        import pika\n        espera = 2\n        while not self.parar.is_set():\n            try:\n                parametros = pika.ConnectionParameters(\n                    host=os.environ.get("RABBITMQ_HOST", "100.125.242.122"),\n                    credentials=pika.PlainCredentials("taller", self.clave),\n                    heartbeat=30, socket_timeout=5, stack_timeout=10,\n                    blocked_connection_timeout=10,\n                )\n                with pika.BlockingConnection(parametros) as conexion:\n                    canal = conexion.channel()\n                    canal.queue_declare(queue="metrics", durable=True)\n                    canal.confirm_delivery()\n                    registrar(f"PUBLICADOR_ACTIVO | nodo={self.cola.nodo} | cola=metrics")\n                    espera = 2\n                    while not self.parar.is_set():\n                        self.despertar.clear()\n                        evento = publicar_uno(canal, self.cola, pika)\n                        if evento is not None:\n                            registrar(f"PUBLICACION_CONFIRMADA | cola=metrics | nodo={evento[\'node_id\']} "\n                                      f"| id={evento[\'message_id\']} | lamport={evento[\'lamport_time\']}")\n                        else:\n                            self.despertar.wait(timeout=0.5)\n                        conexion.process_data_events(time_limit=0)\n            except (pika.exceptions.AMQPError, OSError) as error:\n                registrar(f"BROKER_REINTENTO | nodo={self.cola.nodo} | error={type(error).__name__} "\n                          f"| espera={espera}s | cache_conservada")\n                self.parar.wait(timeout=espera)\n                espera = min(espera * 2, 30)\n\n\n_publicador = None\n_cerrojo = threading.Lock()\n\n\ndef encolar_metricas(metricas, nodo, timestamp):\n    global _publicador\n    with _cerrojo:\n        if _publicador is None:\n            ruta = os.environ.get("AGENTE_METRICAS_DB")\n            if not ruta:\n                raise RuntimeError("Falta compose.agente-broker.yml y su volumen de datos")\n            clave = Path("/run/secrets/rabbitmq_password").read_text(encoding="utf-8")\n            if not clave:\n                raise RuntimeError("La contraseña RabbitMQ está vacía")\n            _publicador = Publicador(ColaMetricas(ruta, nodo), clave)\n        if _publicador.cola.nodo != nodo:\n            raise RuntimeError("Se intentó cambiar la identidad del publicador")\n        if _publicador.error is not None:\n            raise RuntimeError("El publicador falló; se conserva la caché para el reinicio") from _publicador.error\n        evento = _publicador.cola.encolar(metricas, timestamp)\n        registrar(f"METRICA_EN_CACHE | nodo={nodo} | id={evento[\'message_id\']} | lamport={evento[\'lamport_time\']}")\n        if not _publicador.hilo.is_alive():\n            _publicador.hilo.start()\n        _publicador.despertar.set()\n    return evento\n', 'taller2/compose.agente-broker.yml': '# PF_METRICAS_BROKER_V1\nservices:\n  agente:\n    environment:\n      RABBITMQ_HOST: "100.125.242.122"\n      AGENTE_METRICAS_DB: /app/datos/metricas_agente.sqlite3\n    volumes:\n      - metricas_agente_datos:/app/datos\n    secrets:\n      - rabbitmq_password\nvolumes:\n  metricas_agente_datos:\nsecrets:\n  rabbitmq_password:\n    file: ./config/rabbitmq.password.local\n', 'pruebas/proyecto_final/broker/test_publicador_metricas.py': 'import json\nfrom pathlib import Path\nimport tempfile\nfrom types import SimpleNamespace\nimport unittest\nfrom uuid import uuid4\n\ntry:\n    from taller2.productor import broker_metricas as modulo\nexcept ModuleNotFoundError:\n    import broker_metricas as modulo\n\n\nclass ErrorBroker(Exception):\n    pass\n\n\nPIKA = SimpleNamespace(BasicProperties=lambda **campos: SimpleNamespace(**campos),\n                       exceptions=SimpleNamespace(AMQPError=ErrorBroker))\n\n\nclass Pruebas(unittest.TestCase):\n    def setUp(self):\n        self.carpeta = Path(tempfile.gettempdir()) / ("pf_publicador_test_" + uuid4().hex)\n        self.carpeta.mkdir()\n        self.ruta = self.carpeta / "metricas.sqlite3"\n        self.addCleanup(self.limpiar)\n        self.cola = modulo.ColaMetricas(self.ruta, "nodo5")\n        self.metricas = {"cpu": 25.5, "memoria": 40.1, "origen": "/host/proc"}\n\n    def limpiar(self):\n        for ruta in self.carpeta.iterdir():\n            if ruta.parent.resolve() != self.carpeta.resolve() or not ruta.is_file():\n                raise RuntimeError("Ruta de limpieza inesperada")\n            ruta.unlink()\n        self.carpeta.rmdir()\n\n    def test_cache_y_reloj_sobreviven_a_reabrir_la_base(self):\n        primero = self.cola.encolar(self.metricas, 100)\n        nueva = modulo.ColaMetricas(self.ruta, "nodo5")\n        self.assertEqual(nueva.pendiente()[0], primero["message_id"])\n        segundo = nueva.encolar(self.metricas, 101)\n        self.assertEqual(segundo["lamport_time"], primero["lamport_time"] + 1)\n\n    def test_no_permite_usar_volumen_de_otro_agente(self):\n        with self.assertRaises(ValueError):\n            modulo.ColaMetricas(self.ruta, "nodo1")\n\n    def test_fallo_de_publicacion_conserva_mismo_uuid_y_cuerpo(self):\n        self.cola.encolar(self.metricas, 100)\n        antes = self.cola.pendiente()\n        def fallar(**_):\n            raise ErrorBroker()\n        with self.assertRaises(ErrorBroker):\n            modulo.publicar_uno(SimpleNamespace(basic_publish=fallar), self.cola, PIKA)\n        self.assertEqual(self.cola.pendiente(), antes)\n\n    def test_nack_conserva_mensaje_pendiente(self):\n        e = self.cola.encolar(self.metricas, 100)\n        with self.assertRaises(ErrorBroker):\n            modulo.publicar_uno(SimpleNamespace(basic_publish=lambda **_: False), self.cola, PIKA)\n        self.assertEqual(self.cola.pendiente()[0], e["message_id"])\n\n    def test_solo_marca_enviada_despues_de_confirmar_y_usa_mensaje_persistente(self):\n        e = self.cola.encolar(self.metricas, 100)\n        def publicar(**argumentos):\n            self.assertIsNotNone(self.cola.pendiente())\n            self.assertEqual(argumentos["routing_key"], "metrics")\n            self.assertTrue(argumentos["mandatory"])\n            self.assertEqual(argumentos["properties"].delivery_mode, 2)\n            self.assertEqual(argumentos["properties"].message_id, e["message_id"])\n            self.assertEqual(json.loads(argumentos["body"]), e)\n        publicado = modulo.publicar_uno(SimpleNamespace(basic_publish=publicar), self.cola, PIKA)\n        self.assertEqual(publicado, e)\n        self.assertIsNone(self.cola.pendiente())\n\n    def test_vacia_no_publica(self):\n        self.assertIsNone(modulo.publicar_uno(SimpleNamespace(), self.cola, PIKA))\n\n    def test_pendientes_salen_en_orden_del_reloj(self):\n        e1 = self.cola.encolar(self.metricas, 100)\n        e2 = self.cola.encolar(self.metricas, 101)\n        self.assertEqual(self.cola.pendiente()[0], e1["message_id"])\n        self.cola.confirmar(e1["message_id"])\n        self.assertEqual(self.cola.pendiente()[0], e2["message_id"])\n\n    def test_metrica_invalida_no_avanza_reloj(self):\n        with self.assertRaises(ValueError):\n            self.cola.encolar(dict(self.metricas, cpu=float("nan")), 100)\n        with self.assertRaises(ValueError):\n            self.cola.encolar(dict(self.metricas, memoria=101), 100)\n        self.assertEqual(self.cola.encolar(self.metricas, 101)["lamport_time"], 1)\n\n\nif __name__ == "__main__":\n    unittest.main()\n'}
MARCADOR = "# PF_METRICAS_BROKER_V1"


def preparar_agente(texto):
    ast.parse(texto)
    if "# PF_METRICAS_REALES_V1" not in texto:
        raise ValueError("Primero instala las métricas reales de la VM.")
    if MARCADOR in texto:
        if "encolar_metricas(metricas, NODE_ID, timestamp_muestra)" not in texto:
            raise ValueError("Se detectó una instalación parcial del publicador.")
        return texto
    cambios = (
        ("    metricas = leer_metricas_vm()",
         "    from .broker_metricas import encolar_metricas\n"
         "    metricas = leer_metricas_vm()\n"
         "    timestamp_muestra = int(time.time())\n"
         "    encolar_metricas(metricas, NODE_ID, timestamp_muestra)"),
        ("timestamp=int(time.time()),", "timestamp=timestamp_muestra,"),
    )
    for antes, despues in cambios:
        if texto.count(antes) != 1:
            raise ValueError(f"El agente cambió; se esperaba una aparición de {antes!r}. Comparte esta salida.")
        texto = texto.replace(antes, despues, 1)
    texto = MARCADOR + "\n" + texto
    ast.parse(texto)
    return texto


def preparar_dockerfile(texto):
    dependencias = "grpcio==1.85.3 grpcio-tools==1.85.3"
    if "pika==1.5.0" not in texto:
        if "pika" in texto or texto.count(dependencias) != 1:
            raise ValueError("Dockerfile distinto del esperado; no se cambió la versión de sus dependencias.")
        texto = texto.replace(dependencias, dependencias + " pika==1.5.0", 1)
    copia = "COPY productor/broker_metricas.py productor/broker_metricas.py"
    if copia not in texto:
        if texto.count("CMD ") != 1:
            raise ValueError("No se encontró un CMD único en Dockerfile.agente")
        texto = texto.replace("CMD ", copia + "\n\nCMD ", 1)
    return texto


def agregar_regla(texto, regla):
    if regla in texto.splitlines():
        return texto
    return texto.rstrip("\r\n") + "\n" + regla + "\n"


def escribir(ruta, contenido):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=ruta.parent, delete=False) as archivo:
            temporal = Path(archivo.name)
            archivo.write(contenido)
        if ruta.exists():
            shutil.copymode(ruta, temporal)
        os.replace(temporal, ruta)
    finally:
        if temporal is not None and temporal.exists():
            temporal.unlink()


def main():
    if os.name != "posix":
        raise SystemExit("Ejecuta este instalador en la VM del agente, desde su repositorio.")
    raiz = Path.cwd()
    for nombre in ("taller2/productor/agente.py", "taller2/Dockerfile.agente", "taller2/compose.agente.yml", "taller2/compose.metricas-reales.yml"):
        if not (raiz / nombre).is_file():
            raise SystemExit(f"Falta {nombre}; ejecuta desde la carpeta activa del agente.")
    destinos = dict(PAYLOAD)
    for nombre, contenido in PAYLOAD.items():
        ruta = raiz / nombre
        if ruta.exists() and ruta.read_text(encoding="utf-8") != contenido:
            raise SystemExit(f"Ya existe una versión diferente de {nombre}. Comparte esta salida antes de continuar.")
        if nombre.endswith(".py"):
            ast.parse(contenido)
    destinos["taller2/productor/agente.py"] = preparar_agente((raiz / "taller2/productor/agente.py").read_text(encoding="utf-8"))
    destinos["taller2/Dockerfile.agente"] = preparar_dockerfile((raiz / "taller2/Dockerfile.agente").read_text(encoding="utf-8"))
    reglas = {
        ".gitignore": "/taller2/config/rabbitmq.password.local",
        "taller2/Dockerfile.agente.dockerignore": "config/rabbitmq.password.local",
    }
    for nombre, regla in reglas.items():
        ruta = raiz / nombre
        # Un archivo específico sustituye al .dockerignore general: conservar sus reglas.
        if ruta.exists():
            anterior = ruta.read_text(encoding="utf-8")
        elif nombre.endswith("Dockerfile.agente.dockerignore") and (raiz / "taller2/.dockerignore").is_file():
            anterior = (raiz / "taller2/.dockerignore").read_text(encoding="utf-8")
        else:
            anterior = ""
        destinos[nombre] = agregar_regla(anterior, regla)

    secreto = raiz / "taller2/config/rabbitmq.password.local"
    clave = None
    if secreto.exists():
        if not secreto.is_file() or not secreto.read_bytes():
            raise SystemExit("El archivo de contraseña existente está vacío o no es un archivo. No se reemplazó.")
        print("CONTRASENA_EXISTENTE_REUTILIZADA")
    else:
        clave = getpass("Contraseña ACTUAL de RabbitMQ del usuario taller (no se muestra): ")
        if not clave:
            raise SystemExit("La contraseña no puede estar vacía; no se modificó el agente.")

    cambios = {nombre: contenido for nombre, contenido in destinos.items()
               if not (raiz / nombre).is_file() or (raiz / nombre).read_text(encoding="utf-8") != contenido}
    if cambios:
        respaldo = Path.home() / "respaldos_taller" / ("productor_metricas_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
        respaldo.mkdir(parents=True, mode=0o700)
        for nombre in cambios:
            ruta = raiz / nombre
            if ruta.is_file():
                copia = respaldo / nombre
                copia.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ruta, copia)
        (respaldo / "archivos_del_ajuste.txt").write_text("\n".join(cambios) + "\n", encoding="utf-8")
        for nombre, contenido in cambios.items():
            escribir(raiz / nombre, contenido)
        print(f"RESPALDO={respaldo}")
    if clave is not None:
        secreto.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(secreto, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as archivo:
            archivo.write(clave)
    secreto.chmod(0o600)
    print("PUBLICADOR_METRICAS_INSTALADO")
    print("Ahora ejecuta las pruebas, reconstruye la imagen y recrea el agente con los tres archivos Compose.")


if __name__ == "__main__":
    main()
