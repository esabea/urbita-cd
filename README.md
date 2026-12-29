# Urbita CD

Orquestación manual de despliegues en Contabo. CI construye y publica; CD consume imágenes GHCR por digest, sin reconstrucción. No existe entorno de desarrollo desplegado.

## Piloto: urbita-finance (producción)

El workflow Validate Finance production release valida una etiqueta build/production/RUN_ID-ATTEMPT y su ejecución CI exitosa en main. Requiere CD_FINANCE_READ_TOKEN con Contents y Actions de lectura en urbita-finance. No conecta a la VPS ni modifica servicios.

## Contrato existente (pendiente de confirmar en VPS)

- Directorio: /opt/urbita-finance/production
- Proyecto Compose: urbita-finance-production
- Servicios coordinados: finance e importer; ambos usan el mismo digest.
- Migraciones: Alembic con secrets/migration.env. No downgrade automático.
- El workflow antiguo prepara archivos en producción por SSH; retirar esa responsabilidad solo después de validar CD.

## Antes de habilitar despliegue

Inspeccionar configuración real sin mostrar secretos, verificar host key SSH y permisos GHCR, conservar imagen anterior (no ejecutar prune), comprobar compatibilidad de esquema y backup, y validar salud de finance e importer. Dry-run por defecto. Despliegue real requiere autorización explícita.
