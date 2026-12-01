"""Preflight de solo lectura, ejecutado dentro del contenedor coordinador."""
from datetime import datetime, timezone
import os
from pathlib import Path
import socket
import pika
from taller2.saga.inventario import consultar_api, descubrir_inventario

print(datetime.now(timezone.utc).isoformat(), flush=True)
token = os.environ['TALLER_TOKEN']
lider, replica = descubrir_inventario(token)
estado = consultar_api(lider, '/estado', token)
if estado['nodo'] != estado['lider']:
    raise SystemExit('La elección cambió durante la consulta. Repetir preflight.')
print('LIDER_DESCUBIERTO:', estado['nodo'], '| EPOCA:', estado['epoca'], '| URL:', lider, flush=True)
estado_replica = consultar_api(replica, '/estado', token)
print('REPLICA_DESCUBIERTA:', estado_replica['nodo'], '| URL:', replica, flush=True)
vistas = []
for nombre, url in [('LIDER', lider), ('REPLICA', replica)]:
    inventario = consultar_api(url, '/inventario', token)
    vistas.append(inventario)
    print(nombre, os.environ['SAGA_RECURSO'], inventario['inventory'][os.environ['SAGA_RECURSO']]['available'], flush=True)
if vistas[0]['inventory_hash'] != vistas[1]['inventory_hash']:
    raise SystemExit('Las vistas todavía no coinciden; esperar y repetir.')
with socket.create_connection(('reservas', 50052), timeout=5):
    print('RESERVAS_ACCESIBLE', flush=True)
clave = Path('/run/secrets/rabbitmq_password').read_text(encoding='utf-8')
with pika.BlockingConnection(pika.ConnectionParameters(
    host=os.environ['RABBITMQ_HOST'], credentials=pika.PlainCredentials('taller', clave),
    socket_timeout=5, stack_timeout=10, blocked_connection_timeout=10,
)):
    print('RABBITMQ_AUTENTICADO', flush=True)
print('DEPENDENCIAS_VERIFICADAS', flush=True)
