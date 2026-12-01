"""Prueba local gRPC de una Saga; conserva UUID para reintentos seguros."""
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4
import grpc
import pika
from telematica_pb2 import AllocationRequest
from telematica_pb2_grpc import CoordinatorServiceStub
from taller2.saga.inventario import consultar_api, descubrir_inventario

def registrar(texto):
    print(f'{datetime.now(timezone.utc).isoformat()} | {texto}', flush=True)

token = os.environ['TALLER_TOKEN']
lider, replica = descubrir_inventario(token)
recurso = os.environ['SAGA_RECURSO']
inventario = consultar_api(lider, '/inventario', token)
copia = consultar_api(replica, '/inventario', token)
if inventario['inventory_hash'] != copia['inventory_hash']:
    raise SystemExit('Esperar convergencia antes de asignar.')
clave = Path('/run/secrets/rabbitmq_password').read_text(encoding='utf-8')
with pika.BlockingConnection(pika.ConnectionParameters(
    host=os.environ['RABBITMQ_HOST'], credentials=pika.PlainCredentials('taller', clave),
    socket_timeout=5, stack_timeout=10, blocked_connection_timeout=10,
)):
    registrar('RABBITMQ_AUTENTICADO')

archivo = Path('/app/datos/pf_saga_exito_id.txt')
if archivo.exists():
    saga_id = str(UUID(archivo.read_text().strip()))
else:
    if recurso != 'node2' or inventario['inventory'][recurso]['available']['cpu'] != 2:
        raise SystemExit('La capacidad inicial no es la esperada; no se creó la solicitud.')
    saga_id = str(uuid4())
    with archivo.open('x') as salida:
        salida.write(saga_id)
registrar(f'SAGA_ID={saga_id}')
peticion = AllocationRequest(node_id='nodo5', resource_type='CPU', requested_amount=1,
                             lamport_timestamp=1, request_id=saga_id)
with grpc.insecure_channel('127.0.0.1:50051') as canal:
    cliente = CoordinatorServiceStub(canal)
    for numero in (1, 2):
        respuesta = cliente.RequestAllocation(peticion, timeout=40,
            metadata=(('authorization', f'Bearer {token}'),))
        registrar(f'SOLICITUD={numero} | EXITO={respuesta.success} | ID={respuesta.allocation_id} | {respuesta.reason}')
        if not respuesta.success or respuesta.allocation_id != saga_id:
            raise SystemExit('Sin confirmación; conservar UUID y compartir salida antes de continuar.')

lider, replica = descubrir_inventario(token)
vista = consultar_api(replica, '/inventario', token)['inventory'][recurso]
if vista['winner_operation'] != saga_id or vista['available']['cpu'] != 1:
    raise SystemExit(f'Revisar réplica antes de continuar: {vista}')
db = sqlite3.connect('file:' + os.environ['SAGA_DB'] + '?mode=ro', uri=True)
estado = db.execute('SELECT estado FROM sagas WHERE saga_id = ?', (saga_id,)).fetchone()
db.close()
if estado != ('completada',):
    raise SystemExit(f'Estado persistido inesperado: {estado}')
registrar('ESTADO_PERSISTIDO=completada')
registrar(f'REPLICA_VERIFICADA | {recurso} | CPU_DISPONIBLE=1')
registrar('DOS_SOLICITUDES_MISMO_UUID | UNA_CPU_DESCONTADA')
