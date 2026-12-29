# Urbita CD

Orquestación manual de despliegues en Contabo. CI construye y publica; CD consume imágenes GHCR por digest, sin reconstrucción.

## Piloto

Solo urbita-api en desarrollo. Producción deshabilitada. El primer workflow valida una referencia de imagen registrada por CI; no conecta a la VPS ni modifica servicios.

## Pendiente antes de habilitar despliegue

Confirmar proyecto y rutas Compose, servicio exacto, credenciales GHCR y SSH con host key verificada, health check, política de migraciones y recuperación de base de datos. No ejecutar rollback de esquema automáticamente.
