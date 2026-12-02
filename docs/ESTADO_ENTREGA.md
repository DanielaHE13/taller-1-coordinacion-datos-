# Estado de la entrega parcial

## Lo incluido en el ZIP revisado

Repositorio principal con coordinador gRPC, Saga y consumidor; dos exportaciones del nodo 1
(agente e inventario). Código actualizado del agente, perfiles de nodo 1, contrato `.proto`,
esquema JSON, pruebas locales y registros de varios experimentos. Las 11 capturas únicas
recibidas son históricas de conectividad y SSH del Taller 1.

## Evidencias efectivamente presentes

- Saga exitosa, compensación simulada y secuencia del servidor.
- Consumo de métricas de agentes, arranque del consumidor y reintentos del broker.
- Experimento de Lamport y estados locales durante la partición en nodos 1 y 2.
- Lecturas de Redis durante pruebas, una captura previa a migración y diagnóstico local del nodo 2.
- JSON de latencia de nodo 1: 30/30 correctas; media 21,735 ms y p95 28,364 ms.
- Evidencias históricas E3/E4/E5 del Taller 1.

Los intentos fallidos y JSON vacíos se conservan separados en `evidencias/incidencias/`.
No deben citarse como resultados aprobados.

## Archivos que faltan reunir

- Exportaciones actuales de nodos 3, 4 y 5; Compose efectivo del broker.
- Capturas del proyecto final guardadas en Windows, distintas de las imágenes antiguas del Taller 1.
- JSON de latencia del nodo 5 y registros completos de recuperación de su caché.
- Script de partición temporal con reversión automática usado en nodo 3 y sus logs de reversión.
- Capturas finales de convergencia posteriores a las pruebas y a la migración Docker.
- Informe PDF, bitácoras personales y presentación.

## Limitaciones técnicas pendientes

El despliegue es parcial e híbrido. El perfil Docker recibido del inventario usa Redis 8.0.2;
el preparador actualizado para Redis 8.0.5 no está en el archivo recibido. La causa de los
timeouts del nodo 2 no está identificada; el monitor recibido es local y no descarta fallos remotos.
No se demostró el traslado automático del endpoint gRPC. La notificación de Saga fue consumida
con un programa de prueba. El flujo operativo de `failover`, la recepción/ejecución automática
de asignaciones por agentes y el reporte real de ancho de banda requieren comprobación adicional.
Lamport se verifica en lote cerrado y se ordena por ventanas; no garantiza orden global con eventos tardíos.

La organización de carpetas no convierte estas tareas en implementadas ni acredita un despliegue
desde cero en las cinco VMs. Presentar por separado lo implementado, lo probado y lo pendiente.
