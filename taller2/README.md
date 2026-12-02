# Perfiles del despliegue parcial

Estos perfiles conservan sus rutas originales. Sus rutas relativas de build y bind mounts dependen
de estar en `taller2/`; no moverlos aisladamente a otra carpeta.

## Coordinador del nodo 2

Archivos: `compose.grpc.yml`, `compose.reservas.yml`, `compose.saga.yml`, `compose.eventos.yml`.
Proyecto observado: `pf-grpc`. Requiere `.env` privado en la raíz y
`taller2/config/rabbitmq.password.local`, también privado. Las IP Tailscale se mantienen.

Consulta de servicios, desde la raíz, para un despliegue ya configurado:

```bash
sudo docker compose --env-file .env -p pf-grpc \
  -f taller2/compose.grpc.yml -f taller2/compose.reservas.yml \
  -f taller2/compose.saga.yml -f taller2/compose.eventos.yml ps
```

El servidor gRPC permanece en nodo 2. La Saga descubre el líder del inventario usando
`SAGA_NODOS_URLS`; esa función no traslada automáticamente el endpoint gRPC a otra VM.

## Agente del nodo 1

Archivos: `compose.agente.yml`, `compose.metricas-reales.yml`, `compose.agente-broker.yml`.
Proyecto observado: `pf-agente-nodo1`. El archivo base recibido fija `NODE_ID: nodo1`.
No se debe presentar como configuración validada para nodo 5. Usa caché persistente propia
y requiere la contraseña del broker en el archivo privado que declara el perfil.

```bash
sudo docker compose -p pf-agente-nodo1 \
  -f taller2/compose.agente.yml -f taller2/compose.metricas-reales.yml \
  -f taller2/compose.agente-broker.yml ps
```

## Inventario Docker del nodo 1

Archivo: `compose.inventario-vm.yml`. Proyecto observado: `pf-inventario-nodo1`.
Usa bind mounts de los datos existentes y configuración privada creada por el preparador.
El montaje de nodos se conserva en `/app/coordinador/nodos.json`.

```bash
sudo docker compose --env-file .env --env-file config/docker-vm.local.env \
  -p pf-inventario-nodo1 -f taller2/compose.inventario-vm.yml ps
```

El preparador incluido acepta Redis 8.0.2. No contiene la actualización para Redis 8.0.5
del nodo 2. La migración restante y el arranque desde cero siguen pendientes de validar.

## Despliegue antiguo

El antiguo `docker-compose.yml`, Redis 7.4 y su perfil de inventario se archivaron en
`../archivo/despliegues_anteriores/`. Se preservaron como texto original para consulta.
No describen el despliegue actual con agentes actualizados y credenciales privadas.
El Dockerfile del broker sigue disponible, pero falta su Compose efectivo de nodo 4.
