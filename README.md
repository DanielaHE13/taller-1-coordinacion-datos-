# Sistema de Gestión Distribuida de Recursos de Borde

Entrega parcial organizada a partir del ZIP de la rama `entrega-final` del 2 de diciembre de 2026.
Hay una sola copia activa de cada componente. Las copias completas de `entrega_por_nodo` se integraron;
las variantes diferentes y los documentos anteriores se conservan en `archivo/`.

## Qué revisar primero

- [Estado real y pendientes](docs/ESTADO_ENTREGA.md).
- [Despliegues disponibles y límites](taller2/README.md).
- [Índice de evidencias](evidencias/README.md).
- [Decisiones de organización y procedencia](docs/ORGANIZACION.md).
- [Informe requerido](informe/README.md).

## Estructura

```text
agentes/                 cliente HTTP del inventario
coordinador/             elección, bitácora, reconciliación y acceso a Redis
config/                  configuración pública de capacidades y temporizadores
taller2/coordinador/     coordinador gRPC, arranque de Saga y consumidor metrics
taller2/productor/       agente con métricas reales, caché y publicación al broker
taller2/saga/            reservas, Saga y comprobación de replicación
taller2/config/          contrato gRPC y esquema JSON
taller2/compose*.yml     perfiles conservados del despliegue parcial
scripts/                operación y captura del inventario
pruebas/                verificaciones y experimentos
evidencias/             resultados, capturas históricas e incidencias
docs/                   estado, organización, procedencia y guía existente
informe/                instrucciones; aún no contiene el PDF requerido
archivo/                variantes originales y despliegue antiguo, solo referencia
PF_*.py                 herramientas y pruebas existentes; rutas conservadas
```

Se conservaron las rutas del código, Dockerfiles y herramientas PF para evitar romper imports y
referencias de los perfiles. `agentes/cliente.py` es el cliente del inventario;
el agente de métricas se ejecuta con `productor.ejecutar_metricas` dentro de su imagen Docker.

## Versiones seleccionadas

- Coordinador, Saga con descubrimiento de líder y consumidor: repositorio principal.
- Agente con CPU/memoria reales y caché: exportación `nodo1_agente`.
- Perfil Docker del inventario: exportación `nodo1_inventario`; código del motor principal,
  que conserva compatibilidad y permite configurar destinos de Redis.
- Evidencias iguales: una copia, con todos los orígenes registrados en el manifiesto.

Esta consolidación no equivale a una validación completa del sistema en las cinco VMs.
Los perfiles de agente incluidos corresponden a `nodo1`; no se recibió la exportación del nodo 5.

## Pruebas locales

Desde la raíz, con Python 3:

```bash
python3 -m unittest discover -s pruebas -v
python3 -m unittest discover -s pruebas/proyecto_final/broker -p 'test_*.py' -v
python3 -m unittest discover -s pruebas/proyecto_final/saga -p 'test_*.py' -v
```

Las pruebas locales usan simulaciones o dobles para partes de Redis y del broker. Los resultados
de las VMs se revisan por separado en `evidencias/`; no se sustituyen por estos tests.

## Configuración privada

Las credenciales, configuraciones locales, bases y respaldos no forman parte de esta entrega.
Para trabajar sobre las VMs existentes, conservar sus archivos locales y volúmenes.
No ejecutar los preparadores ni sustituir carpetas de producción únicamente por reorganizar Git.

## Dependencias

Inventario: biblioteca estándar de Python. Imágenes gRPC: `grpcio==1.85.3` y
`grpcio-tools==1.85.3`. Mensajería: `pika==1.5.0`. El perfil Redis recibido usa 8.0.2;
el nodo 2 fue reportado con 8.0.5 y su perfil actualizado no está en este ZIP.
Broker: imagen `rabbitmq:3.13-management`; no se recibió su Compose efectivo del nodo 4.
