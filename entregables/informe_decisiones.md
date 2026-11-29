# ReciclaTIA — Informe de decisiones técnicas

## Qué he construido

ReciclaTIA combina un RAG sobre documentación municipal de residuos de Madrid con un sistema multiagente LangGraph. El RAG ya dispone de preparación de corpus, embeddings, búsqueda semántica y estructurada, generación fundamentada y abstención. La capa del agente aporta enrutamiento entre especialidades, herramientas controladas, continuidad por hilo y una revisión humana antes de cerrar cada plan.

He mantenido tres capas separadas: **conocimiento** (`src/rag.py` y módulos asociados), **orquestación** (`src/agent.py`, grafo y nodos) y **presentación** (`main.py` y `app.py`). Así la interfaz web no necesita conocer las reglas internas del agente y la CLI sigue sirviendo para depurar sin abrir el navegador.

## Diseño del grafo

```mermaid
flowchart TD
    I[Petición] --> S[Supervisor]
    S --> R[Especialista de residuos]
    S --> P[Especialista de puntos]
    R --> S
    P --> S
    S --> Y[Síntesis]
    Y --> S
    S --> H{{Pausa HITL}}
    H --> A[aplicar: registrar decisión]
```

El supervisor no obliga a pasar por ambos especialistas. La ruta depende de si hay que clasificar un residuo, consultar instalaciones o combinar ambas cosas. En casos sencillos evito llamadas adicionales cuando los datos necesarios ya están disponibles. En consultas compuestas, la síntesis no debería cerrarse sin atender las dos responsabilidades requeridas.

El grafo utiliza `MemorySaver` y un `thread_id` distinto para cada conversación. Es una memoria de ejecución, no una persistencia permanente en disco.

## Herramientas

| Tool | Decisión de diseño |
|---|---|
| `consultar_rag` | Mantener el RAG independiente y no duplicar embeddings, retrieval o generación dentro de LangGraph |
| `buscar_puntos_limpios_cercanos` | Utilizar datos municipales con fallback local identificado, sin confundir proximidad con ruta o apertura |
| `hora_actual` | Proporcionar una hora explícita de Madrid para comprobaciones horarias documentales |
| `describir_imagen` | Separar la percepción visual de la clasificación del residuo, que necesita evidencia del RAG |

Las herramientas se ejecutan a través de una allowlist. Además de verificar qué herramientas existen, limito qué especialista puede utilizar cada una y el número de llamadas permitido. La traza muestra qué camino se ha seguido y qué fuente ha respondido, sin incorporar credenciales.

## Qué aporta la síntesis

Además de redactar con Gemini cuando hace falta, el agente dispone de rutas deterministas. `agent_schedule.py` interpreta horarios publicados y `agent_resultado.py` integra clasificación, ubicación, modalidad y distancia cuando la evidencia es suficiente. Para preguntas sencillas puede reutilizar directamente una respuesta documentada del RAG sin introducir otra generación innecesaria.

No uso la hora actual para asegurar que un punto esté abierto. Tampoco recomiendo una instalación para un residuo solo porque esté cerca: la compatibilidad del destino necesita apoyo documental.

## HITL

El grafo se interrumpe **antes de `aplicar`**. El usuario ve el plan y decide. Con una aprobación, el sistema registra la decisión y cierra el hilo; con un rechazo, retira el plan y admite una nueva petición dentro de la misma conversación.

El nombre `aplicar` puede llevar a confusión. En esta implementación **no se ejecutan acciones externas tras aprobar**. La etapa existe para cerrar el flujo bajo decisión humana, no para enviar datos al Ayuntamiento ni realizar reservas.

### Cómo demostrar las dos ramas

Para la aceptación, ejecuto una consulta, reviso el plan y pulso **Aprobar**. Compruebo en el estado que `pendiente_hitl` pasa a falso y `done` a verdadero.

Para el rechazo, abro un hilo diferente, solicito un plan, pulso **Rechazar** y reformulo la consulta. Verifico que el plan anterior no se reutiliza como evidencia y que `done` continúa siendo falso hasta una aprobación posterior.

Son **pasos de demostración**. No se adjuntan en este documento salidas de ejecución o capturas que no hayan sido generadas realmente.

## Tres problemas que han condicionado el diseño

**1. Resultados semánticos de modalidad incorrecta.** Una búsqueda vectorial puede devolver puntos móviles cuando se pide un punto fijo de un distrito concreto. Para evitarlo, el retrieval utiliza filtros conservadores por metadatos y valida modalidad y distrito.

**2. Resúmenes que no representan el conjunto completo.** Las consultas sobre tipos de residuos podían tratar los pocos chunks recuperados como si fuesen el catálogo entero. La vía estructurada consulta relaciones y destinos del CSV de origen antes de resumirlos.

**3. Horarios y respuestas del LLM sin contexto suficiente.** La generación puede mezclar paradas o entregar citas inválidas. La solución combina identificación de la parada, validación de citas y comprobaciones horarias deterministas que nunca se equiparan a apertura física.

Estos son casos técnicos tratados por el diseño y recogidos en las pruebas de regresión. Una afirmación sobre su frecuencia o su resultado cuantitativo requiere adjuntar las ejecuciones efectivas, no extrapolar desde el diseño.

## Cómo reviso el resultado

```bash
python -m py_compile app.py
python -m pytest tests/ -q --tb=short
python main.py rag ask "¿Dónde tiro una botella de plástico?"
python main.py agente demo "¿Dónde van las pilas?"
python -m streamlit run app.py
```

![Consulta botella](img/botella_plastico.png)

En cuanto a la consulta sobre **dónde van las pilas**:

![Pilas](img/pilas.png)

Y una vez aprobado...

![Pilas plan aprobado](img/pilas_aprobado.png)

También compruebo una consulta fuera de dominio, otra que necesita los dos especialistas, una imagen y una búsqueda geográfica con coordenadas. Las pruebas automatizadas del agente, las tools y los horarios están documentadas en `specs/08-pruebas-y-validacion.md`.

No declaro resultados de tests ni ejemplos de Gemini como superados sin disponer de su salida. El corpus y el modelo tienen dependencias externas que pueden variar de una ejecución a otra.

## Limitaciones y continuación

La aplicación cubre Madrid ciudad con el corpus incluido. Las distancias son geográficas, los horarios se interpretan como documentación, la API puede caer y utilizar respaldo local, las conversaciones se conservan solo en memoria. El análisis visual utiliza un proveedor externo y no sustituye la comprobación documental.

Una versión posterior podría incorporar una base persistente de conversaciones, actualización controlada de las fuentes, geocodificación y cálculo de itinerarios. Esas funciones no están incluidas en esta fase del proyecto.

## Adaptación del núcleo al PB03 — Fase 05

La adaptación del núcleo conserva la arquitectura multiagente del PB02 y su independencia respecto a FastAPI y PostgreSQL.

### Decisiones de implementación

| Componente | Decisión |
|---|---|
| HITL | Identificador UUID independiente para cada propuesta. |
| Checkpoint | Fuente de autoridad para resolver aprobaciones. |
| Rechazo | Retirada de la propuesta y conservación del contexto autorizado. |
| Fallos técnicos | Diferenciación entre errores bloqueantes, solicitudes rechazadas y operaciones recuperadas. |
| Compatibilidad | Evidencia documental afirmativa para recomendar modalidades de depósito. |
| Geografía | Diferenciación entre búsquedas vacías y registros inválidos. |
| Horarios | Separación entre horarios publicados y disponibilidad actual. |
| Presupuestos | Validación previa y contabilización de invocaciones efectivas. |
| Multimodalidad | Reutilización de identificaciones visuales previamente admitidas. |
| CLI | Conservación de la ejecución local y del HITL manual y automático. |

### Límites internos

| Parámetro | Valor |
|---|---:|
| MAX_ITER | 4 |
| MAX_STEPS_DEFAULT | 3 |
| MAX_STEPS_LIMIT | 4 |
| MAX_TOOL_CALLS_PER_SPECIALIST | 4 |
| MAX_TOOL_CALLS_PER_TURN | 6 |
| GRAPH_RECURSION_LIMIT | 16 |

Se conservan las cuatro herramientas existentes, sin incorporar nuevas dependencias ni modificar la topología del grafo.

La regresión completa ha superado las 1680 pruebas existentes.

La integración HTTP, la coordinación concurrente y la identificación visual previa se completarán en las fases correspondientes.

## Reserva anticipada del identificador — Fase 08

Se ha decidido generar el identificador de una conversación nueva antes de admitir su ejecución costosa.

La alternativa de generarlo dentro del worker requeriría modificar el mecanismo de gestión de bloqueos, timeout e invalidación.

La reserva anticipada permite reutilizar EjecutorAsistente y ControlAdmision sin alterar sus responsabilidades.

El identificador será interno hasta confirmar la creación de la conversación en PostgreSQL. Las respuestas previas al agente, los rechazos de admisión y las imágenes no admitidas semánticamente no crearán conversaciones nuevas.

Esta decisión mantiene la separación entre identidad operativa, persistencia relacional y checkpoint de LangGraph.

## Integración de servicios y endpoints — Fase 08

La integración HTTP se ha realizado sobre el núcleo multiagente existente, conservando su independencia respecto a FastAPI y PostgreSQL.

### Decisiones de implementación

| Componente | Decisión |
|---|---|
| Arquitectura HTTP | FastAPI como capa de exposición del producto. |
| Coordinación | Separación entre endpoints, dependencias y servicios. |
| Autorización | Comprobación inicial y revalidación antes de la persistencia definitiva. |
| Admisión | Exclusión por conversación y capacidad global limitada. |
| Ejecución | Un executor compartido y un Future por ejecución admitida. |
| HITL | Resolución manual o automática de propuestas identificadas mediante UUID. |
| Persistencia | Escritura atómica de los mensajes correspondientes a turnos resueltos. |
| Checkpoints | MemorySaver como fuente de autoridad del estado operativo. |
| Multimodalidad | Adaptación técnica previa e identificación visual dentro del presupuesto temporal. |
| Historial | Acceso restringido según rol, propiedad y modalidad de autenticación. |
| Credenciales | Entrega del secreto original únicamente durante su emisión. |
| Administración | Desactivación, reactivación y eliminación lógica de recursos. |
| Último uso | Actualización de last_used_at tras superar los controles de autorización y admisión correspondientes. |
| Health check | Comprobación de configuración, PostgreSQL y colección vectorial sin invocar proveedores externos. |
| Ciclo de vida | Inicialización y liberación coordinada de recursos mediante lifespan. |
| OpenAPI | Documentación de operaciones, esquemas de seguridad y contratos públicos. |

### Consistencia y recuperación

La persistencia definitiva de mensajes se realiza después de aceptar un resultado cuya ejecución haya finalizado dentro del presupuesto temporal.

PostgreSQL y MemorySaver mantienen responsabilidades independientes. No se presupone una transacción distribuida entre ambos sistemas.

Ante modificaciones inciertas del checkpoint, se invalida conservadoramente el estado operativo. Los resultados tardíos no se aceptan como respuestas satisfactorias.

El registro de last_used_at se realiza mediante una transacción independiente de la persistencia definitiva de mensajes. Una ejecución admitida puede actualizar dicho campo aunque posteriormente falle o agote su presupuesto temporal.

### Resultado de validación

La regresión completa ha superado 2121 pruebas en 16,44 segundos.

Se han implementado las 28 operaciones HTTP recogidas en los contratos del producto.

Las limitaciones técnicas identificadas se documentan en las evidencias de la fase 08.

La siguiente fase adaptará Streamlit para utilizar exclusivamente la API REST como mecanismo de comunicación con el backend.


## Streamlit como cliente HTTP — Fase 09

La interfaz desarrollada durante el PB02 se ha adaptado para funcionar como consumidor de la API REST.

Se conserva la presentación del producto, pero se traslada la autoridad sobre autenticación, ejecución, persistencia y estado operativo al backend.

### Decisiones de implementación

| Componente | Decisión |
|---|---|
| Arquitectura | Separación entre presentación y ejecución del asistente. |
| Cliente HTTP | Componente independiente en api_client.py. |
| Transporte | httpx mediante peticiones síncronas. |
| Configuración | API_BASE_URL como única dirección del backend. |
| Contratos | Reutilización de los modelos públicos de api.schemas. |
| Autenticación | Cabeceras centralizadas según modalidad de acceso. |
| Estado | Aislamiento de datos mediante st.session_state. |
| Identidad | Limpieza del contexto al cambiar de consumidor o clave. |
| Conversaciones | Identificadores generados exclusivamente por el backend. |
| Multimodalidad | Envío multipart sin almacenamiento local permanente. |
| Geografía | Representación de resultados confirmados por el backend. |
| HITL | Resolución mediante thread_id y approval_id. |
| Historial | Consulta independiente y de solo lectura. |
| Errores | Diferenciación entre HTTP, transporte y respuesta incompatible. |
| Reruns | Peticiones asociadas a acciones explícitas del consumidor. |
| Recuperación | Bloqueo conservador del hilo ante resultados inciertos. |

### Independencia del cliente

Se ha optado por conservar app.py como punto de entrada de Streamlit y centralizar las comunicaciones en api_client.py.

Esta organización evita duplicar contratos, validaciones y lógica de comunicación.

Los contratos compartidos no requieren inicializar LangGraph, Gemini, ChromaDB ni conexiones a PostgreSQL.

La interfaz puede utilizar un backend local o remoto modificando API_BASE_URL, sin alterar su código.

### Autenticación y autorización

Se admiten tres modalidades de acceso:

- Consumidor Free anónimo.
- Cuenta autenticada mediante sesión y clave seleccionada.
- Consumidor identificado mediante una API key original.

Las funcionalidades visibles se adaptan al rol y al estado de la credencial.

La ocultación de controles no constituye un mecanismo de autorización. FastAPI comprueba los permisos de cada operación.

### Estado operativo y persistencia

La interfaz conserva una representación del último resultado público confirmado, pero no sustituye al checkpoint de LangGraph.

El historial persistente se consulta mediante endpoints autorizados y permanece separado de la conversación operativa.

Esta separación evita confundir la recuperación de mensajes históricos con la recuperación del estado interno del agente.

### Robustez y resultados inciertos

El cliente utiliza un timeout de 90 segundos para las operaciones del asistente y de 10 segundos para las operaciones ordinarias.

El presupuesto temporal del cliente es superior al del backend.

Un fallo de comunicación no permite garantizar que una operación remota no haya sido ejecutada.

Por ello, no se reintentan automáticamente las operaciones POST cuyo resultado sea incierto.

Cuando no puede confirmarse el estado operativo, se impide continuar el hilo afectado y se permite iniciar una nueva conversación o consultar el historial autorizado.

### Impacto arquitectónico

La separación mediante HTTP permite evolucionar o sustituir el frontend sin reconstruir el núcleo del asistente.

También facilita el despliegue independiente del backend, manteniendo las credenciales de los proveedores y de PostgreSQL fuera de los requisitos de ejecución del cliente.

La contenerización y el despliegue remoto se abordarán en las fases 10 y 11.

### Validación

Las evidencias se recogen en
[evidencias/fase-09-streamlit.md](evidencias/fase-09-streamlit.md).

La regresión completa ha superado 2437 pruebas en 20,06 segundos.

Se han incorporado 316 pruebas netas respecto a la fase anterior.

## Contenerización y despliegue — Fases 10 y 11

### Arquitectura desplegada

```mermaid
flowchart LR
    U[Consumidor] --> S[Streamlit local]
    S <-->|HTTPS| A

    subgraph Render
        subgraph Docker
            A[FastAPI] --> G[LangGraph]
            G --> R[RAG y herramientas]
            R --> C[(ChromaDB)]
            G --> H[MemorySaver]
        end
        A <--> P[(PostgreSQL gestionado)]
    end

    R --> M[Gemini]
    G --> M
    R --> D[API municipal]
```

El backend se encuentra disponible en:

https://reciclatia-api.onrender.com

Se ha decidido mantener FastAPI, LangGraph y RAG dentro de una única imagen Docker.

Esta decisión reduce la complejidad operativa, evita comunicaciones adicionales entre servicios y mantiene el índice documental junto al código que lo utiliza.

PostgreSQL permanece fuera del contenedor para garantizar que el historial no dependa del almacenamiento efímero del backend.

Streamlit se ejecuta localmente y consume la API pública mediante HTTPS.

### Construcción reproducible

La imagen utiliza Python 3.13.2-slim e incorpora el corpus y los embeddings previamente generados.

ChromaDB se reconstruye durante el build, sin realizar nuevas peticiones a Gemini.

El backend se ejecuta mediante un usuario sin privilegios administrativos y escucha en el puerto proporcionado por Render.

Las credenciales se suministran durante la ejecución.

### Resultados de infraestructura

| Parámetro | Resultado |
|---|---:|
| Tamaño de la imagen Docker local | 1,53 GB |
| Tamaño de contenido | 330 MB |
| Memoria inicial de FastAPI | 157,8 MiB |
| CPU inicial de FastAPI | 0,21 % |
| Memoria de PostgreSQL local | 461,9 MiB |
| Tamaño del índice ChromaDB | 5,3 MB |
| Arquitectura local | linux/arm64 |

Las mediciones corresponden a una captura puntual en reposo.

No constituyen una prueba de carga ni representan el consumo máximo del servicio desplegado.

## Persistencia y recuperación

PostgreSQL conserva usuarios, credenciales, conversaciones y mensajes confirmados.

MemorySaver mantiene el estado operativo de LangGraph durante la vida del proceso.

Se ha comprobado la conservación del historial después de reiniciar el Web Service de Render, manteniendo la misma base de datos PostgreSQL.

La interfaz ha podido recuperar los mensajes anteriores al reinicio.

Este resultado demuestra que la persistencia relacional es independiente del ciclo de vida del backend.

Los checkpoints, las sesiones y los contadores mantenidos en memoria no se recuperan automáticamente después del reinicio.

## Conclusiones de arquitectura y costes

### Infraestructura

Para la entrega académica se ha seleccionado una infraestructura gratuita de Render.

Tarifas de referencia consultadas el 29/11/2026:

| Componente | Free | Alternativa básica de pago |
|---|---:|---:|
| Render Web Service | 0 USD/mes | 7 USD/mes |
| Render PostgreSQL | 0 USD/mes | 6 USD/mes |
| ChromaDB integrado | 0 USD adicionales | 0 USD adicionales |
| Streamlit local | 0 USD | 0 USD |
| Total base | 0 USD/mes | 13 USD/mes |

La alternativa de pago constituye una referencia mínima y no incluye posibles costes adicionales de almacenamiento, transferencia o impuestos.

El Web Service gratuito dispone de 512 MB de RAM y PostgreSQL gratuito de 256 MB de RAM y 1 GB de almacenamiento.

Render suspende los servicios web gratuitos después de 15 minutos de inactividad y las bases PostgreSQL gratuitas caducan a los 30 días de su creación.

Estas condiciones limitan la disponibilidad y la continuidad del producto fuera del contexto académico.

### Consumo del modelo

Modelos configurados:

- gemini-3.5-flash-lite.
- gemini-embedding-2.

Tarifas estándar de pago por millón de tokens:

| Operación | USD |
|---|---:|
| Gemini Flash-Lite: entrada | 0,30 |
| Gemini Flash-Lite: salida | 2,50 |
| Gemini Embedding 2: entrada textual | 0,20 |

El coste de una consulta depende de todas las invocaciones realizadas por el supervisor, los especialistas, las herramientas y la síntesis.

Para estimar su orden de magnitud se establece un escenario hipotético:

- 10.000 tokens de entrada acumulados.
- 1.000 tokens de salida acumulados.
- 500 tokens destinados a embeddings.

Cálculo:

Coste de entrada = 10000 / 1000000 * 0,30 = 0,003 USD

Coste de salida = 1000 / 1000000 * 2,50 = 0,0025 USD

Coste de embeddings = 500 / 1000000 * 0,20 = 0,0001 USD

Coste estimado por consulta = 0,0056 USD

### Proyección económica

| Consultas mensuales | Coste LLM estimado | Total con infraestructura de 13 USD |
|---|---:|---:|
| 100 | 0,56 USD | 13,56 USD |
| 1000 | 5,60 USD | 18,60 USD |
| 10000 | 56,00 USD | 69,00 USD |
| 100000 | 560,00 USD | 573,00 USD |

Estas cifras son estimaciones, no mediciones reales de tokens ni importes facturados.

Los modelos disponen de modalidades gratuitas sujetas a cuotas y condiciones del proveedor.

Las consultas multimodales o compuestas pueden incrementar el consumo.

### Escalabilidad

El primer paso ante un incremento de usuarios sería aumentar la capacidad de la instancia y medir el rendimiento bajo carga.

Actualmente se mantiene un proceso Uvicorn y un worker del asistente para conservar la coherencia de los checkpoints, sesiones, bloqueos y contadores.

El escalado horizontal requeriría externalizar dichos recursos y revisar la coordinación de ejecuciones concurrentes.

No se han incorporado Redis, colas, Kubernetes ni múltiples réplicas, puesto que no son necesarios para los requisitos actuales.

### Limitaciones observadas

Durante la contenerización se detectaron diferencias en la interpretación de variables de entorno y en la resolución del host PostgreSQL.

Ambas incidencias impidieron inicialmente el arranque del backend y se resolvieron mediante cambios de configuración.

También se ha reproducido un timeout controlado de ejecución, demostrando que el presupuesto temporal limita el procesamiento y condiciona la recuperación del hilo.

No se dispone todavía de una prueba de carga completa ni de una medición consolidada del consumo máximo de memoria en Render.

### Referencias económicas

- Render Pricing: https://render.com/pricing
- Render Free: https://render.com/docs/free
- Gemini API Pricing: https://ai.google.dev/gemini-api/docs/pricing

Fecha de consulta: 29/11/2026.

## Estrategia de CI/CD

### Integración continua

Antes de integrar una versión candidata deben comprobarse:

- Compatibilidad de las dependencias.
- Contratos HTTP.
- Pruebas unitarias y de integración.
- Regresión completa.
- Ausencia de secretos.
- Construcción Docker.
- Reconstrucción del índice documental.
- Disponibilidad del backend.

La regresión registrada al cierre de la fase 09 ha superado 2437 pruebas en 20,06 segundos.

No se ha incorporado GitHub Actions, puesto que la automatización del pipeline no es obligatoria para el PB03.

Las comprobaciones se ejecutan manualmente antes de integrar las versiones correspondientes.

### Despliegue continuo

El repositorio utiliza las ramas develop y main.

Las funcionalidades se implementan en ramas independientes, se revisan mediante pull requests y se integran en develop.

Las versiones candidatas se integran posteriormente en main.

Render utiliza main como origen del despliegue y construye la imagen mediante el Dockerfile del proyecto.

### Gestión de secretos

Las credenciales locales se almacenan en archivos .env excluidos del control de versiones.

En producción se suministran mediante el panel de variables de entorno de Render.

Los secretos no se incorporan a la imagen Docker ni a los documentos de entrega.

### Rollback

Ante un despliegue defectuoso se debe seleccionar una versión anterior compatible con el esquema PostgreSQL existente.

Después se comprobarán health, autenticación e historial.

El rollback del backend no revierte automáticamente cambios en el esquema relacional ni recupera checkpoints perdidos.

El procedimiento se encuentra documentado, aunque no se ha ejecutado un rollback real durante la validación final.

## Escenarios de fallo académicos

Las siguientes pruebas se han ejecutado mediante una instancia local con parámetros de prueba independientes de producción.

| Escenario | HTTP | Código |
|---|---:|---|
| Credencial ausente | 401 | API_KEY_REQUIRED |
| Límite HTTP agotado | 429 | RATE_LIMIT_EXCEEDED |
| Presupuesto temporal superado | 504 | AGENT_TIMEOUT |

La prueba del 429 se ha realizado contra el historial, sin consumir recursos del LLM.

El backend ha incluido Retry-After con un valor de 60 segundos.

El 504 se ha reproducido configurando temporalmente el presupuesto de ejecución en 0,001 segundos.

Ante este error no se debe reintentar automáticamente una operación cuyo resultado no pueda confirmarse.

La configuración de producción no se ha modificado.

## Conclusiones finales

ReciclaTÍA ha evolucionado desde un sistema RAG y multiagente ejecutado localmente hasta un servicio accesible mediante una API REST desplegada en infraestructura cloud.

La incorporación de PostgreSQL permite conservar el historial, mientras que FastAPI centraliza los contratos, la autorización y el control de ejecución.

Docker permite reproducir la infraestructura del backend y Render facilita su publicación mediante HTTPS.

Streamlit mantiene la experiencia de usuario sin depender directamente de los componentes internos del agente.

La solución satisface los recorridos principales del producto y las comprobaciones académicas realizadas.

Las principales líneas de evolución serían la persistencia de checkpoints, la externalización de los controles compartidos, la automatización de CI/CD y la evaluación de rendimiento mediante pruebas de carga.

## Evidencias finales

- [Fase 09 — Streamlit](evidencias/fase-09-streamlit.md).
- [Fase 10 — Docker](evidencias/fase-10-docker.md).
- [Fase 11 — Render](evidencias/fase-11-render.md).
- [Fase 12 — Validación final](evidencias/fase-12-validacion-final.md).

## Acceso al servicio

- API: https://reciclatia-api.onrender.com
- Swagger: https://reciclatia-api.onrender.com/docs
- Health: https://reciclatia-api.onrender.com/health

La credencial de evaluación se facilita por un canal privado.

## Material de consulta

- [README](../README.md): entrada al proyecto e instalación.
- [Manual](../docs/manual_uso.md): uso web y CLI.
- [Especificaciones](../specs/00-producto.md): arquitectura, contratos y pruebas.
- [Fuentes](../specs/09-datos-y-fuentes.md): corpus y servicios externos.
