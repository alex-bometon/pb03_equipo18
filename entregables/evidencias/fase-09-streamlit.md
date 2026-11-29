# Evidencias de validación — Fase 09

## 1. Identificación

| Parámetro | Valor |
|---|---|
| Proyecto | ReciclaTÍA PB03 |
| Fase | 09 — Streamlit como cliente HTTP |
| Rama | feature/streamlit-http |
| Fecha | 29/11/2026 |
| Python | 3.13.2 |
| Framework de pruebas | pytest |
| Commit de implementación | 5ebd3d1 |

## 2. Componentes implementados

- Cliente HTTP síncrono mediante httpx.
- Configuración del backend mediante API_BASE_URL.
- Reutilización de los contratos públicos de FastAPI.
- Gestión aislada del estado de sesión de Streamlit.
- Acceso anónimo mediante API key Free.
- Registro y autenticación de consumidores.
- Identificación de API keys originales.
- Emisión y selección de credenciales autorizadas.
- Consultas textuales y multimodales.
- Envío voluntario de coordenadas.
- Representación de fuentes, mapas y limitaciones.
- Aprobación, rechazo y reformulación mediante HITL.
- Consulta autorizada del historial persistente.
- Gestión de errores HTTP y resultados inciertos.
- Prevención de peticiones duplicadas durante reruns.
- Eliminación de las dependencias operativas directas del backend.

## 3. Arquitectura resultante

```mermaid
flowchart LR
    U[Consumidor] --> S[Streamlit]
    S --> C[Cliente HTTP]
    C <-->|HTTP o HTTPS| A[FastAPI]
    A --> G[LangGraph]
    A --> P[PostgreSQL]
    G --> R[RAG y herramientas]
    R --> V[ChromaDB]
    G --> L[Gemini]
```

Streamlit no ejecuta directamente el núcleo multiagente ni realiza
operaciones sobre PostgreSQL.

La interfaz representa los resultados confirmados mediante los
contratos HTTP del backend.

## 4. Operaciones HTTP

Durante esta fase se ha incorporado GET /auth/api-key para identificar
las credenciales originales introducidas por el consumidor.

| Categoría | Operaciones |
|---|---:|
| Asistente | 3 |
| Historial | 6 |
| Autenticación y cuenta | 6 |
| Gestión de API keys | 4 |
| Administración | 9 |
| Health check | 1 |
| Total | 29 |

## 5. Validación automatizada

Archivos principales:

- tests/test_api_client.py
- tests/test_app_session.py
- tests/test_api_main.py
- tests/test_api_auth_service.py

Las pruebas verifican los contratos HTTP, la autenticación, las
cabeceras, los timeouts, el estado de sesión, las restricciones de
acceso, HITL, el historial y el tratamiento de errores.

Se han incorporado comprobaciones de aislamiento mediante subprocesos
y una prueba de arranque de Streamlit mediante AppTest.

### Regresión completa

Comando:

`python -m pytest tests/ -q --tb=short -ra --durations=10`

Resultado:

`2437 passed in 20.06s`

La regresión completa ha finalizado satisfactoriamente.

### Evolución de las pruebas

| Fase | Pruebas superadas |
|---|---:|
| 02 — Persistencia | 424 |
| 03 — Contratos HTTP | 1276 |
| 04 — Autenticación | 1680 |
| 05 — Adaptación del núcleo | 1680 |
| 07 — Robustez y observabilidad | 1882 |
| 08 — Integración HTTP | 2121 |
| 09 — Streamlit | 2437 |

Se han incorporado 316 pruebas netas respecto al cierre de la fase 08.

## 6. Validación manual

Entorno de ejecución:

| Componente | Dirección |
|---|---|
| FastAPI | http://localhost:8000 |
| Swagger | http://localhost:8000/docs |
| Streamlit | http://localhost:8501 |
| PostgreSQL | localhost:5432 |

### Recorridos confirmados

| Comprobación | Resultado comunicado |
|---|---|
| Arranque de PostgreSQL, FastAPI y Streamlit | Correcto |
| Acceso Free anónimo | Correcto |
| Consultas textuales | Correcto |
| Rechazo y reformulación | Correcto |
| Aprobación y finalización | Correcto |
| Nueva conversación | Correcto |
| Registro e inicio de sesión | Correcto |
| Emisión y selección de claves | Correcto |
| Historial persistente | Correcto |
| Consultas multimodales User | Correcto |
| Aislamiento entre credenciales | Correcto |
| Consultas geográficas | Correcto |
| Representación de fuentes y mapas | Correcto |
| Ubicación voluntaria | Correcto |
| Filtrado previo a LangGraph | Correcto |

### Seguridad y recuperación

Pendiente de registrar la confirmación de las comprobaciones manuales
de desactivación de credenciales, cambio de contraseña, acceso mediante
clave original e indisponibilidad temporal del backend.

## 7. Limitaciones identificadas

- El estado de Streamlit permanece asociado a su sesión.
- Las sesiones de autenticación y los checkpoints del backend son
  volátiles.
- PostgreSQL conserva el historial, pero no reconstruye checkpoints.
- Una operación HTTP sin respuesta confirmada puede haber modificado
  el estado remoto.
- No se realizan reintentos automáticos de operaciones inciertas.
- El health check no garantiza la disponibilidad de todos los
  proveedores externos.
- La interfaz no incorpora un panel administrativo completo.
- No se realiza geolocalización automática.
- La representación geográfica no calcula rutas.
- La validación mediante Docker y Render corresponde a fases
  posteriores.

## 8. Resultado

La migración de Streamlit a cliente HTTP está implementada.

Los recorridos funcionales principales se han comprobado
satisfactoriamente contra el backend local.

El cierre definitivo queda condicionado al registro de la regresión
completa, las comprobaciones pendientes de seguridad y la integración
en develop.
