"""Prepara Docker Compose del inventario sin detener ni iniciar servicios."""
import ast
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import tempfile

PAYLOAD = {'taller2/Dockerfile.inventario.vm': 'FROM python:3.13-slim\nWORKDIR /app\nCOPY coordinador/*.py coordinador/\nCOPY config/inventario.example.json config/inventario.example.json\nSTOPSIGNAL SIGINT\nENTRYPOINT ["python", "-u", "-m", "coordinador.motor"]\n', 'taller2/Dockerfile.inventario.vm.dockerignore': '**\n!coordinador/\n!coordinador/*.py\n!config/\n!config/inventario.example.json\n', 'taller2/Dockerfile.redis.vm': 'FROM redis:8.0.2\n', 'taller2/Dockerfile.redis.vm.dockerignore': '**\n', 'taller2/compose.inventario-vm.yml': '# PF_INVENTARIO_VM_V1\nservices:\n  redis:\n    image: pf-redis-vm:8.0.2\n    build:\n      context: ..\n      dockerfile: taller2/Dockerfile.redis.vm\n    user: "${PF_VM_UID:?}:${PF_VM_GID:?}"\n    network_mode: host\n    restart: unless-stopped\n    command:\n      - redis-server\n      - /usr/local/etc/redis/redis.conf\n      - --daemonize\n      - "no"\n      - --supervised\n      - "no"\n      - --logfile\n      - ""\n      - --pidfile\n      - /tmp/redis-pf.pid\n    environment:\n      REDIS_PASSWORD: "${REDIS_PASSWORD:?Falta REDIS_PASSWORD}"\n    volumes:\n      - type: bind\n        source: "${PF_VM_REPO:?}/config/redis.docker.local.conf"\n        target: /usr/local/etc/redis/redis.conf\n        read_only: true\n        bind:\n          create_host_path: false\n      - type: bind\n        source: "${PF_VM_REPO:?}/datos/redis"\n        target: /data\n        bind:\n          create_host_path: false\n    healthcheck:\n      test: ["CMD-SHELL", \'REDISCLI_AUTH="$$REDIS_PASSWORD" redis-cli -h 127.0.0.1 -p 6379 PING | grep -qx PONG\']\n      interval: 5s\n      timeout: 5s\n      retries: 12\n      start_period: 15s\n    stop_grace_period: 30s\n\n  inventario:\n    image: pf-inventario-vm:1\n    build:\n      context: ..\n      dockerfile: taller2/Dockerfile.inventario.vm\n    user: "${PF_VM_UID:?}:${PF_VM_GID:?}"\n    network_mode: host\n    restart: unless-stopped\n    command: ["${PF_VM_NODE_ID:?}", "--inventario"]\n    environment:\n      TALLER_TOKEN: "${TALLER_TOKEN:?Falta TALLER_TOKEN}"\n      REDIS_PASSWORD: "${REDIS_PASSWORD:?Falta REDIS_PASSWORD}"\n      TALLER_REDIS_HOST: 127.0.0.1\n      TALLER_NODOS_CONFIG: /app/coordinador/nodos.json\n      PF_VM_NODE_ID: "${PF_VM_NODE_ID:?}"\n    volumes:\n      - type: bind\n        source: "${PF_VM_REPO:?}/datos"\n        target: /app/datos\n        bind:\n          create_host_path: false\n      - type: bind\n        source: "${PF_VM_REPO:?}/config"\n        target: /app/config\n        read_only: true\n        bind:\n          create_host_path: false\n      - type: bind\n        source: "${PF_VM_REPO:?}/coordinador/nodos.json"\n        target: /app/coordinador/nodos.json\n        read_only: true\n        bind:\n          create_host_path: false\n    depends_on:\n      redis:\n        condition: service_healthy\n    healthcheck:\n      test:\n        - CMD\n        - python\n        - -c\n        - "import json,os,urllib.request; p=urllib.request.build_opener(urllib.request.ProxyHandler({})); d=json.load(p.open(\'http://127.0.0.1:5000/estado\',timeout=2)); assert d[\'nodo\']==int(os.environ[\'PF_VM_NODE_ID\'])"\n      interval: 5s\n      timeout: 5s\n      retries: 12\n      start_period: 15s\n    stop_grace_period: 15s\n', 'docs/PF_inventario_docker_vm.md': '# Inventario y Redis por VM\n\nEste perfil conserva la bitácora en `datos/nodoN` y los RDB/AOF en\n`datos/redis` mediante bind mounts. El proceso usa el UID/GID del dueño\ndel repositorio. Usa la red del host Linux para mantener las IP Tailscale\ny los puertos 5000/6379 del despliegue existente.\n\nArchivos locales excluidos de Git:\n- `.env`: TALLER_TOKEN y REDIS_PASSWORD existentes.\n- `config/redis.local.conf`: configuración nativa existente; contiene credenciales.\n- `config/redis.docker.local.conf`: copia privada con `dir /data`.\n- `config/docker-vm.local.env`: ruta de la VM, UID/GID e identificador.\n\nPreparar con `python3 PF_preparar_inventario_docker.py` desde el repositorio\ndel inventario; no usar la copia de trabajo del agente. No ejecutar como root.\nEl preparador no cambia procesos ni datos persistentes.\n\nPara construir, desde la raíz (sustituir N por el nodo):\n\n```sh\nsudo docker compose --env-file .env --env-file config/docker-vm.local.env \\\n  -p pf-inventario-nodoN -f taller2/compose.inventario-vm.yml build\n```\n\n## Cambio desde la ejecución nativa\n\nAntes del cambio, verificar convergencia, elegir una réplica y conservar\nel hash de inventario y bitácora. Preparar las imágenes con los servicios\nnativos todavía activos. Después detener SOLO el proceso de inventario\nde ese nodo, detener Redis con `SHUTDOWN SAVE` y comprobar que los puertos\n5000/6379 estén libres. Con ambos procesos detenidos, guardar una copia\nprivada completa de `datos`, `.env`, `config` y `coordinador/nodos.json`.\nNo copiar solo el archivo AOF base: el directorio multipartes contiene\nmanifiesto, base e incrementales y debe preservarse completo.\n\nCon la copia en frío terminada:\n\n```sh\nsudo docker compose --env-file .env --env-file config/docker-vm.local.env \\\n  -p pf-inventario-nodoN -f taller2/compose.inventario-vm.yml \\\n  up -d --no-build --pull never --wait --wait-timeout 90\n```\n\nVerificar el ID, la bitácora, el inventario y la convergencia de los tres\nnodos. Hacer el cambio de un solo nodo cada vez.\n\n## Reversión al arranque nativo\n\nDetener el proyecto de inventario con `docker compose ... stop` y comprobar\nque los puertos estén libres. Redis 8.0.2 y ambos modos usan los mismos\narchivos; arrancar `redis-server config/redis.local.conf` y después\n`python3 -u coordinador/nodo.py N --inventario` con el entorno existente.\nNo restaurar una copia antigua sobre los datos actuales salvo diagnóstico\nexplícito: podría descartar operaciones posteriores. No ejecutar simultáneamente\nlas dos modalidades sobre el mismo directorio ni inicializar recursos.\n\nLos agentes y el coordinador gRPC pertenecen a proyectos Compose separados.\nEste perfil no los inicia ni los detiene. No depende de servicios systemd\nRedis del sistema: mantenerlos desactivados cuando ocupen el mismo puerto.\n'}


def verificar_runtime(cliente, raiz):
    info = dict(linea.split(":", 1) for linea in cliente.command("INFO", "server").splitlines()
                if ":" in linea and not linea.startswith("#"))
    if info.get("redis_version") != "8.0.2":
        raise ValueError("Este perfil requiere Redis nativo 8.0.2; no se preparó un cambio de versión.")
    directorio = cliente.command("CONFIG", "GET", "dir")
    if len(directorio) != 2 or Path(directorio[1]).resolve() != (raiz / "datos/redis").resolve():
        raise ValueError("El Redis activo no usa datos/redis del repositorio actual.")
    persistencia = cliente.command("CONFIG", "GET", "appendonly")
    if persistencia != ["appendonly", "yes"]:
        raise ValueError("El Redis activo no tiene la persistencia AOF esperada.")


def adaptar_redis(texto, raiz):
    opciones = {}
    resultado = []
    for linea in texto.splitlines():
        campos = shlex.split(linea, comments=True, posix=True)
        if campos:
            nombre = campos[0].lower()
            if nombre in {"include", "loadmodule", "aclfile", "tls-port"}:
                raise ValueError(f"La configuración usa {nombre}; requiere revisar sus archivos adicionales.")
            if nombre in {"dir", "appendonly", "requirepass", "port"}:
                if nombre in opciones or len(campos) != 2:
                    raise ValueError(f"Configuración repetida o inesperada: {nombre}")
                opciones[nombre] = campos[1]
            if nombre == "dir":
                resultado.append("dir /data")
                continue
        resultado.append(linea)
    esperado = (raiz / "datos/redis").resolve()
    if "dir" not in opciones or Path(opciones["dir"]).resolve() != esperado:
        raise ValueError("La carpeta Redis no coincide con datos/redis del repositorio; no se movieron datos.")
    if opciones.get("appendonly", "").lower() != "yes":
        raise ValueError("Se esperaba persistencia AOF activada; revisar antes de preparar el cambio.")
    if not opciones.get("requirepass"):
        raise ValueError("Falta requirepass en la configuración existente.")
    if opciones.get("port", "6379") != "6379":
        raise ValueError("El puerto Redis es distinto de 6379.")
    return "\n".join(resultado) + "\n"


def escribir(ruta, texto, privado=False):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=ruta.parent, delete=False) as archivo:
            temporal = Path(archivo.name)
            archivo.write(texto)
        if privado:
            temporal.chmod(0o600)
        elif ruta.exists():
            shutil.copymode(ruta, temporal)
        os.replace(temporal, ruta)
    finally:
        if temporal is not None and temporal.exists():
            temporal.unlink()


def main():
    if os.name != "posix" or os.getuid() == 0:
        raise SystemExit("Ejecuta con python3, sin sudo, desde el repositorio activo de la VM.")
    coincidencia = re.fullmatch(r"nodo([123])", socket.gethostname().split(".")[0])
    if not coincidencia:
        raise SystemExit("Este preparador es para los nodos de inventario 1, 2 y 3.")
    nodo = int(coincidencia[1])
    raiz = Path.cwd().resolve()
    if any(caracter in str(raiz) for caracter in ("$", "\n", "\r")):
        raise SystemExit("Ruta de repositorio no compatible con la plantilla de variables.")
    for nombre in (".env", "config/redis.local.conf", "config/inventario.example.json",
                   "coordinador/motor.py", "coordinador/nodos.json", "coordinador/bitacora.py"):
        if not (raiz / nombre).is_file():
            raise SystemExit(f"Falta {nombre}. Usa el repositorio del inventario, no la copia del agente.")
    for nombre in ("datos/redis", f"datos/nodo{nodo}"):
        if not (raiz / nombre).is_dir():
            raise SystemExit(f"Falta {nombre}; no se creó un inventario vacío.")
    password = os.environ.get("REDIS_PASSWORD")
    if not password:
        raise SystemExit("Carga primero .env con set -a; source .env; set +a, sin mostrar su contenido.")
    from coordinador.redis_inventario import RedisBackend
    verificar_runtime(RedisBackend(password, 6379), raiz)
    nodos = json.loads((raiz / "coordinador/nodos.json").read_text(encoding="utf-8-sig"))
    puerto = nodos[str(nodo)]["puerto"]
    if int(puerto) != 5000:
        raise SystemExit("Se esperaba la API del inventario en el puerto 5000.")
    ast.parse((raiz / "coordinador/motor.py").read_text(encoding="utf-8-sig"))
    destinos = dict(PAYLOAD)
    destinos["config/redis.docker.local.conf"] = adaptar_redis(
        (raiz / "config/redis.local.conf").read_text(encoding="utf-8"), raiz)
    destinos["config/docker-vm.local.env"] = (
        "PF_VM_REPO=" + json.dumps(str(raiz), ensure_ascii=False) + "\n"
        f"PF_VM_NODE_ID={nodo}\nPF_VM_UID={os.getuid()}\nPF_VM_GID={os.getgid()}\n"
    )
    for nombre, contenido in destinos.items():
        ruta = raiz / nombre
        if ruta.exists() and ruta.read_text(encoding="utf-8") != contenido:
            raise SystemExit(f"Ya existe una versión diferente de {nombre}; revisar antes de reemplazar.")
    gitignore = raiz / ".gitignore"
    ignore = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    for regla in ("/.env", "/config/redis.local.conf", "/config/redis.docker.local.conf", "/config/docker-vm.local.env"):
        if regla not in ignore.splitlines():
            ignore = ignore.rstrip("\r\n") + "\n" + regla + "\n"
    destinos[".gitignore"] = ignore
    cambios = {nombre: contenido for nombre, contenido in destinos.items()
               if not (raiz / nombre).is_file() or (raiz / nombre).read_text(encoding="utf-8") != contenido}
    if cambios:
        respaldo = Path.home() / "respaldos_taller" / ("preparacion_docker_vm_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
        respaldo.mkdir(parents=True, mode=0o700)
        # Respaldo de configuración; la copia en frío de datos corresponde al cambio posterior.
        for nombre in ("config/redis.local.conf", "coordinador/nodos.json", ".gitignore"):
            origen = raiz / nombre
            if origen.is_file():
                destino = respaldo / nombre
                destino.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origen, destino)
        if ".gitignore" in cambios:
            escribir(raiz / ".gitignore", cambios[".gitignore"])
        for nombre, contenido in cambios.items():
            if nombre == ".gitignore":
                continue
            escribir(raiz / nombre, contenido, privado=nombre.startswith("config/"))
        print(f"RESPALDO_CONFIGURACION={respaldo}")
    print(f"NODO={nodo} | USUARIO={os.getuid()}:{os.getgid()}")
    print("PREPARACION_DOCKER_INVENTARIO_LISTA")
    print("Datos actuales conservados en:", raiz / "datos")
    print("Esta preparación no detuvo ni inició servicios. Construye las imágenes antes del cambio.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError) as error:
        raise SystemExit(str(error))
