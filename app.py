"""Cliente Streamlit de ReciclaTIA PB02.

La interfaz no ejecuta nodos ni herramientas directamente. Toda consulta
se procesa mediante la API pública de src.agent y su checkpoint LangGraph.
"""

from __future__ import annotations

from copy import deepcopy
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID
from PIL import Image, UnidentifiedImageError

import pandas as pd
import streamlit as st
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError

from config import (
    GEO_MAX_LATITUDE,
    GEO_MAX_LONGITUDE,
    GEO_MIN_LATITUDE,
    GEO_MIN_LONGITUDE,
    MAX_STEPS_DEFAULT,
    MAX_STEPS_LIMIT,
    MAX_TURNS_DEFAULT,
    MAX_TURNS_LIMIT,
)
from api_client import (
    ApiClient,
    ErrorCliente,
    ErrorHTTP,
    ErrorTransporte,
    RespuestaIncompatible,
)
from api.error_catalog import ERROR_CATALOG, ErrorCode
from api.schemas import (
    ApiKeyCreatedOut,
    ApiKeyCreateIn,
    ApiKeyOut,
    ApproveIn,
    AskIn,
    AskOut,
    ConversationOut,
    LoginIn,
    MessageOut,
    PasswordChangeIn,
    RegisterIn,
    UbicacionIn,
    UserOut,
)
from src.enums import ApiKeyRole


# =========================================================
# PRESENTACIÓN Y ESTADO DE SESIÓN
# =========================================================

st.set_page_config(
    page_title="ReciclaTIA | Asistente de reciclaje",
    page_icon="♻️",
    layout="wide",
    initial_sidebar_state="expanded",
)

ESTILOS = """
<style>
.block-container {max-width: 1220px; padding-top: 2rem;}
.rt-hero {
    padding: 1.35rem 1.65rem;
    border: 1px solid rgba(66, 145, 105, .24);
    border-radius: 18px;
    background: linear-gradient(120deg,
        rgba(35, 115, 79, .11), rgba(62, 138, 116, .025));
    margin-bottom: 1.1rem;
}
.rt-eyebrow {
    font-size: .75rem; letter-spacing: .12em;
    font-weight: 700; color: #27875e;
}
.rt-hero h1 {font-size: 2.2rem; margin: .2rem 0 .4rem 0;}
.rt-hero p {margin: 0; opacity: .8;}
.rt-note {font-size: .86rem; opacity: .8;}
div[data-testid="stChatMessage"] {border-radius: 14px;}
</style>
"""

EJEMPLOS = (
    "¿Dónde tiro una botella de plástico?",
    "¿Qué es un punto limpio móvil?",
    "Busca puntos limpios de proximidad cerca de mí",
)


def _iniciar_sesion() -> None:
    """Inicializa el estado de presentación del consumidor."""
    valores = {
        "rt_thread_id": None,
        "rt_estado": None,
        "rt_mensajes": [],
        "rt_peticion_en_curso": False,
        "rt_hilo_disponible": True,
        "rt_modo_acceso": None,
        "rt_session_token": None,
        "rt_usuario": None,
        "rt_api_key": None,
        "rt_api_key_id": None,
        "rt_rol": None,
        "rt_api_keys": [],
        "rt_max_steps": MAX_STEPS_DEFAULT,
        "rt_usar_ubicacion": False,
        "rt_latitud": None,
        "rt_longitud": None,
        "rt_mostrar_mapa": True,
        "rt_mostrar_debug": False,
        "rt_version_imagen": 0,
        "rt_aviso": None,
        "rt_historial": [],
        "rt_historial_hilo": None,
        "rt_historial_mensajes": [],
    }

    for clave, valor in valores.items():
        st.session_state.setdefault(clave, valor)


def _limpiar_contexto() -> None:
    """Elimina el contexto visual y operativo de la conversación."""
    st.session_state.update({
        "rt_thread_id": None,
        "rt_estado": None,
        "rt_mensajes": [],
        "rt_peticion_en_curso": False,
        "rt_hilo_disponible": True,
        "rt_usar_ubicacion": False,
        "rt_latitud": None,
        "rt_longitud": None,
        "rt_aviso": None,
    })

    st.session_state["rt_version_imagen"] += 1

    _limpiar_historial()


def _nueva_conversacion() -> None:
    """Reinicia la conversación conservando la credencial activa."""
    _limpiar_contexto()

    st.session_state["rt_aviso"] = (
        "info",
        "Nueva conversación iniciada. La ubicación se ha desactivado.",
    )


def _limpiar_autenticacion() -> None:
    """Elimina las credenciales y los datos protegidos locales."""
    _limpiar_contexto()

    st.session_state.update({
        "rt_modo_acceso": None,
        "rt_session_token": None,
        "rt_usuario": None,
        "rt_api_key": None,
        "rt_api_key_id": None,
        "rt_rol": None,
        "rt_api_keys": [],
    })


def _mostrar_aviso() -> None:
    """Muestra una sola vez el aviso de la acción anterior."""
    aviso = st.session_state.rt_aviso
    if aviso is None:
        return
    clase, mensaje = aviso
    st.session_state.rt_aviso = None
    if clase == "error":
        st.error(mensaje)
    elif clase == "success":
        st.success(mensaje)
    else:
        st.info(mensaje)


def _estado() -> AskOut | None:
    """Obtiene el último estado público confirmado por la API."""
    return st.session_state["rt_estado"]


def _actualizar_estado(resultado: AskOut) -> None:
    """Conserva el resultado público confirmado por el backend."""
    st.session_state["rt_estado"] = resultado
    st.session_state["rt_thread_id"] = resultado.thread_id


# =========================================================
# AUTENTICACIÓN Y ACCESO
# =========================================================


def _continuar_anonimo(cliente: ApiClient) -> None:
    """Establece una credencial Free para la sesión de navegador."""
    sesion = st.session_state

    if sesion["rt_modo_acceso"] == "anonimo" and sesion["rt_api_key"]:
        return

    if sesion["rt_session_token"] is not None:
        raise ValueError("Debes cerrar primero la sesión autenticada.")

    resultado = cliente.create_anonymous_api_key()

    _limpiar_autenticacion()

    sesion.update({
        "rt_modo_acceso": "anonimo",
        "rt_api_key": resultado.api_key,
        "rt_rol": resultado.role,
    })

def _acceder_api_key(
    cliente: ApiClient,
    api_key: str,
) -> None:
    """Autentica una API key original y establece su rol real."""
    if st.session_state["rt_session_token"] is not None:
        raise ValueError("Debes cerrar primero la sesión autenticada.")

    secreto = api_key.strip()

    if not secreto or any(caracter.isspace() for caracter in secreto):
        raise ValueError("La API key no es válida.")

    identidad = cliente.get_api_key_identity(secreto)

    _limpiar_autenticacion()

    st.session_state.update({
        "rt_modo_acceso": "original",
        "rt_api_key": secreto,
        "rt_rol": identidad.role,
    })

def _registrar_cuenta(
    cliente: ApiClient,
    email: str,
    password: str,
    confirmacion: str,
) -> UserOut:
    """Registra una cuenta sin iniciar automáticamente una sesión."""
    if password != confirmacion:
        raise ValueError("Las contraseñas no coinciden.")

    solicitud = RegisterIn(email=email, password=password)

    return cliente.register(solicitud)

def _iniciar_cuenta(
    cliente: ApiClient,
    email: str,
    password: str,
) -> None:
    """Autentica al consumidor y establece su identidad local."""
    if st.session_state["rt_session_token"] is not None:
        raise ValueError("Ya existe una sesión autenticada.")

    solicitud = LoginIn(email=email, password=password)

    resultado = cliente.login(solicitud)

    _limpiar_autenticacion()

    st.session_state.update({
        "rt_modo_acceso": "sesion",
        "rt_session_token": resultado.session_token,
        "rt_usuario": resultado.user,
    })

def _actualizar_usuario(cliente: ApiClient) -> UserOut:
    """Actualiza los datos públicos de la cuenta autenticada."""
    token = st.session_state["rt_session_token"]

    if token is None:
        raise ValueError("No existe una sesión autenticada.")

    usuario = cliente.me(token)

    st.session_state["rt_usuario"] = usuario

    return usuario

def _cerrar_sesion(cliente: ApiClient) -> None:
    """Intenta cerrar la sesión remota y elimina la identidad local."""
    token = st.session_state["rt_session_token"]

    try:
        if token is not None:
            cliente.logout(token)

    finally:
        _limpiar_autenticacion()

def _cambiar_password(
    cliente: ApiClient,
    password_actual: str,
    password_nueva: str,
    confirmacion: str,
) -> None:
    """Cambia la contraseña y exige una nueva autenticación."""
    token = st.session_state["rt_session_token"]

    if token is None:
        raise ValueError("No existe una sesión autenticada.")

    if password_nueva != confirmacion:
        raise ValueError("Las contraseñas no coinciden.")

    solicitud = PasswordChangeIn(
        current_password=password_actual,
        new_password=password_nueva,
    )

    cliente.update_password(solicitud, token)

    _limpiar_autenticacion()


# =========================================================
# GESTIÓN DE API KEYS
# =========================================================


def _token_cuenta() -> str:
    """Recupera el token de una cuenta autenticada."""
    sesion = st.session_state
    token = sesion["rt_session_token"]

    if sesion["rt_modo_acceso"] != "sesion" or token is None:
        raise ValueError("No existe una cuenta autenticada.")

    return token

def _clave_seleccionada() -> ApiKeyOut | None:
    """Recupera los metadatos locales de la clave seleccionada."""
    sesion = st.session_state
    api_key_id = sesion["rt_api_key_id"]

    if api_key_id is None:
        return None

    return next(
        (
            clave
            for clave in sesion["rt_api_keys"]
            if clave.id == api_key_id
        ),
        None,
    )

def _guardar_claves(claves: list[ApiKeyOut]) -> None:
    """Actualiza las claves y comprueba la selección vigente."""
    sesion = st.session_state
    anterior = _clave_seleccionada()

    sesion["rt_api_keys"] = claves

    if sesion["rt_api_key_id"] is None:
        return

    actual = _clave_seleccionada()

    if actual is None or actual.deleted_at is not None:
        _limpiar_contexto()

        sesion["rt_api_key_id"] = None
        sesion["rt_rol"] = None

        return

    if (
        anterior is None
        or anterior.is_active != actual.is_active
        or anterior.role != actual.role
    ):
        _limpiar_contexto()

    sesion["rt_rol"] = actual.role

def _actualizar_claves(
    cliente: ApiClient,
) -> list[ApiKeyOut]:
    """Recupera las API keys propias desde el backend."""
    token = _token_cuenta()
    claves = cliente.list_api_keys(token)

    _guardar_claves(claves)

    return claves

def _emitir_clave(
    cliente: ApiClient,
    role: ApiKeyRole,
) -> ApiKeyCreatedOut:
    """Solicita una credencial y conserva sus metadatos públicos."""
    token = _token_cuenta()

    solicitud = ApiKeyCreateIn(role=role)

    resultado = cliente.create_user_api_key(
        solicitud,
        token,
    )

    metadatos = ApiKeyOut.model_validate(
        resultado.model_dump(
            exclude={"api_key"},
        )
    )

    claves = [
        clave
        for clave in st.session_state["rt_api_keys"]
        if clave.id != metadatos.id
    ]

    claves.append(metadatos)

    _guardar_claves(claves)

    return resultado

def _seleccionar_clave(
    cliente: ApiClient,
    api_key_id: UUID,
) -> None:
    """Selecciona una credencial propia confirmada por el backend."""
    token = _token_cuenta()

    clave = cliente.get_api_key(
        api_key_id,
        token,
    )

    sesion = st.session_state

    claves = [
        existente
        for existente in sesion["rt_api_keys"]
        if existente.id != clave.id
    ]

    claves.append(clave)

    if sesion["rt_api_key_id"] != clave.id:
        _limpiar_contexto()

        sesion["rt_api_key_id"] = clave.id
        sesion["rt_api_keys"] = claves
        sesion["rt_rol"] = clave.role

    else:
        _guardar_claves(claves)

def _credenciales_asistente() -> dict[str, str | UUID] | None:
    """Obtiene las credenciales operativas de la identidad activa."""
    sesion = st.session_state
    modo = sesion["rt_modo_acceso"]

    if modo in {"anonimo", "original"}:
        api_key = sesion["rt_api_key"]

        if api_key and sesion["rt_rol"] is not None:
            return {"api_key": api_key}

    elif modo == "sesion":
        token = sesion["rt_session_token"]
        clave = _clave_seleccionada()

        if (
            token
            and clave is not None
            and clave.is_active
            and clave.deleted_at is None
        ):
            return {
                "session_token": token,
                "api_key_id": clave.id,
            }

    return None


# =========================================================
# HISTORIAL PERSISTENTE
# =========================================================


def _credenciales_historial() -> dict[str, str | UUID] | None:
    """Determina las credenciales de consulta del historial."""
    sesion = st.session_state
    modo = sesion["rt_modo_acceso"]

    if modo == "original":
        api_key = sesion["rt_api_key"]

        if api_key and sesion["rt_rol"] in {ApiKeyRole.USER, ApiKeyRole.ADMIN}:
            return {"api_key": api_key}

    elif modo == "sesion":
        token = sesion["rt_session_token"]
        clave = _clave_seleccionada()

        if (
            token
            and clave is not None
            and clave.deleted_at is None
            and clave.role in {ApiKeyRole.FREE, ApiKeyRole.USER}
        ):
            return {
                "session_token": token,
                "api_key_id": clave.id,
            }

    return None


def _limpiar_historial() -> None:
    """Elimina los resultados locales del historial persistente."""
    st.session_state.update({
        "rt_historial": [],
        "rt_historial_hilo": None,
        "rt_historial_mensajes": [],
    })


def _actualizar_historial(
    cliente: ApiClient,
) -> list[ConversationOut]:
    """Recupera las conversaciones autorizadas por el backend."""
    credenciales = _credenciales_historial()

    _limpiar_historial()

    if credenciales is None:
        raise ValueError("No tienes acceso al historial.")

    if "api_key" in credenciales:
        conversaciones = cliente.list_threads(
            **credenciales,
        )

    else:
        conversaciones = cliente.list_key_threads(
            **credenciales,
        )

        if any(
            UUID(conversacion.api_key_id)
            != credenciales["api_key_id"]
            for conversacion in conversaciones
        ):
            raise RespuestaIncompatible(200)

    st.session_state["rt_historial"] = conversaciones

    return conversaciones


def _consultar_historial(
    cliente: ApiClient,
    thread_id: UUID,
) -> None:
    """Recupera una conversación histórica en modo de lectura."""
    sesion = st.session_state
    credenciales = _credenciales_historial()

    sesion["rt_historial_hilo"] = None
    sesion["rt_historial_mensajes"] = []

    if credenciales is None:
        raise ValueError("No tienes acceso al historial.")

    if "api_key" in credenciales:
        conversacion = cliente.get_thread(
            thread_id,
            **credenciales,
        )

    else:
        conversacion = cliente.get_key_thread(
            thread_id=thread_id,
            **credenciales,
        )

        if (
            UUID(conversacion.api_key_id)
            != credenciales["api_key_id"]
        ):
            raise RespuestaIncompatible(200)

    if UUID(conversacion.thread_id) != thread_id:
        raise RespuestaIncompatible(200)

    if "api_key" in credenciales:
        mensajes = cliente.get_thread_messages(
            thread_id,
            **credenciales,
        )

    else:
        mensajes = cliente.get_key_thread_messages(
            thread_id=thread_id,
            **credenciales,
        )

    sesion["rt_historial_hilo"] = conversacion
    sesion["rt_historial_mensajes"] = mensajes

# =========================================================
# PRESENTACIÓN DE ERRORES
# =========================================================


def _mensaje_error_cliente(error: ErrorCliente) -> str:
    """Obtiene un mensaje seguro para presentar al consumidor."""
    if isinstance(error, ErrorHTTP):
        mensaje = ERROR_CATALOG[error.error.code].message

        if (
            error.status_code == 429
            and error.retry_after is not None
        ):
            mensaje += f" Espera {error.retry_after} segundos."

        return mensaje

    if isinstance(error, ErrorTransporte):
        if error.timeout:
            return (
                "Se ha agotado el tiempo de espera. "
                "No se ha podido confirmar el resultado."
            )

        return "No se ha podido establecer comunicación con la API."

    if isinstance(error, RespuestaIncompatible):
        return "La respuesta del servicio no es compatible."

    return "Se ha producido un error de comunicación."

def _gestionar_error_acceso(error: ErrorCliente) -> None:
    """Presenta errores y elimina las sesiones invalidadas."""
    mensaje = _mensaje_error_cliente(error)

    if (
        isinstance(error, ErrorHTTP)
        and st.session_state["rt_modo_acceso"] == "sesion"
        and error.error.code in {
            ErrorCode.INVALID_SESSION,
            ErrorCode.SESSION_EXPIRED,
            ErrorCode.USER_INACTIVE,
        }
    ):
        _limpiar_autenticacion()

        st.session_state["rt_aviso"] = ("error", mensaje)

        st.rerun()

    st.error(mensaje)


def _gestionar_error_operativo(error: ErrorCliente) -> None:
    """Protege el contexto ante errores de ejecución del asistente."""
    sesion = st.session_state
    mensaje = _mensaje_error_cliente(error)

    if isinstance(error, ErrorHTTP):
        codigo = error.error.code
        modo = sesion["rt_modo_acceso"]

        if codigo in {
            ErrorCode.INVALID_SESSION,
            ErrorCode.SESSION_EXPIRED,
            ErrorCode.USER_INACTIVE,
        }:
            _limpiar_autenticacion()

        elif (
            modo in {"anonimo", "original"}
            and codigo in {
                ErrorCode.INVALID_API_KEY,
                ErrorCode.API_KEY_REQUIRED,
                ErrorCode.API_KEY_INACTIVE,
            }
        ):
            _limpiar_autenticacion()

        elif (
            modo == "sesion"
            and codigo == ErrorCode.API_KEY_INACTIVE
        ):
            claves = [
                clave.model_copy(update={"is_active": False})
                if clave.id == sesion["rt_api_key_id"]
                else clave
                for clave in sesion["rt_api_keys"]
            ]

            _guardar_claves(claves)

        elif (
            modo == "sesion"
            and codigo == ErrorCode.API_KEY_NOT_FOUND
        ):
            claves = [
                clave
                for clave in sesion["rt_api_keys"]
                if clave.id != sesion["rt_api_key_id"]
            ]

            _guardar_claves(claves)

        elif codigo in {
            ErrorCode.THREAD_NOT_FOUND,
            ErrorCode.THREAD_STATE_LOST,
            ErrorCode.THREAD_BUSY,
            ErrorCode.THREAD_CLOSED,
            ErrorCode.TURN_LIMIT_REACHED,
            ErrorCode.PENDING_APPROVAL,
            ErrorCode.NO_PENDING_APPROVAL,
            ErrorCode.STALE_APPROVAL,
        }:
            sesion["rt_hilo_disponible"] = False

        elif (
            error.status_code >= 500
            and codigo != ErrorCode.SERVER_BUSY
        ):
            sesion["rt_hilo_disponible"] = False

    elif isinstance(
        error,
        (ErrorTransporte, RespuestaIncompatible),
    ):
        sesion["rt_hilo_disponible"] = False

        mensaje += (
            " El estado de la operación no está confirmado. "
            "Inicia una nueva conversación."
        )

    sesion["rt_aviso"] = ("error", mensaje)


def _gestionar_error_historial(error: ErrorCliente) -> None:
    """Gestiona los errores de lectura del historial persistente."""
    _limpiar_historial()

    if isinstance(error, ErrorHTTP):
        codigo = error.error.code

        if codigo in {
            ErrorCode.INVALID_SESSION,
            ErrorCode.SESSION_EXPIRED,
            ErrorCode.USER_INACTIVE,
            ErrorCode.INVALID_API_KEY,
            ErrorCode.API_KEY_INACTIVE,
            ErrorCode.API_KEY_NOT_FOUND,
        }:
            _gestionar_error_operativo(error)
            return

    st.session_state["rt_aviso"] = (
        "error",
        _mensaje_error_cliente(error),
    )


# =========================================================
# CONTROLES DE AUTENTICACIÓN
# =========================================================


def _dibujar_acceso(cliente: ApiClient) -> None:
    """Presenta las modalidades disponibles sin autenticación."""
    st.markdown("## Acceso al asistente")

    if st.button(
        "Continuar como anónimo",
        key="rt_boton_anonimo",
        type="primary",
        use_container_width=True,
    ):
        try:
            _continuar_anonimo(cliente)

        except ErrorCliente as error:
            _gestionar_error_acceso(error)

        else:
            st.rerun()

    st.caption(
        "Acceso Free sin registro. "
        "No incluye imágenes ni historial persistente."
    )

    with st.expander("Iniciar sesión"):
        with st.form(
            "rt_form_login",
            clear_on_submit=True,
        ):
            email = st.text_input("Correo electrónico")
            password = st.text_input("Contraseña", type="password")

            enviado = st.form_submit_button(
                "Iniciar sesión",
                use_container_width=True,
            )

        if enviado:
            try:
                _iniciar_cuenta(cliente, email, password)

            except ValueError:
                st.error("Comprueba los datos introducidos.")

            except ErrorCliente as error:
                _gestionar_error_acceso(error)

            else:
                st.rerun()

    with st.expander("Crear cuenta"):
        with st.form("rt_form_registro", clear_on_submit=True):
            email = st.text_input("Correo electrónico")
            password = st.text_input("Contraseña", type="password")
            confirmacion = st.text_input("Repetir contraseña", type="password")

            st.caption(
                "Mínimo 12 caracteres, sin espacios "
                "y hasta 72 bytes."
            )

            enviado = st.form_submit_button(
                "Registrarse",
                use_container_width=True,
            )

        if enviado:
            if password != confirmacion:
                st.error("Las contraseñas no coinciden.")

            else:
                try:
                    _registrar_cuenta(cliente, email, password, confirmacion)

                except ValueError:
                    st.error("Comprueba el email y la contraseña.")

                except ErrorCliente as error:
                    _gestionar_error_acceso(error)

                else:
                    st.success("Cuenta creada. Ya puedes iniciar sesión.")

    with st.expander("Utilizar una API key"):
        with st.form("rt_form_api_key", clear_on_submit=True):
            secreto = st.text_input("API key original", type="password")

            enviado = st.form_submit_button(
                "Acceder",
                use_container_width=True,
            )

        if enviado:
            try:
                _acceder_api_key(cliente, secreto)

            except ValueError:
                st.error("Comprueba la API key introducida.")

            except ErrorCliente as error:
                _gestionar_error_acceso(error)

            else:
                st.rerun()


def _etiqueta_clave(clave: ApiKeyOut) -> str:
    """Genera una etiqueta pública para seleccionar una clave."""
    estado = "Activa" if clave.is_active else "Inactiva"

    return (
        f"{clave.role.value.upper()} · "
        f"{estado} · {str(clave.id)[:8]}"
    )


def _dibujar_gestion_claves(cliente: ApiClient) -> None:
    """Presenta la gestión de credenciales de una cuenta."""
    st.markdown("### Mis API keys")

    if st.button(
        "Actualizar claves",
        key="rt_actualizar_claves",
        use_container_width=True,
    ):
        try:
            _actualizar_claves(cliente)

        except ErrorCliente as error:
            _gestionar_error_acceso(error)

    with st.expander("Generar API key"):
        with st.form("rt_form_emitir_clave"):
            role = st.selectbox(
                "Tipo de API key",
                options=[ApiKeyRole.FREE, ApiKeyRole.USER],
                format_func=lambda valor: valor.value.upper(),
            )

            st.caption("La emisión de claves User está sujeta a autorización.")

            enviado = st.form_submit_button(
                "Generar clave",
                use_container_width=True,
            )

        if enviado:
            try:
                resultado = _emitir_clave(cliente, role)

            except ErrorCliente as error:
                _gestionar_error_acceso(error)

                if (
                    isinstance(
                        error,
                        (ErrorTransporte, RespuestaIncompatible),
                    )
                    or (
                        isinstance(error, ErrorHTTP)
                        and error.status_code >= 500
                    )
                ):
                    st.warning(
                        "La clave podría haberse emitido. "
                        "Actualiza el listado antes de volver "
                        "a solicitar otra."
                    )

            else:
                st.success("API key generada correctamente.")

                st.warning(
                    "Copia el secreto ahora. "
                    "No podrás recuperarlo posteriormente."
                )

                st.code(resultado.api_key, language=None)

    claves = [
        clave
        for clave in st.session_state["rt_api_keys"]
        if clave.deleted_at is None
    ]

    if not claves:
        st.info(
            "Actualiza el listado para consultar tus claves "
            "o genera una nueva."
        )

        return

    seleccionada = _clave_seleccionada()

    if seleccionada is not None:
        st.caption(
            f"Selección actual: "
            f"{_etiqueta_clave(seleccionada)}"
        )

        if not seleccionada.is_active:
            st.warning(
                "Esta clave está inactiva. "
                "Solo permite consultar el historial autorizado."
            )

    opciones = {clave.id: clave for clave in claves}

    with st.form("rt_form_seleccionar_clave"):
        api_key_id = st.selectbox(
            "Seleccionar credencial",
            options=list(opciones),
            index=None,
            format_func=lambda identificador: _etiqueta_clave(
                opciones[identificador]
            ),
            placeholder="Selecciona una API key",
        )

        enviado = st.form_submit_button(
            "Confirmar selección",
            use_container_width=True,
        )

    if enviado:
        if api_key_id is None:
            st.error("Selecciona una API key.")

        else:
            try:
                _seleccionar_clave(cliente, api_key_id)

            except ErrorCliente as error:
                _gestionar_error_acceso(error)

            else:
                st.rerun()


def _dibujar_cambio_password(cliente: ApiClient) -> None:
    """Presenta el formulario de cambio de contraseña."""
    with st.expander("Cambiar contraseña"):
        with st.form("rt_form_password", clear_on_submit=True):
            actual = st.text_input("Contraseña actual", type="password")
            nueva = st.text_input("Nueva contraseña", type="password")
            confirmacion = st.text_input(
                "Repetir nueva contraseña",
                type="password",
            )

            enviado = st.form_submit_button(
                "Cambiar contraseña",
                use_container_width=True,
            )

        if not enviado:
            return

        if nueva != confirmacion:
            st.error("Las contraseñas no coinciden.")

            return

        try:
            _cambiar_password(cliente, actual, nueva, confirmacion)

        except ValueError:
            st.error("Comprueba las contraseñas introducidas.")

        except ErrorCliente as error:
            incierto = (
                isinstance(
                    error,
                    (ErrorTransporte, RespuestaIncompatible),
                )
                or (
                    isinstance(error, ErrorHTTP)
                    and error.status_code >= 500
                )
            )

            if incierto:
                _limpiar_autenticacion()

                st.session_state["rt_aviso"] = (
                    "error",
                    "No se ha podido confirmar el cambio de "
                    "contraseña. Inicia sesión nuevamente.",
                )

                st.rerun()

            _gestionar_error_acceso(error)

        else:
            st.session_state["rt_aviso"] = (
                "success",
                "Contraseña modificada. Inicia sesión nuevamente.",
            )

            st.rerun()

def _dibujar_cuenta(cliente: ApiClient) -> None:
    """Presenta el perfil y las operaciones de cuenta."""
    usuario = st.session_state["rt_usuario"]

    st.markdown("### Cuenta")

    if usuario is not None:
        st.write(usuario.email)

    if st.button(
        "Actualizar perfil",
        key="rt_actualizar_usuario",
        use_container_width=True,
    ):
        try:
            _actualizar_usuario(cliente)

        except ErrorCliente as error:
            _gestionar_error_acceso(error)

        else:
            st.rerun()

    _dibujar_gestion_claves(cliente)
    _dibujar_cambio_password(cliente)

def _dibujar_cierre_acceso(cliente: ApiClient) -> None:
    """Permite finalizar la identidad activa."""
    modo = st.session_state["rt_modo_acceso"]

    etiqueta = (
        "Cerrar sesión"
        if modo == "sesion"
        else "Finalizar acceso"
    )

    if not st.button(
        etiqueta,
        key="rt_cerrar_acceso",
        use_container_width=True,
    ):
        return

    try:
        _cerrar_sesion(cliente)

    except ErrorCliente:
        st.session_state["rt_aviso"] = (
            "info",
            "Acceso local finalizado. No se ha podido "
            "confirmar el cierre remoto de la sesión.",
        )

    else:
        st.session_state["rt_aviso"] = (
            "success",
            "Acceso finalizado correctamente.",
        )

    st.rerun()

def _dibujar_autenticacion(cliente: ApiClient) -> None:
    """Presenta los controles correspondientes a la identidad."""
    sesion = st.session_state
    modo = sesion["rt_modo_acceso"]

    if modo is None:
        _dibujar_acceso(cliente)

        return

    if modo == "sesion":
        _dibujar_cuenta(cliente)

    elif modo == "anonimo":
        st.markdown("### Acceso anónimo")

    elif modo == "original":
        st.markdown("### Acceso mediante API key")

    rol = sesion["rt_rol"]

    if rol is not None:
        st.caption(f"Rol de acceso: {rol.value.upper()}")

    if modo == "sesion" and sesion["rt_api_key_id"] is None:
        st.info("Selecciona una API key para utilizar el asistente.")

    _dibujar_cierre_acceso(cliente)

    st.divider()


# =========================================================
# ENTRADAS E IMÁGENES
# =========================================================


def _motivo_bloqueo_consulta() -> str | None:
    """Determina si la conversación admite una nueva consulta."""
    sesion = st.session_state
    estado = _estado()

    if sesion["rt_peticion_en_curso"]:
        return "Existe una petición en curso."

    if _credenciales_asistente() is None:
        return "Necesitas una credencial activa."

    if not sesion["rt_hilo_disponible"]:
        return "El hilo no está disponible. Inicia otro."

    if estado is not None:
        if estado.pendiente_hitl:
            return "Debes resolver primero la aprobación pendiente."

        if estado.done:
            return "La conversación ha finalizado."

        if estado.turnos_consumidos >= MAX_TURNS_DEFAULT:
            return "Se ha alcanzado el límite de turnos."

    return None


def _permite_imagen() -> bool:
    """Comprueba la disponibilidad local de consultas multimodales."""
    return (
        _credenciales_asistente() is not None
        and st.session_state["rt_rol"] in {ApiKeyRole.USER, ApiKeyRole.ADMIN}
    )


def _ubicacion() -> UbicacionIn | None:
    """Construye las coordenadas expresamente autorizadas."""
    sesion = st.session_state

    if not sesion["rt_usar_ubicacion"]:
        return None

    latitud = sesion["rt_latitud"]
    longitud = sesion["rt_longitud"]

    if latitud is None or longitud is None:
        raise ValueError("Debes introducir ambas coordenadas.")

    return UbicacionIn(latitud=latitud, longitud=longitud)


def _guardar_imagen(archivo: Any) -> Path | None:
    """Valida el archivo y lo coloca temporalmente dentro de assets/."""
    if archivo is None:
        return None

    if archivo.size > IMAGE_MAX_BYTES:
        raise ValueError("La imagen supera el límite de 5 MiB.")

    contenido = archivo.getvalue()
    if not contenido or len(contenido) > IMAGE_MAX_BYTES:
        raise ValueError("La imagen está vacía o supera el tamaño permitido.")

    try:
        with Image.open(BytesIO(contenido)) as imagen:
            formato = imagen.format
            if formato not in IMAGE_ALLOWED_FORMATS:
                raise ValueError("Solo se admiten imágenes JPEG o PNG.")
            if imagen.width * imagen.height > IMAGE_MAX_PIXELS:
                raise ValueError("La imagen supera los 16 megapíxeles.")
            imagen.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("El archivo no es una imagen válida.") from exc

    extension = ".png" if formato == "PNG" else ".jpg"
    directorio = ASSETS_DIR / ".streamlit_temporal"
    directorio.mkdir(parents=True, exist_ok=True)
    ruta = directorio / f"{uuid4().hex}{extension}"
    ruta.write_bytes(contenido)
    return ruta


def _limpiar_imagen(ruta: Path | None) -> None:
    """Elimina la copia temporal sin afectar los ejemplos del repositorio."""
    if ruta is not None:
        try:
            ruta.unlink(missing_ok=True)
        except OSError:
            pass


def _datos_geograficos(estado: EstadoProducto) -> list[dict[str, Any]]:
    """Conserva resultados reales de la herramienta geográfica."""
    resultados = []
    for evidencia in estado.get("evidencias", []):
        if evidencia.get("herramienta") != "buscar_puntos_limpios_cercanos":
            continue
        datos = evidencia.get("datos")
        if isinstance(datos, dict):
            resultados.append(deepcopy(datos))
    return resultados


def _instantanea_respuesta(resultado: AskOut) -> dict[str, Any]:
    """Construye la representación visual de una respuesta pública."""
    datos = resultado.model_dump(mode="json")

    decision = None

    if resultado.plan_aprobado is True:
        decision = "aprobado"

    elif resultado.plan_aprobado is False:
        decision = "rechazado"

    return {
        "rol": "assistant",
        "texto": datos["respuesta"],
        "plan": datos["plan"],
        "fuentes": datos["fuentes"],
        "geografia": datos["geografia"],
        "limitaciones": datos["limitaciones"],
        "evidencia": datos["estado_evidencia"],
        "abstencion": datos["abstencion"],
        "motivo": datos["motivo"],
        "error": None,
        "decision": decision,
        "approval_id": datos["approval_id"],
    }


def _registrar_respuesta(resultado: AskOut) -> None:
    """Conserva una instantánea pública del resultado recibido."""
    st.session_state["rt_mensajes"].append(
        _instantanea_respuesta(resultado)
    )


def _registrar_decision(
    approval_id: str,
    resultado: AskOut,
) -> None:
    """Actualiza la propuesta visual resuelta por el backend."""
    mensajes = st.session_state["rt_mensajes"]

    for registro in reversed(mensajes):
        if (
            registro["rol"] != "assistant"
            or registro.get("approval_id") != approval_id
            or registro.get("decision") is not None
        ):
            continue

        if resultado.plan_aprobado is True:
            registro.update(_instantanea_respuesta(resultado))

        else:
            registro["decision"] = "rechazado"
            registro["respuesta_decision"] = resultado.respuesta

        return

    _registrar_respuesta(resultado)



def _consultar(
    cliente: ApiClient,
    mensaje: str,
    archivo: Any = None,
) -> None:
    """Envía una consulta textual o multimodal mediante HTTP."""
    sesion = st.session_state
    motivo = _motivo_bloqueo_consulta()

    if motivo is not None:
        sesion["rt_aviso"] = ("error", motivo)
        return

    credenciales = _credenciales_asistente()

    if credenciales is None:
        return

    if archivo is not None and not _permite_imagen():
        sesion["rt_aviso"] = (
            "error",
            "Tu credencial no permite consultar imágenes.",
        )
        return

    try:
        solicitud = AskIn(
            pregunta=mensaje.strip(),
            thread_id=sesion["rt_thread_id"],
            auto_aprobar=False,
            ubicacion=_ubicacion(),
            max_steps=sesion["rt_max_steps"],
        )

        solicitud.pregunta_validada()

    except ValueError:
        sesion["rt_aviso"] = (
            "error",
            "Comprueba la pregunta y los parámetros de consulta.",
        )
        return

    sesion["rt_peticion_en_curso"] = True

    try:
        if archivo is None:
            resultado = cliente.ask(
                solicitud,
                **credenciales,
            )

        else:
            resultado = cliente.ask_image(
                solicitud,
                archivo.name,
                archivo.getvalue(),
                archivo.type,
                **credenciales,
            )

        if (
            solicitud.thread_id is not None
            and resultado.thread_id != solicitud.thread_id
        ):
            raise RespuestaIncompatible(200)

        if resultado.plan_aprobado is not None:
            raise RespuestaIncompatible(200)

    except ErrorCliente as error:
        _gestionar_error_operativo(error)
        return

    finally:
        sesion["rt_peticion_en_curso"] = False

        if archivo is not None:
            sesion["rt_version_imagen"] += 1

    _actualizar_estado(resultado)

    sesion["rt_mensajes"].append({
        "rol": "user",
        "texto": solicitud.pregunta,
        "imagen": (
            archivo.name
            if archivo is not None
            else None
        ),
    })

    _registrar_respuesta(resultado)


def _puede_resolver_hitl() -> bool:
    """Comprueba si existe una propuesta resoluble."""
    sesion = st.session_state
    estado = _estado()

    return (
        _credenciales_asistente() is not None
        and not sesion["rt_peticion_en_curso"]
        and sesion["rt_hilo_disponible"]
        and estado is not None
        and estado.pendiente_hitl
        and estado.thread_id is not None
        and estado.thread_id == sesion["rt_thread_id"]
        and estado.approval_id is not None
        and estado.plan_aprobado is None
        and not estado.done
        and estado.error is None
    )



def _resolver_hitl(
    cliente: ApiClient,
    aprobado: bool,
) -> None:
    """Envía una decisión humana y confirma su resultado mediante HTTP."""
    sesion = st.session_state

    if not _puede_resolver_hitl():
        sesion["rt_aviso"] = (
            "error",
            "No existe una propuesta disponible para resolver.",
        )
        return

    estado = _estado()
    credenciales = _credenciales_asistente()

    if estado is None or credenciales is None:
        return

    try:
        solicitud = ApproveIn(
            thread_id=estado.thread_id,
            approval_id=estado.approval_id,
            aprobado=aprobado,
        )

    except ValueError:
        sesion["rt_aviso"] = (
            "error",
            "La decisión no cumple el contrato esperado.",
        )
        return

    sesion["rt_peticion_en_curso"] = True

    try:
        resultado = cliente.approve(solicitud, **credenciales)

        if (
            resultado.thread_id != solicitud.thread_id
            or resultado.plan_aprobado is not aprobado
            or resultado.pendiente_hitl
            or resultado.approval_id is not None
            or resultado.done is not aprobado
            or resultado.turnos_consumidos
            != estado.turnos_consumidos
        ):
            raise RespuestaIncompatible(200)

    except ErrorCliente as error:
        _gestionar_error_operativo(error)
        return

    finally:
        sesion["rt_peticion_en_curso"] = False

    _actualizar_estado(resultado)

    _registrar_decision(solicitud.approval_id, resultado)

    if resultado.plan_aprobado:
        sesion["rt_aviso"] = (
            "success",
            "Plan aprobado y conversación finalizada. "
            "La aprobación no ejecuta acciones físicas.",
        )

    elif resultado.turnos_consumidos >= MAX_TURNS_DEFAULT:
        sesion["rt_aviso"] = (
            "info",
            "Plan rechazado. Se ha alcanzado el límite de "
            "turnos. Inicia una nueva conversación.",
        )

    else:
        sesion["rt_aviso"] = (
            "info",
            "Plan rechazado. Puedes reformular tu consulta.",
        )



# =========================================================
# VISUALIZACIÓN DE RESULTADOS
# =========================================================



def _mostrar_fuentes(fuentes: list[dict[str, Any]]) -> None:
    """Presenta las referencias documentales devueltas por la API."""
    with st.expander(f"Fuentes documentales ({len(fuentes)})"):
        if not fuentes:
            st.caption("Esta respuesta no contiene citas documentales RAG.")
            return

        for fuente in fuentes:
            st.text(f"[{fuente['chunk_id']}] {fuente['source']}")

            if fuente["rol"] is not None:
                st.caption(f"Especialista: {fuente['rol']}")

            if fuente["url"] is not None:
                st.link_button("Consultar fuente", fuente["url"])




def _mostrar_geografia(
    resultados: list[dict[str, Any]],
) -> None:
    """Representa los resultados geográficos públicos de la API."""
    for indice, resultado in enumerate(resultados, start=1):
        puntos = resultado["puntos"]
        procedencia = resultado["fuente"]
        cantidad = resultado["total_encontrados"]

        with st.expander(
            f"Puntos limpios · búsqueda {indice} "
            f"({cantidad} coincidencias)",
            expanded=False,
        ):
            st.caption(
                f"Tipo solicitado: {resultado['tipo_solicitado']} · "
                f"Radio: {resultado['radio_metros']} m"
            )

            if procedencia == "corpus_local":
                st.warning(
                    "Resultados del corpus local, potencialmente "
                    "desactualizados. No corresponden a una "
                    "consulta en tiempo real."
                )

            else:
                st.caption("Procedencia: servicio geográfico municipal.")

            if resultado["aviso"]:
                st.info(resultado["aviso"])

            if not puntos:
                st.info(
                    "No se encontraron puntos limpios "
                    "en el radio consultado."
                )
                continue

            st.caption(
                f"Mostrando {len(puntos)} de {cantidad} registros. "
                "Distancias en línea recta."
            )

            filas = [
                {
                    "Tipo": punto["tipo"],
                    "Dirección": punto["direccion"],
                    "Distrito": punto["distrito"] or "—",
                    "Distancia (m)": punto["distancia_metros"],
                    "Día": punto["dia_semana"] or "—",
                    "Apertura": punto["horario_apertura"] or "—",
                    "Cierre": punto["horario_cierre"] or "—",
                    "Turno": punto["turno"] or "—",
                }
                for punto in puntos
            ]

            st.dataframe(
                pd.DataFrame(filas),
                hide_index=True,
                use_container_width=True,
            )

            st.caption(
                "Los horarios publicados no garantizan "
                "la apertura actual de las instalaciones."
            )

            if st.session_state["rt_mostrar_mapa"]:
                coordenadas = [
                    {
                        "lat": punto["latitud"],
                        "lon": punto["longitud"],
                    }
                    for punto in puntos
                ]

                st.map(pd.DataFrame(coordenadas))

            st.caption(
                "La tabla y el mapa representan resultados "
                "de proximidad, no necesariamente todas las "
                "recomendaciones de la respuesta."
            )




def _mostrar_chat() -> None:
    """Representa las interacciones visibles de la sesión activa."""
    for registro in st.session_state["rt_mensajes"]:
        rol = registro["rol"]

        with st.chat_message(rol, avatar="♻️" if rol == "assistant" else "👤"):
            st.markdown(registro["texto"], unsafe_allow_html=False)

            if rol == "user":
                if registro.get("imagen"):
                    st.caption(f"Imagen adjunta: {registro['imagen']}")

                continue

            if registro["evidencia"]:
                abstencion = "sí" if registro["abstencion"] else "no"

                st.caption(
                    f"Evidencia: {registro['evidencia']} · "
                    f"Abstención: {abstencion}"
                )

            if registro["motivo"]:
                st.caption(f"Motivo: {registro['motivo']}")

            if registro["limitaciones"]:
                with st.expander("Limitaciones de la respuesta"):
                    for limitacion in registro["limitaciones"]:
                        st.write(f"• {limitacion}")

            decision = registro["decision"]

            if registro["plan"]:
                titulos = {
                    "aprobado": "Plan aprobado",
                    "rechazado": "Propuesta rechazada",
                }

                titulo = titulos.get(decision, "Plan sujeto a revisión humana")

                st.markdown(f"**{titulo}**")

                for numero, paso in enumerate(registro["plan"], start=1):
                    st.write(f"{numero}. {paso}")

            if decision == "aprobado":
                st.success("Plan aprobado; conversación finalizada.")

            elif decision == "rechazado":
                st.warning("Plan rechazado.")

                if registro.get("respuesta_decision"):
                    st.markdown(
                        registro["respuesta_decision"],
                        unsafe_allow_html=False,
                    )

            elif registro["approval_id"] is not None:
                if _puede_resolver_hitl():
                    st.caption("Propuesta sujeta a decisión humana.")

                else:
                    st.caption("Propuesta sin resolución confirmada.")

            if registro["fuentes"]:
                _mostrar_fuentes(registro["fuentes"])

            if registro["geografia"]:
                _mostrar_geografia(registro["geografia"])


def _etiqueta_conversacion(
    conversacion: ConversationOut,
) -> str:
    """Construye una referencia visual de la conversación."""
    fecha = conversacion.created_at.strftime(
        "%d/%m/%Y · %H:%M UTC"
    )

    return (
        f"{fecha} · "
        f"{conversacion.thread_id[:8]}"
    )


def _mostrar_mensajes_persistidos(
    mensajes: list[MessageOut],
) -> None:
    """Representa los mensajes SQL sin reconstruir el estado."""
    if not mensajes:
        st.info(
            "Esta conversación todavía no contiene "
            "turnos persistidos."
        )
        return

    for mensaje in mensajes:
        rol = mensaje.role.value

        with st.chat_message(
            rol,
            avatar="♻️" if rol == "assistant" else "👤",
        ):
            st.markdown(
                mensaje.content,
                unsafe_allow_html=False,
            )

            st.caption(
                mensaje.created_at.strftime(
                    "%d/%m/%Y · %H:%M:%S UTC"
                )
            )



def _mostrar_historial_persistente(cliente: ApiClient) -> None:
    """Presenta la consulta autorizada del historial SQL."""
    if _credenciales_historial() is None:
        return

    sesion = st.session_state

    with st.expander("Historial de conversaciones"):
        st.caption(
            "Historial persistente de solo lectura. "
            "No modifica la conversación activa."
        )

        if st.button(
            "Actualizar historial",
            key="rt_actualizar_historial",
            use_container_width=True,
        ):
            try:
                _actualizar_historial(cliente)

            except ErrorCliente as error:
                _gestionar_error_historial(error)
                st.rerun()

        conversaciones = sesion["rt_historial"]

        if not conversaciones:
            st.info(
                "No hay conversaciones cargadas. "
                "Actualiza el historial para consultarlas."
            )
            return

        opciones = {
            conversacion.thread_id: conversacion
            for conversacion in conversaciones
        }

        with st.form("rt_form_historial"):
            identificador = st.selectbox(
                "Conversación",
                options=list(opciones),
                index=None,
                format_func=lambda valor: (
                    _etiqueta_conversacion(opciones[valor])
                ),
                placeholder="Selecciona una conversación",
            )

            enviado = st.form_submit_button(
                "Consultar conversación",
                use_container_width=True,
            )

        if enviado:
            if identificador is None:
                st.error("Selecciona una conversación.")

            else:
                try:
                    _consultar_historial(cliente, UUID(identificador))

                except ErrorCliente as error:
                    _gestionar_error_historial(error)
                    st.rerun()

        conversacion = sesion["rt_historial_hilo"]

        if conversacion is None:
            return

        st.divider()

        st.markdown("#### Conversación seleccionada")

        st.text(conversacion.thread_id)

        st.caption(_etiqueta_conversacion(conversacion))

        _mostrar_mensajes_persistidos(sesion["rt_historial_mensajes"])

        st.caption(
            "El historial puede diferir del chat de sesión. "
            "Solo contiene los mensajes persistidos por el backend."
        )


def _mostrar_diagnostico(estado: AskOut | None) -> None:
    """Representa exclusivamente el estado público del asistente."""
    sesion = st.session_state

    if not sesion["rt_mostrar_debug"]:
        return

    with st.expander("Diagnóstico técnico", expanded=False):
        st.markdown("**Estado operativo local**")

        st.json({
            "thread_id": sesion["rt_thread_id"],
            "hilo_disponible": sesion["rt_hilo_disponible"],
            "peticion_en_curso": sesion["rt_peticion_en_curso"],
        })

        if estado is None:
            st.caption("Todavía no existe una respuesta confirmada.")
            return

        st.markdown("**Última respuesta pública**")

        st.json({
            "thread_id": estado.thread_id,
            "turnos_consumidos": estado.turnos_consumidos,
            "estado_evidencia": estado.estado_evidencia,
            "abstencion": estado.abstencion,
            "pendiente_hitl": estado.pendiente_hitl,
            "plan_aprobado": estado.plan_aprobado,
            "done": estado.done,
            "fuentes": len(estado.fuentes),
            "busquedas_geograficas": len(estado.geografia),
        })

        st.caption(
            "El diagnóstico representa el contrato público "
            "del servicio, no las trazas internas de LangGraph."
        )


# =========================================================
# LAYOUT Y ACCIONES
# =========================================================


def _dibujar_sidebar() -> Any:
    """Devuelve el adjunto vigente; los parámetros no alteran config.py."""
    estado = _estado()
    with st.sidebar:
        if estado["pendiente_hitl"] and not estado["error"]:
            st.markdown("### Decisión humana · HITL")
            st.caption("Revisa el plan antes de aprobar o rechazar.")
            aceptar, rechazar = st.columns(2)
            if aceptar.button(
                "Aprobar", key="rt_sidebar_aprobar",
                type="primary", use_container_width=True,
            ):
                _resolver_hitl(True)
                st.rerun()
            if rechazar.button(
                "Rechazar", key="rt_sidebar_rechazar",
                use_container_width=True,
            ):
                _resolver_hitl(False)
                st.rerun()
            st.divider()

        st.markdown("## Sesión")
        st.caption(f"Hilo: `{st.session_state.rt_thread_id[:12]}…`")
        if st.button(
            "Nueva conversación",
            use_container_width=True,
            type="primary",
        ):
            _nueva_conversacion()
            st.rerun()

        st.markdown("### Límites de conversación")
        st.slider(
            "Máximo de turnos",
            min_value=1,
            max_value=MAX_TURNS_LIMIT,
            key="rt_max_turns",
            disabled=estado["turnos_consumidos"] > 0,
            help="Solo se puede cambiar antes del primer mensaje "
            "o al crear una nueva conversación.",
        )
        st.slider(
            "Rondas LLM por especialista",
            min_value=1,
            max_value=MAX_STEPS_LIMIT,
            key="rt_max_steps",
            disabled=estado["pendiente_hitl"] or estado["done"],
            help="Es el límite por especialista para el próximo turno. "
            "Un valor menor reduce exploración y consumo potencial.",
        )
        if estado["turnos_consumidos"] == 0:
            estado["max_turns"] = st.session_state.rt_max_turns

        st.divider()
        st.markdown("### Ubicación voluntaria")
        st.checkbox(
            "Aportar coordenadas",
            key="rt_usar_ubicacion",
            help="No se lee GPS ni se deduce tu ubicación. "
            "Debes habilitar expresamente esta opción.",
        )
        if st.session_state.rt_usar_ubicacion:
            st.number_input(
                "Latitud",
                min_value=float(GEO_MIN_LATITUDE),
                max_value=float(GEO_MAX_LATITUDE),
                format="%.6f",
                key="rt_latitud",
            )
            st.number_input(
                "Longitud",
                min_value=float(GEO_MIN_LONGITUDE),
                max_value=float(GEO_MAX_LONGITUDE),
                format="%.6f",
                key="rt_longitud",
            )
            st.caption(
                "Los valores iniciales son solo un ejemplo: centro "
                "de Madrid. Introduce las coordenadas que quieras usar."
            )

        st.divider()
        st.markdown("### Imagen para la siguiente consulta")
        archivo = st.file_uploader(
            "Adjuntar imagen de un residuo",
            type=["jpg", "jpeg", "png"],
            key=f"rt_imagen_{st.session_state.rt_version_imagen}",
            help="JPEG/PNG de hasta 5 MiB y 16 megapíxeles.",
        )
        if archivo is not None:
            st.image(archivo, caption=archivo.name)
            st.caption(
                "El archivo se utiliza en la siguiente consulta; "
                "su copia temporal se elimina al terminar."
            )

        st.divider()
        st.markdown("### Visualización")
        st.checkbox("Mostrar mapas", key="rt_mostrar_mapa")
        st.checkbox("Mostrar depuración", key="rt_mostrar_debug")
        st.caption(
            "Los límites ajustables se envían al orquestador. "
            "No se cambian credenciales, modelos ni reglas de seguridad."
        )
        st.caption(
            "Memoria de conversaciones solo durante la ejecución "
            "del servidor (MemorySaver)."
        )
    return archivo


def _dibujar_hitl(cliente: ApiClient) -> None:
    """Presenta las decisiones disponibles para la propuesta activa."""
    if not _puede_resolver_hitl():
        return

    st.markdown("### Revisión humana del plan")

    st.info(
        "Aprobar registra la aceptación y finaliza el hilo. "
        "No ejecuta acciones externas. Rechazar permite "
        "reformular si quedan turnos disponibles."
    )

    aceptar, rechazar = st.columns(2)

    if aceptar.button(
        "Aprobar plan",
        type="primary",
        use_container_width=True,
        key="rt_aprobar",
    ):
        _resolver_hitl(cliente, True)
        st.rerun()

    if rechazar.button(
        "Rechazar plan",
        use_container_width=True,
        key="rt_rechazar",
    ):
        _resolver_hitl(cliente, False)
        st.rerun()


def main() -> None:
    """Muestra el chat y procesa solamente interacciones explícitas."""
    _iniciar_sesion()
    archivo = _dibujar_sidebar()
    estado = _estado()

    st.markdown(ESTILOS, unsafe_allow_html=True)
    st.markdown(
        '<div class="rt-hero">'
        '<div class="rt-eyebrow">MADRID · RESIDUOS Y PUNTOS LIMPIOS</div>'
        '<h1>♻️ ReciclaTIA</h1>'
        '<p>Asistente multiagente con búsqueda documental, '
        'localización de puntos limpios y revisión humana.</p>'
        '</div>',
        unsafe_allow_html=True,
    )
    izquierda, medio, derecha = st.columns(3)
    izquierda.metric(
        "Turnos utilizados",
        f"{estado['turnos_consumidos']}/{estado['max_turns']}",
    )
    medio.metric("Herramientas (turno)", estado["tool_calls_turno"])
    if estado.get("error"):
        situacion = "Error"
    elif estado["pendiente_hitl"]:
        situacion = "Revisión HITL"
    elif estado["done"]:
        situacion = "Finalizado"
    else:
        situacion = "Disponible"
    derecha.metric("Estado", situacion)

    _mostrar_aviso()
    if not st.session_state.rt_mensajes:
        st.markdown("#### ¿Qué necesitas reciclar?")
        st.write(
            "Describe un objeto, pregunta por un punto limpio o "
            "adjunta una fotografía desde la barra lateral."
        )
        columnas = st.columns(3)
        for indice, ejemplo in enumerate(EJEMPLOS):
            if columnas[indice].button(
                ejemplo, key=f"rt_ejemplo_{indice}",
                use_container_width=True,
            ):
                _consultar(ejemplo, archivo)
                st.rerun()

    _mostrar_historial()

    if estado["pendiente_hitl"] and not estado["error"]:
        st.divider()
        st.markdown("### Revisión humana del plan")
        st.info(
            "Aprobar registra la aceptación y finaliza este hilo. "
            "No ejecuta las comprobaciones propuestas ni produce "
            "cambios fuera del sistema. Rechazar permite reformular "
            "tu consulta en el mismo hilo."
        )
        aceptar, rechazar = st.columns(2)
        if aceptar.button(
            "Aprobar plan", type="primary",
            use_container_width=True, key="rt_aprobar",
        ):
            _resolver_hitl(True)
            st.rerun()
        if rechazar.button(
            "Rechazar plan", use_container_width=True,
            key="rt_rechazar",
        ):
            _resolver_hitl(False)
            st.rerun()

    if estado["done"]:
        st.success(
            "Conversación finalizada. Usa «Nueva conversación» "
            "para realizar otra consulta."
        )
    elif estado.get("error") and not estado["pendiente_hitl"]:
        st.warning(
            "Este turno sufrió un fallo técnico. Si el checkpoint "
            "quedó incompleto, inicia una nueva conversación."
        )
    elif estado["turnos_consumidos"] >= estado["max_turns"]:
        st.warning("Límite de turnos alcanzado. Inicia otro hilo.")

    _mostrar_diagnostico(estado)

    bloqueado = (
        estado["pendiente_hitl"]
        or estado["done"]
        or estado["turnos_consumidos"] >= estado["max_turns"]
    )
    entrada = st.chat_input(
        "Escribe tu consulta sobre reciclaje en Madrid...",
        disabled=bloqueado,
        max_chars=500,
    )
    if entrada and entrada.strip():
        _consultar(entrada.strip(), archivo)
        st.rerun()

    st.caption(
        "Información limitada a Madrid ciudad y a las fuentes "
        "disponibles. La proximidad es en línea recta; los horarios "
        "publicados no garantizan apertura real."
    )


if __name__ == "__main__":
    main()
