# ReciclaTÍA — PB03 MLOps

**¿No sabes dónde tirar algo?**

ReciclaTÍA es un asistente inteligente especializado en la gestión
de residuos domésticos y la localización de puntos limpios en Madrid.

El proyecto constituye la evolución de los anteriores Project Breaks
del programa AI Engineering, incorporando una arquitectura MLOps
con FastAPI, PostgreSQL, Docker y despliegue en Render.

## 1. Servicio desplegado

| Recurso | Dirección |
|---|---|
| API REST | https://reciclatia-api.onrender.com |
| Swagger | https://reciclatia-api.onrender.com/docs |
| Health check | https://reciclatia-api.onrender.com/health |
| OpenAPI | https://reciclatia-api.onrender.com/openapi.json |

Las operaciones protegidas requieren una API key válida o una sesión
autenticada con los permisos correspondientes.

La credencial de evaluación se facilita mediante un canal privado.

## 2. Funcionalidades

- Consultas sobre clasificación y gestión de residuos.
- Búsqueda documental mediante RAG.
- Orquestación multiagente mediante LangGraph.
- Identificación visual de residuos.
- Localización de puntos limpios.
- Consulta de horarios documentados.
- Representación de fuentes, mapas y limitaciones.
- Aprobación y rechazo de planes mediante HITL.
- Registro y autenticación de usuarios.
- Gestión de API keys y permisos.
- Historial persistente mediante PostgreSQL.
- Control de cuotas, concurrencia y tiempos de ejecución.
- Gestión estructurada de errores y observabilidad.

## 3. Arquitectura

```mermaid
flowchart TD
    U[Consumidor] --> F[Streamlit local]
    F --> C[Cliente HTTP]
    C <-->|HTTPS| A[FastAPI en Render]
    A --> S[Autenticación y autorización]
    A --> E[Servicios y control de ejecución]
    E --> G[LangGraph]
    E <--> P[(PostgreSQL gestionado)]
    G --> R[RAG y herramientas]
    G --> H[HITL y MemorySaver]
    R --> V[(ChromaDB)]
    R --> M[Gemini]
    G --> M
    R --> D[API municipal]
```

FastAPI, LangGraph, el corpus y ChromaDB se ejecutan dentro de
una única imagen Docker.

PostgreSQL conserva usuarios, credenciales, conversaciones y mensajes.

MemorySaver conserva el estado operativo de LangGraph durante la
vida del proceso. No sustituye a PostgreSQL y sus checkpoints se
pierden al reiniciar el backend.

Streamlit funciona exclusivamente como cliente HTTP, sin ejecutar
directamente el agente ni acceder a PostgreSQL.

## 4. Tecnologías

| Componente | Tecnología |
|---|---|
| Lenguaje | Python 3.13.2 |
| API REST | FastAPI |
| Servidor ASGI | Uvicorn |
| Contratos | Pydantic |
| Orquestación | LangGraph |
| Generación | Gemini 3.5 Flash-Lite |
| Embeddings | Gemini Embedding 2 |
| Base vectorial | ChromaDB |
| Persistencia | PostgreSQL, SQLModel y SQLAlchemy |
| Seguridad | bcrypt, API keys y sesiones |
| Cliente HTTP | httpx |
| Interfaz | Streamlit |
| Contenerización | Docker |
| Infraestructura cloud | Render |
| Pruebas | pytest |
| Metodología | Specification-Driven Development |

## 5. Instalación

Requisitos:

- Python 3.13.2.
- Git.
- Docker, únicamente para ejecutar el backend en local.
- Conexión a Internet.

```bash
git clone https://github.com/alex-bometon/pb03_equipo18.git
cd pb03_equipo18

python -m venv .venv
source .venv/bin/activate

python -m pip install -r requirements.txt
python -m pip check

cp .env.example .env
```

En Windows PowerShell, utilizar:

```powershell
.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
```

No sobrescribir un archivo .env que ya contenga configuración.

## 6. Utilizar el servicio desplegado

Para utilizar el backend público no es necesario instalar PostgreSQL,
reconstruir ChromaDB ni disponer de una clave personal de Gemini.

Configurar en .env:

```dotenv
API_BASE_URL=https://reciclatia-api.onrender.com
```

Ejecutar:

```bash
python -m streamlit run app.py
```

Abrir http://localhost:8501.

El consumidor puede acceder de forma anónima, crear una cuenta,
iniciar sesión o utilizar una API key original.

## 7. Ejecutar el backend en local

### 7.1. PostgreSQL

Crear un archivo .env.postgres:

```dotenv
POSTGRES_DB=reciclatia
POSTGRES_USER=reciclatia
POSTGRES_PASSWORD=SUSTITUIR_POR_CONTRASENA_SEGURA
```

Crear los recursos Docker si todavía no existen:

```bash
docker volume create reciclatia-postgres-data
docker network create reciclatia-network
```

Iniciar PostgreSQL:

```bash
docker run -d \
    --name reciclatia-postgres \
    --network reciclatia-network \
    --env-file .env.postgres \
    -p 127.0.0.1:5432:5432 \
    -v reciclatia-postgres-data:/var/lib/postgresql \
    postgres:18.7
```

Comprobar:

```bash
docker exec reciclatia-postgres \
    pg_isready -U reciclatia -d reciclatia
```

### 7.2. Variables de entorno

Configurar .env:

```dotenv
DATABASE_URL=postgresql://reciclatia:CONTRASENA@127.0.0.1:5432/reciclatia
GEMINI_API_KEY=
ADMIN_EMAIL=
ADMIN_PASSWORD=
API_KEY=
API_BASE_URL=http://localhost:8000
```

Sustituir los valores de ejemplo por credenciales válidas.

La contraseña administrativa debe tener al menos 12 caracteres,
no contener espacios y no superar 72 bytes.

Para generar una API key administrativa válida:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Conservar la clave original de forma privada.

Las credenciales administrativas deben ser coherentes con las
utilizadas para aprovisionar la base de datos existente.

Si la contraseña de PostgreSQL contiene caracteres reservados de
una URL, codificarlos adecuadamente en DATABASE_URL.

### 7.3. Reconstruir ChromaDB

```bash
python main.py rag index --yes
```

El repositorio contiene el corpus y los embeddings necesarios.

La opción --full vuelve a generar los embeddings mediante Gemini
y solo debe utilizarse cuando sea necesario actualizar el corpus
o el modelo de embeddings.

### 7.4. Iniciar FastAPI

```bash
python -m uvicorn api.main:app \
    --host 127.0.0.1 \
    --port 8000 \
    --workers 1 \
    --no-access-log
```

Comprobar:

```bash
curl -i http://localhost:8000/health
```

Swagger local: http://localhost:8000/docs

Las tablas necesarias se crean durante la inicialización del backend.

### 7.5. Iniciar Streamlit

En una terminal independiente:

```bash
API_BASE_URL=http://localhost:8000 \
    python -m streamlit run app.py
```

## 8. Ejecutar mediante Docker

Crear .env.docker a partir de la configuración local.

```bash
cp .env .env.docker
```

Modificar DATABASE_URL para utilizar el nombre del contenedor
PostgreSQL:

```dotenv
DATABASE_URL=postgresql://reciclatia:CONTRASENA@reciclatia-postgres:5432/reciclatia
PORT=8000
```

Los valores de .env.docker no deben incluir comillas envolventes
ni comentarios al final de las líneas.

Construir la imagen:

```bash
docker build -t reciclatia-api:local .
```

La construcción reconstruye ChromaDB a partir de los embeddings
versionados, sin requerir credenciales de Gemini.

Detener previamente Uvicorn local si está utilizando el puerto 8000.

Ejecutar:

```bash
docker run -d \
    --name reciclatia-api \
    --network reciclatia-network \
    --env-file .env.docker \
    -p 127.0.0.1:8000:8000 \
    reciclatia-api:local
```

Comprobar:

```bash
docker logs --tail 50 reciclatia-api

curl -i http://localhost:8000/health
```

Para detener y reanudar el servicio:

```bash
docker stop reciclatia-api
docker start reciclatia-api
```

## 9. Contrato HTTP

La API dispone de 29 operaciones documentadas mediante OpenAPI.

Principales endpoints:

| Método | Endpoint | Finalidad |
|---|---|---|
| GET | /health | Disponibilidad |
| POST | /ask | Consulta textual |
| POST | /ask/image | Consulta multimodal |
| POST | /approve | Resolución HITL |
| GET | /threads | Conversaciones autorizadas |
| GET | /threads/{thread_id}/messages | Historial |
| POST | /auth/register | Registro |
| POST | /auth/login | Autenticación |
| GET | /auth/api-key | Identificación de credencial |
| POST | /auth/logout | Cierre de sesión |
| GET | /api-keys | Claves del usuario |
| POST | /api-keys | Emisión de credenciales |

Existen operaciones adicionales para la gestión de cuentas,
credenciales, historial y administración.

### Ejemplo de consulta

POST /ask

Cabecera:

`X-API-Key: CREDENCIAL_AUTORIZADA`

Cuerpo:

```json
{
    "pregunta": "¿Dónde debo depositar las pilas usadas en Madrid?",
    "auto_aprobar": false
}
```

Si el resultado contiene pendiente_hitl=true, la propuesta puede
resolverse mediante POST /approve:

```json
{
    "thread_id": "UUID-DE-LA-CONVERSACION",
    "approval_id": "UUID-DE-LA-PROPUESTA",
    "aprobado": true
}
```

Los identificadores deben proceder de la respuesta real del backend.

### Códigos HTTP

| HTTP | Significado |
|---:|---|
| 200 | Operación correcta |
| 201 | Recurso creado |
| 204 | Operación sin contenido de respuesta |
| 400 | Solicitud incorrecta |
| 401 | Credencial ausente o inválida |
| 403 | Permisos insuficientes |
| 404 | Recurso no encontrado |
| 409 | Conflicto de estado |
| 413 | Imagen por encima de los límites |
| 415 | Formato no admitido |
| 422 | Error de validación |
| 429 | Límite de peticiones alcanzado |
| 500 | Error interno |
| 503 | Servicio no disponible |
| 504 | Tiempo de ejecución superado |

Los contratos completos están disponibles en Swagger y en
[specs/12-contratos-http.md](specs/12-contratos-http.md).

## 10. Modalidades de acceso y límites

| Característica | Free | User |
|---|---:|---:|
| Consultas por minuto | 2 | 5 |
| Consultas por hora | 10 | 20 |
| Consultas por día | 30 | 45 |
| Consultas textuales | Sí | Sí |
| Consultas multimodales | No | Sí |
| Historial persistente | Con cuenta | Sí |

Las cuotas comerciales se aplican a las consultas admitidas según
las reglas del backend.

Además, existe un límite general de 30 peticiones HTTP por minuto
para las identidades autenticadas.

Parámetros principales:

- Longitud máxima de una consulta: 500 caracteres.
- Máximo de turnos por conversación: 6.
- Workers del asistente: 1.
- Timeout del asistente: 60 segundos.
- Timeout de generación de Gemini: 45 segundos.
- Timeout HTTP del cliente para el asistente: 90 segundos.
- Timeout HTTP ordinario del cliente: 10 segundos.

## 11. Pruebas y validación

La regresión registrada al cierre de la fase 09 ha superado:

`2437 passed in 20.06s`

Para ejecutar las pruebas relacionales es necesario configurar una
base de datos de pruebas independiente.

Consultar las instrucciones en
[operaciones de despliegue](docs/operaciones-despliegue.md).

```bash
python -m pytest tests/ -q --tb=short -ra --durations=10
```

Las pruebas automatizadas ordinarias no requieren consumir cuota
de Gemini.

Se han validado:

- Ejecución local y mediante Docker.
- Despliegue público mediante HTTPS.
- Conexión con PostgreSQL gestionado.
- Consumo de la API remota desde Streamlit.
- Conservación del historial después de reiniciar el Web Service.
- Escenarios de fallo HTTP 401, 429 y 504.

Las evidencias están disponibles en
[entregables/evidencias](entregables/evidencias/).

## 12. Seguridad

- Las API keys se almacenan mediante hash.
- Las contraseñas se protegen mediante bcrypt.
- Las credenciales originales no pueden recuperarse del almacenamiento.
- Los permisos se comprueban en el backend.
- Los secretos no se incorporan a Git ni a la imagen Docker.
- Los errores públicos incluyen un identificador de petición.
- Los registros técnicos no deben contener secretos.
- No se reintentan automáticamente operaciones de resultado incierto.

## 13. Estructura del proyecto

```text
pb03_equipo18/
├── api/                 # API REST, seguridad y servicios
├── src/                 # RAG, agentes y persistencia
├── data/raw/            # Corpus documental
├── output/              # Artefactos e índice vectorial
├── assets/              # Imágenes de ejemplo
├── tests/               # Pruebas automatizadas
├── specs/               # Especificaciones técnicas
├── docs/                # Documentación operativa
├── entregables/         # Informe y evidencias
├── app.py               # Interfaz Streamlit
├── api_client.py        # Cliente HTTP
├── main.py              # CLI
├── config.py            # Configuración del núcleo
├── Dockerfile
├── .dockerignore
├── .env.example
└── requirements.txt
```

## 14. Limitaciones

ReciclaTÍA trabaja con información municipal de Madrid ciudad.

No garantiza la disponibilidad real de las instalaciones, no calcula
rutas de desplazamiento y no ejecuta actuaciones municipales.

La ubicación se proporciona voluntariamente mediante coordenadas.

Las imágenes pueden contener información ambigua y deben contrastarse
con evidencia documental.

La aprobación de un plan no desencadena actuaciones externas.

La infraestructura gratuita de Render está sujeta a restricciones
de capacidad, inactividad y duración de PostgreSQL.

El servicio utiliza un único proceso debido a que los checkpoints,
las sesiones y los controles de admisión se mantienen en memoria.

## 15. Documentación

- [Manual de uso](docs/manual_uso.md).
- [Operaciones de despliegue](docs/operaciones-despliegue.md).
- [Plan de trabajo](docs/plan-trabajo-pb03.md).
- [Plan de pruebas](docs/plan-pruebas.md).
- [Flujo de desarrollo](docs/flujo-desarrollo.md).
- [Especificaciones técnicas](specs/00-producto.md).
- [Datos y fuentes](specs/09-datos-y-fuentes.md).
- [Informe de decisiones](entregables/informe_decisiones.md).

Proyecto desarrollado individualmente con fines académicos.