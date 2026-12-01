import os
from pathlib import Path
import runpy

print("ARRANQUE_SAGA: iniciando configuración", flush=True)

archivo = Path("/run/secrets/rabbitmq_password")
clave = archivo.read_text(encoding="utf-8")
if not clave:
    raise RuntimeError("El archivo de contraseña RabbitMQ está vacío.")

os.environ["RABBITMQ_PASSWORD"] = clave
print("ARRANQUE_SAGA: contraseña cargada", flush=True)

modulo = runpy.run_path(
    "/app/coordinador/coordinador.py",
    run_name="pf_grpc"
)

servidor = modulo.get("serve")
if not callable(servidor):
    raise RuntimeError("No se encontró la función serve del coordinador.")

print("ARRANQUE_SAGA: iniciando servidor gRPC", flush=True)
servidor()

raise RuntimeError("El servidor gRPC terminó inesperadamente.")
