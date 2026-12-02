# Inventario y Redis por VM

Este perfil conserva la bitácora en `datos/nodoN` y los RDB/AOF en
`datos/redis` mediante bind mounts. El proceso usa el UID/GID del dueño
del repositorio. Usa la red del host Linux para mantener las IP Tailscale
y los puertos 5000/6379 del despliegue existente.

Archivos locales excluidos de Git:
- `.env`: TALLER_TOKEN y REDIS_PASSWORD existentes.
- `config/redis.local.conf`: configuración nativa existente; contiene credenciales.
- `config/redis.docker.local.conf`: copia privada con `dir /data`.
- `config/docker-vm.local.env`: ruta de la VM, UID/GID e identificador.

Preparar con `python3 PF_preparar_inventario_docker.py` desde el repositorio
del inventario; no usar la copia de trabajo del agente. No ejecutar como root.
El preparador no cambia procesos ni datos persistentes.

Para construir, desde la raíz (sustituir N por el nodo):

```sh
sudo docker compose --env-file .env --env-file config/docker-vm.local.env \
  -p pf-inventario-nodoN -f taller2/compose.inventario-vm.yml build
```

## Cambio desde la ejecución nativa

Antes del cambio, verificar convergencia, elegir una réplica y conservar
el hash de inventario y bitácora. Preparar las imágenes con los servicios
nativos todavía activos. Después detener SOLO el proceso de inventario
de ese nodo, detener Redis con `SHUTDOWN SAVE` y comprobar que los puertos
5000/6379 estén libres. Con ambos procesos detenidos, guardar una copia
privada completa de `datos`, `.env`, `config` y `coordinador/nodos.json`.
No copiar solo el archivo AOF base: el directorio multipartes contiene
manifiesto, base e incrementales y debe preservarse completo.

Con la copia en frío terminada:

```sh
sudo docker compose --env-file .env --env-file config/docker-vm.local.env \
  -p pf-inventario-nodoN -f taller2/compose.inventario-vm.yml \
  up -d --no-build --pull never --wait --wait-timeout 90
```

Verificar el ID, la bitácora, el inventario y la convergencia de los tres
nodos. Hacer el cambio de un solo nodo cada vez.

## Reversión al arranque nativo

Detener el proyecto de inventario con `docker compose ... stop` y comprobar
que los puertos estén libres. Redis 8.0.2 y ambos modos usan los mismos
archivos; arrancar `redis-server config/redis.local.conf` y después
`python3 -u coordinador/nodo.py N --inventario` con el entorno existente.
No restaurar una copia antigua sobre los datos actuales salvo diagnóstico
explícito: podría descartar operaciones posteriores. No ejecutar simultáneamente
las dos modalidades sobre el mismo directorio ni inicializar recursos.

Los agentes y el coordinador gRPC pertenecen a proyectos Compose separados.
Este perfil no los inicia ni los detiene. No depende de servicios systemd
Redis del sistema: mantenerlos desactivados cuando ocupen el mismo puerto.
