# Evidencias de validación — Fase 08

## 1. Identificación

| Parámetro | Valor |
|---|---|
| Proyecto | ReciclaTÍA PB03 |
| Fase | 08 — Integración de servicios y endpoints |
| Rama | feature/api-agent |
| Fecha | 29/11/2026 |
| Framework de pruebas | pytest |

## 2. Componentes implementados

- Integración de FastAPI con el núcleo multiagente.
- Coordinación de consultas textuales y multimodales.
- Filtrado previo a la ejecución del agente.
- Identificación visual dentro del presupuesto temporal.
- Aprobación manual y automática mediante HITL.
- Autorización final y persistencia transaccional de mensajes.
- Consulta del historial autorizado.
- Registro, autenticación y gestión de sesiones.
- Emisión y consulta de API keys.
- Administración de usuarios y credenciales.
- Registro autorizado de last_used_at.
- Health check de PostgreSQL, ChromaDB y configuración.
- Gestión del ciclo de vida del backend.
- Documentación de contratos y seguridad mediante OpenAPI.

## 3. Operaciones HTTP

| Categoría | Operaciones |
|---|---:|
| Asistente | 3 |
| Historial | 6 |
| Autenticación y cuenta | 5 |
| Gestión de API keys | 4 |
| Administración | 9 |
| Health check | 1 |
| Total | 28 |

## 4. Regresión completa

Comando ejecutado:

`python -m pytest tests/ -q --tb=short -ra --durations=10`

Resultado:

`2121 passed in 16.44s`

La regresión completa ha finalizado satisfactoriamente.

## 5. Evolución de las pruebas

| Fase | Pruebas superadas |
|---|---:|
| 05 — Adaptación del núcleo | 1680 |
| 07 — Robustez y observabilidad | 1882 |
| 08 — Integración HTTP | 2121 |

Se han incorporado 239 pruebas netas respecto al cierre de la fase 07.

## 6. Validación manual

Se ha comprobado el funcionamiento de GET /health con PostgreSQL y ChromaDB disponibles.

Respuesta obtenida:

`{"status":"ok","storage":"postgres"}`

La validación automatizada de OpenAPI forma parte de la regresión completa.

## 7. Limitaciones identificadas

- Los checkpoints, sesiones y contadores se mantienen en memoria.
- La persistencia relacional no permite reconstruir automáticamente los checkpoints.
- El timeout HTTP no garantiza la interrupción inmediata de una ejecución activa.
- La comprobación local de ChromaDB no dispone de un timeout estricto independiente.
- Algunos grupos de errores documentados en OpenAPI incluyen códigos no aplicables a todas las operaciones del grupo.
- La disponibilidad de Gemini y ArcGIS no queda garantizada por el health check.

## 8. Resultado

La validación automatizada de la fase 08 se considera superada.

La integración de Streamlit como cliente HTTP se realizará durante la fase 09, conservando la separación entre interfaz, backend y núcleo multiagente.