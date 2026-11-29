# Evidencias de validación — Fase 10

## 1. Identificación

| Parámetro | Valor |
|---|---|
| Proyecto | ReciclaTÍA PB03 |
| Rama | feature/docker |
| Fecha | 29/11/2026 |
| Arquitectura local | linux/arm64 |
| Imagen base | python:3.13.2-slim |

## 2. Implementación

- Dockerfile con FastAPI, LangGraph y RAG.
- Reconstrucción de ChromaDB durante el build.
- Reutilización de embeddings existentes.
- Construcción sin credenciales de Gemini.
- Ejecución mediante un usuario sin privilegios.
- Puerto configurable mediante PORT.
- Un único worker de Uvicorn.
- PostgreSQL en un contenedor independiente.
- Comunicación mediante reciclatia-network.
- Secretos proporcionados durante la ejecución.

## 3. Mediciones

| Parámetro | Resultado |
|---|---:|
| Tamaño de imagen | 1,53 GB |
| Tamaño de contenido | 330 MB |
| Memoria de la API | 157,8 MiB |
| CPU de la API | 0,21 % |
| Memoria de PostgreSQL | 461,9 MiB |
| Tamaño del índice ChromaDB | 5,3 MB |

Las mediciones corresponden a una captura puntual en reposo. No representan el consumo máximo durante una consulta.

## 4. Incidencias resueltas

- Adaptación del formato de las variables de entorno para Docker.
- Sustitución del host local de PostgreSQL por el nombre del contenedor dentro de la red Docker.

No ha sido necesario modificar el código del backend.

## 5. Seguridad

- Archivos .env y .env.docker excluidos de Git.
- Archivo .env ausente del contenedor.
- Puerto local publicado exclusivamente en 127.0.0.1.
- Validación de diferencias sin errores.

## 6. Validación

- Construcción de la imagen: correcta.
- Reconstrucción de ChromaDB: correcta.
- Conexión con PostgreSQL: correcta.
- Health check: correcto.

La compatibilidad con Linux AMD64 y el consumo durante las consultas se verificarán en Render.