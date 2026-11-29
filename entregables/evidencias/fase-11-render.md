# Evidencias de validación — Fase 11

## 1. Identificación

| Parámetro | Valor |
|---|---|
| Proyecto | ReciclaTÍA PB03 |
| Fase | 11 — Despliegue en Render |
| Rama desplegada | main |
| Commit de referencia | 7a5371b |
| Fecha | 29/11/2026 |
| Backend | https://reciclatia-api.onrender.com |
| Swagger | https://reciclatia-api.onrender.com/docs |
| Health | https://reciclatia-api.onrender.com/health |

## 2. Infraestructura

- Render Web Service mediante Docker.
- PostgreSQL gestionado por Render.
- FastAPI, LangGraph y RAG en un único contenedor.
- Índice ChromaDB reconstruido durante el build.
- Un proceso Uvicorn y un worker del asistente.
- Puerto proporcionado por Render: 10000.
- Streamlit ejecutado localmente como cliente HTTP.
- Comunicación mediante HTTPS.
- Credenciales configuradas mediante variables de entorno.

## 3. Arranque

El servicio ha completado satisfactoriamente su inicialización.

Registro obtenido:

```text
INFO: Started server process [1]
INFO: Waiting for application startup.
INFO: Application startup complete.
INFO: Uvicorn running on http://0.0.0.0:10000
```

Render ha confirmado la disponibilidad del servicio.

## 4. Validación HTTP pública

### Health check

GET /health

HTTP 200

```json
{"status":"ok","storage":"postgres"}
```

### Solicitud sin autenticación

POST /ask

HTTP 401

```json
{
    "code": "API_KEY_REQUIRED",
    "message": "Se requiere una API key.",
    "request_id": "7934c83f-503d-47d4-83a5-732ad182f251"
}
```

Cabecera obtenida:

`WWW-Authenticate: APIKey, Bearer`

## 5. Validación de Streamlit

La interfaz se ha conectado al backend público mediante API_BASE_URL, sin modificar su código fuente.

Se ha comprobado la ejecución de consultas y la recuperación del historial persistente desde PostgreSQL.

## 6. Persistencia tras reinicio

Procedimiento:

1. Ejecutar una consulta mediante el backend desplegado.
2. Consultar el historial persistente desde Streamlit.
3. Reiniciar el Web Service desde Render.
4. Esperar a que el servicio vuelva a estar disponible.
5. Consultar nuevamente el historial.

Resultado: los mensajes anteriores al reinicio permanecen accesibles.

La persistencia relacional es independiente del ciclo de vida del proceso de FastAPI.

## 7. Limitaciones

- Los checkpoints de LangGraph permanecen en memoria.
- Las sesiones y los contadores no son persistentes.
- Los planes gratuitos están sujetos a límites de capacidad, disponibilidad y duración.
- El health check no garantiza la disponibilidad de los proveedores externos.

## 8. Resultado

El backend se encuentra desplegado mediante HTTPS y conectado a PostgreSQL gestionado.

La interfaz Streamlit consume la API pública y se ha confirmado la conservación de mensajes después del reinicio del servicio.
