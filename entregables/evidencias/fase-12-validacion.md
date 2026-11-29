# Evidencias de validación — Fase 12

## 1. Identificación

- Proyecto: ReciclaTÍA PB03.
- Rama: docs/reciclatia.
- Fecha: 29/11/2026.
- Backend público: https://reciclatia-api.onrender.com

## 2. Escenarios de fallo

Las pruebas se han ejecutado contra una instancia local independiente,
sin modificar la configuración de producción.

Configuración temporal:

| Parámetro | Valor |
|---|---:|
| PORT | 8001 |
| RATE_LIMIT_PER_MINUTE | 4 |
| ASK_TIMEOUT_SECONDS | 0,001 |

### HTTP 401 — Autenticación

- Endpoint: POST /ask.
- Causa: ausencia de credencial.
- Resultado: 401 Unauthorized.
- Código: API_KEY_REQUIRED.
- Request ID: c0cb63eb-f6dd-4579-aaba-d1e083cf6d86.

El backend rechaza la petición sin ejecutar el asistente.

Actuación: proporcionar una credencial válida.

### HTTP 504 — Timeout

- Endpoint: POST /ask.
- Causa: presupuesto temporal deliberadamente reducido.
- Resultado: 504 Gateway Timeout.
- Código: AGENT_TIMEOUT.
- Request ID: d42d57e0-cf13-4a00-8fa5-ea3989311bcc.

El backend devuelve un error controlado al superar el presupuesto
de ejecución.

Actuación: revisar latencias y capacidad, evitando reintentos
automáticos sobre operaciones cuyo resultado sea incierto.

### HTTP 429 — Rate limiting

- Endpoint: GET /threads.
- Causa: agotamiento del límite HTTP.
- Resultado: 429 Too Many Requests.
- Código: RATE_LIMIT_EXCEEDED.
- Request ID: 53d16500-809d-415f-9bb8-a52092047300.
- Retry-After: 60 segundos.

Secuencia obtenida:

| Petición al historial | HTTP |
|---|---:|
| 1 | 200 |
| 2 | 200 |
| 3 | 200 |
| 4 | 429 |

La consulta autenticada anterior consumió una unidad del límite HTTP.

La prueba del rate limiting no ha requerido llamadas al LLM.

Actuación: respetar Retry-After y revisar los límites de consumo.

## 3. Persistencia

Se ha confirmado la conservación del historial de conversaciones
después de reiniciar el Web Service de Render.

Evidencias adicionales: fase-11-render.md.

## 4. Resultado

Los tres escenarios de fallo exigidos por el PB03 se han reproducido
satisfactoriamente.

La configuración de producción no ha sido modificada.