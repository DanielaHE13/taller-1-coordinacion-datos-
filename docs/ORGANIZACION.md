# Decisiones de organización

Se revisaron 298 archivos, incluidos dos árboles casi completos del nodo 1 dentro de
`entrega_por_nodo`. Se eliminó esa anidación en la copia organizada, no en las VMs ni en GitHub.
Cada archivo original tiene destino y SHA256 en `procedencia/mapa_archivos.json`.

## Selección del código activo

| Área | Fuente elegida | Motivo |
|---|---|---|
| Inventario y RedisBackend | Repositorio principal | Conserva configuración de rutas y host Redis, compatible con el perfil Docker. |
| Saga e inventario.py de Saga | Repositorio principal | Contiene descubrimiento del líder y réplica; la copia de agente era anterior. |
| Agente, Dockerfile y caché | Exportación nodo1_agente | Contiene métricas reales, publicación y persistencia; la raíz tenía valores fijos. |
| Compose de agente | Exportación nodo1_agente | Única configuración efectiva recibida de ese rol; corresponde a nodo1. |
| Docker del inventario | Exportación nodo1_inventario | Único perfil VM recibido; conserva el montaje corregido de nodos.json. |
| Iniciar inventario | Repositorio principal | Registra el ID indicado, sin fijar todos los logs como nodo1. |
| Preparador del inventario | Repositorio principal | Conserva el destino corregido, aunque solo acepta Redis 8.0.2. |

Se conservaron las variantes diferentes en `archivo/`, como archivos originales de consulta.
Los archivos de programa activos se copiaron sin reescribir sus algoritmos. Cambiaron la selección
de versiones, documentación, ubicación de evidencias y exclusiones de Git.

## Evidencias

Se guardó una copia de cada evidencia no vacía con contenido idéntico y se registraron todos sus
orígenes. Los archivos vacíos se conservaron por separado porque representan intentos diferentes.
Los README históricos se archivaron para que sus requisitos antiguos no se confundan con los del final.

## Revisión de configuración

No se recibieron archivos .env, claves privadas ni bases de ejecución como archivos independientes.
Se revisaron los textos y las 11 capturas únicas para localizar credenciales evidentes. El script
`scripts/preparar_inventario.sh` fue omitido por el exportador del nodo 1 por un falso positivo:
usa variables y solicita credenciales, sin valores reales incrustados; se conservó la versión principal.
La revisión no constituye una auditoría de seguridad completa ni del historial Git.

## Uso de la copia organizada

Revisar y publicar en una rama nueva. No extraer sobre las carpetas activas de las VMs:
allí existen credenciales, datos persistentes y montajes que no están en el ZIP.
Para aplicar a Git de forma controlada puede usarse el parche entregado con esta revisión.
