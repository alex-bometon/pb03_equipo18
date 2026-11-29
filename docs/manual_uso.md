# Manual de uso — ReciclaTÍA PB03

## 1. Acceder a ReciclaTÍA

ReciclaTÍA permite consultar cómo gestionar residuos domésticos
y localizar puntos limpios en Madrid.

Para utilizar el servicio desplegado, seguir las instrucciones
de instalación del [README](../README.md).

Configurar:

```dotenv
API_BASE_URL=https://reciclatia-api.onrender.com
```

Iniciar la interfaz:

```bash
python -m streamlit run app.py
```

Abrir http://localhost:8501.

No es necesario disponer de una clave personal de Gemini ni instalar
una base de datos para utilizar el servicio remoto.

## 2. Modalidades de acceso

### Acceso anónimo

Seleccionar Continuar como anónimo.

Permite realizar consultas textuales dentro de los límites Free,
sin crear una cuenta.

El acceso anónimo no permite consultar imágenes ni recuperar
el historial persistente.

### Cuenta registrada

1. Abrir Crear cuenta.
2. Introducir un correo electrónico y una contraseña válida.
3. Confirmar la contraseña.
4. Registrarse.
5. Iniciar sesión.

El registro no inicia automáticamente una sesión.

### Acceso mediante API key

Seleccionar Utilizar una API key e introducir una credencial
original válida.

El backend determinará los permisos asociados a dicha clave.

## 3. Gestión de credenciales

Desde una cuenta autenticada se pueden consultar, emitir y seleccionar
las API keys autorizadas.

Para generar una clave:

1. Abrir Generar API key.
2. Seleccionar el rol disponible.
3. Confirmar la emisión.
4. Guardar el secreto original de forma privada.
5. Seleccionar la nueva clave.

El secreto solo se muestra durante su emisión.

Las claves User requieren autorización del backend.

Una clave inactiva no permite ejecutar el asistente, aunque su
historial puede continuar disponible mediante una cuenta autorizada.

## 4. Realizar una consulta

Escribir una pregunta en el chat.

Ejemplos:

- ¿Dónde tiro una botella de plástico?
- ¿Dónde debo depositar las pilas usadas?
- ¿Qué residuos acepta un punto limpio fijo?
- ¿Cómo debo gestionar el aceite de cocina usado?

El asistente consulta sus fuentes documentales y presenta una
respuesta fundamentada.

Si la evidencia es insuficiente, puede solicitar una aclaración
o abstenerse de responder.

La longitud máxima de una pregunta es de 500 caracteres.

## 5. Aprobar o rechazar un plan

Cuando el agente presenta una propuesta pendiente, aparecen los
controles de aprobación y rechazo.

### Aprobar

Registra la aceptación del plan y finaliza la conversación.

### Rechazar

Retira la propuesta pendiente y permite reformular la consulta,
siempre que el hilo siga disponible y no se hayan agotado los turnos.

Por ejemplo:

> Me refería a un punto limpio fijo, no a uno móvil.

La aprobación no ejecuta recogidas, reservas ni solicitudes
al Ayuntamiento.

Aprobar o rechazar no consume un nuevo turno de consulta.

## 6. Consultar mediante una fotografía

Esta funcionalidad está disponible para credenciales User y Admin.

1. Adjuntar una imagen JPG, JPEG o PNG.
2. Escribir una pregunta sobre el residuo.
3. Enviar la consulta.
4. Revisar la respuesta y sus fuentes.

Ejemplo:

> ¿Cómo debo reciclar el objeto de esta fotografía?

El backend admite inicialmente imágenes de hasta 20 MiB y
32 megapíxeles.

Las imágenes se adaptan cuando resulta necesario a los límites
de procesamiento de 5 MiB y 16 megapíxeles.

La identificación visual no sustituye a la evidencia documental
necesaria para recomendar un destino de reciclaje.

El contenido visual se envía al proveedor del modelo. No adjuntar
documentos personales ni fotografías con información sensible.

## 7. Localizar puntos limpios

Activar la opción Aportar coordenadas e introducir la latitud
y longitud de la ubicación que se desea consultar.

Ejemplo de coordenadas del centro de Madrid:

```text
Latitud: 40.4168
Longitud: -3.7038
```

Consultar:

> ¿Cuál es el punto limpio fijo más cercano?

Cuando exista información geográfica, la interfaz podrá mostrar
una tabla de resultados y su representación en un mapa.

Las distancias corresponden a proximidad geográfica, no a rutas
a pie o en coche.

La ubicación es voluntaria. ReciclaTÍA no obtiene automáticamente
la posición GPS del dispositivo.

La información puede proceder de la API municipal o del corpus
local de respaldo. La procedencia se indica en la respuesta.

## 8. Consultar el historial

Con una cuenta y una credencial autorizada, o mediante una API key
con permisos de historial:

1. Abrir Historial de conversaciones.
2. Pulsar Actualizar historial.
3. Seleccionar una conversación.
4. Consultar sus mensajes.

El historial procede de PostgreSQL.

Consultar una conversación histórica no modifica el hilo operativo
actual ni recupera automáticamente los checkpoints de LangGraph.

Los mensajes persistidos se conservan después de reiniciar el
backend, siempre que se mantenga la misma base de datos.

## 9. Controles de la aplicación

| Control | Función |
|---|---|
| Nueva conversación | Limpia el contexto operativo |
| Actualizar claves | Recupera las credenciales de la cuenta |
| Generar API key | Solicita una nueva credencial |
| Cambiar contraseña | Actualiza la contraseña de la cuenta |
| Aportar coordenadas | Facilita una ubicación voluntaria |
| Adjuntar imagen | Incorpora una fotografía a la consulta |
| Mostrar mapas | Activa la representación geográfica |
| Mostrar diagnóstico | Presenta información técnica pública |
| Actualizar historial | Recupera conversaciones autorizadas |

Al iniciar una nueva conversación se conserva la credencial activa.

El backend genera el identificador de conversación cuando corresponde.

El máximo de turnos por conversación es de seis.

## 10. Cuotas

| Periodo | Free | User |
|---|---:|---:|
| Minuto | 2 | 5 |
| Hora | 10 | 20 |
| Día | 30 | 45 |

Existe además un límite general de peticiones HTTP.

Cuando se agota una cuota, el consumidor debe respetar el tiempo
de espera comunicado por el backend.

## 11. Errores habituales

### Credencial inválida

Comprobar la API key o iniciar sesión nuevamente.

### Permisos insuficientes

Seleccionar una credencial autorizada para la operación.

### Límite de peticiones alcanzado

Esperar el tiempo indicado por el servicio.

### Tiempo de ejecución superado

No repetir inmediatamente la petición.

Si el estado operativo no puede confirmarse, iniciar una nueva
conversación y consultar el historial autorizado.

### Backend indisponible

Comprobar la conexión y el health check:

https://reciclatia-api.onrender.com/health

El servicio gratuito de Render puede necesitar un arranque en frío
después de un periodo de inactividad.

### Conversación bloqueada

Puede existir una propuesta pendiente de aprobación, haberse agotado
los turnos o haberse perdido el estado operativo.

### Sesión invalidada

Iniciar sesión nuevamente. Los reinicios del backend pueden invalidar
las sesiones almacenadas en memoria.

## 12. Uso avanzado mediante Swagger

Abrir:

https://reciclatia-api.onrender.com/docs

Utilizar Authorize para introducir una API key válida.

Los endpoints de consulta, aprobación e historial permiten utilizar
el producto directamente mediante HTTP.

La documentación OpenAPI incluye los modelos de entrada y salida,
los mecanismos de autenticación y los errores previstos.

## 13. Uso del núcleo desde terminal

La CLI mantiene las funcionalidades desarrolladas en los proyectos
anteriores.

Requiere configurar el entorno local y las credenciales de Gemini
cuando la operación utilice sus servicios.

```bash
python main.py rag query "¿Dónde tiro una botella de plástico?"

python main.py rag ask "¿Dónde tiro una botella de plástico?"

python main.py agente demo "¿Dónde van las pilas?"

python main.py agente interactivo --max-turns 6 --max-steps 4
```

El modo interactivo proporciona comandos como /ayuda, /estado,
/traza y /nuevo, además de aprobar y rechazar.

La CLI no sustituye al recorrido autenticado y persistente de la API.

## 14. Alcance y limitaciones

ReciclaTÍA utiliza información documental relativa a Madrid ciudad.

No garantiza que una instalación esté abierta, no realiza actuaciones
municipales y no extrapola automáticamente las reglas de reciclaje
a otros municipios.

Las respuestas pueden incluir limitaciones y advertencias cuando
la evidencia documental o visual sea insuficiente.