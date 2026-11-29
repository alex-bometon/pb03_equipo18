"""Punto de entrada del backend HTTP de ReciclaTÍA."""

from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager
from typing import Annotated
from uuid import UUID
from functools import partial

from fastapi import Depends, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.engine import Engine
from sqlmodel import Session
from starlette.datastructures import State

from api.auth_service import (
    bootstrap_admin_api_key,
    change_password,
    delete_api_key_credential,
    delete_user_account,
    get_admin_api_key,
    get_admin_user,
    get_user_profile,
    issue_admin_api_key,
    issue_anonymous_api_key,
    issue_user_api_key,
    list_admin_api_keys,
    list_admin_users,
    login_user,
    logout_user,
    register_user,
    update_api_key_status,
    update_user_status,
)
from api.config import ApiSettings, load_settings
from api.dependencies import (
    autorizacion_final,
    convertir_consulta_multimodal,
    coordinar_consulta_multimodal,
    coordinar_consulta_textual,
    coordinar_decision_hitl,
    finalizar_resultado,
    get_admision,
    get_current_user,
    get_current_api_key,
    get_dummy_password_hash,
    get_ejecutor,
    get_engine,
    get_session,
    get_session_store,
    get_session_token,
    get_settings,
    get_rate_limiter,
    list_authorized_threads,
    list_owned_api_keys,
    list_session_threads,
    obtener_origen,
    registrar_uso_api_key,
    registrar_uso_en_sesion,
    require_admin,
    require_api_key_context,
    require_roles,
    require_session_api_key,
    require_session_thread_access,
    require_thread_access,
)
from api.errors import ApiError
from api.error_catalog import ErrorCode
from api.exception_handlers import (
    build_error_responses,
    register_exception_handlers,
)
from api.mappers import (
    to_api_key_out,
    to_conversation_out,
    to_message_out,
)
from api.middleware import (
    RequestMiddleware,
    configure_http_logging,
)
from api.rate_limit import (
    SlidingWindowLog,
    crear_limitador,
    limitar_emision_anonima,
    limitar_emision_registrada,
    limitar_login,
    limitar_registro,
)
from api.request_context import AuthContext
from api.schemas import (
    ActiveStatusIn,
    AdminApiKeyCreateIn,
    ApiKeyCreateIn,
    ApiKeyCreatedOut,
    ApiKeyOut,
    ApproveIn,
    AskIn,
    AskOut,
    ConversationOut,
    HealthOut,
    LoginIn,
    LoginOut,
    MessageOut,
    PasswordChangeIn,
    RegisterIn,
    UserOut,
)
from api.security import (
    SessionStore,
    create_dummy_password_hash,
)
from api.service import ControlAdmision, EjecutorAsistente
from config import (
    GEO_MIN_LATITUDE,
    GEO_MAX_LATITUDE,
    GEO_MIN_LONGITUDE,
    GEO_MAX_LONGITUDE,
    MAX_PREGUNTA_CARACTERES,
    MAX_STEPS_LIMIT,
)
from src import db
from src.db import (
    check_database,
    create_db_engine,
    ensure_schema,
)
from src.enums import ApiKeyRole
from src.graph import get_app
from src.observability import configurar_logs_externos
from src.retrieve import comprobar_coleccion


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Gestiona el ciclo de vida del backend."""
    app.state = State()

    settings = load_settings()
    missing = settings.missing_required_settings()

    if missing:
        fields = ", ".join(missing)

        raise RuntimeError(
            f"Configuración imprescindible incompleta: {fields}"
        )

    configure_http_logging(settings.LOG_LEVEL)
    configurar_logs_externos()

    engine = None
    ejecutor = None

    try:
        app.state.settings = settings

        try:
            engine = create_db_engine(
                settings.DATABASE_URL.get_secret_value(),
                pool_size=settings.DB_POOL_SIZE,
                max_overflow=settings.DB_MAX_OVERFLOW,
                pool_timeout=settings.DB_POOL_TIMEOUT_SECONDS,
                connect_timeout=settings.DB_CONNECT_TIMEOUT_SECONDS,
                statement_timeout=settings.DB_STATEMENT_TIMEOUT_SECONDS,
                lock_timeout=settings.DB_LOCK_TIMEOUT_SECONDS,
            )

            check_database(engine)
            ensure_schema(engine)

        except Exception:
            raise RuntimeError(
                "No se ha podido inicializar PostgreSQL."
            ) from None

        app.state.engine = engine

        try:
            bootstrap_admin_api_key(engine, settings)

        except Exception:
            raise RuntimeError(
                "No se ha podido aprovisionar la administración."
            ) from None

        try:
            comprobar_coleccion()

        except Exception:
            raise RuntimeError(
                "No se ha podido inicializar ChromaDB."
            ) from None

        try:
            get_app.cache_clear()
            get_app()

        except Exception:
            raise RuntimeError(
                "No se ha podido inicializar LangGraph."
            ) from None

        try:
            app.state.dummy_password_hash = (
                create_dummy_password_hash(settings.BCRYPT_ROUNDS)
            )

            app.state.session_store = SessionStore(
                ttl_seconds=settings.SESSION_TTL_SECONDS,
            )

            app.state.rate_limiter = crear_limitador(settings)

        except Exception:
            raise RuntimeError(
                "No se ha podido inicializar la seguridad."
            ) from None

        app.state.admision = ControlAdmision(
            settings.AGENT_MAX_WORKERS,
        )

        ejecutor = EjecutorAsistente(
            settings,
            app.state.admision,
            app.state.rate_limiter,
        )

        app.state.ejecutor = ejecutor

        yield

    finally:
        try:
            if ejecutor is not None:
                await run_in_threadpool(ejecutor.cerrar)

        finally:
            try:
                if engine is not None:
                    engine.dispose()

            finally:
                get_app.cache_clear()
                app.state = State()

app = FastAPI(
    title="ReciclaTÍA API",
    description="API REST del asistente de gestión de residuos de Madrid.",
    lifespan=lifespan,
)

register_exception_handlers(app)

app.add_middleware(RequestMiddleware)


# =========================================================
# CONTRATOS DE ERROR DEL ASISTENTE
# =========================================================


ERRORES_ASISTENTE = (
    ErrorCode.API_KEY_REQUIRED,
    ErrorCode.INVALID_API_KEY,
    ErrorCode.INVALID_SESSION,
    ErrorCode.SESSION_EXPIRED,
    ErrorCode.API_KEY_INACTIVE,
    ErrorCode.USER_INACTIVE,
    ErrorCode.INSUFFICIENT_PERMISSIONS,
    ErrorCode.AMBIGUOUS_CREDENTIALS,
    ErrorCode.API_KEY_NOT_FOUND,
    ErrorCode.THREAD_NOT_FOUND,
    ErrorCode.INVALID_THREAD_ID,
    ErrorCode.VALIDATION_ERROR,
    ErrorCode.THREAD_BUSY,
    ErrorCode.THREAD_STATE_LOST,
    ErrorCode.RATE_LIMIT_EXCEEDED,
    ErrorCode.INTERNAL_SERVER_ERROR,
    ErrorCode.SERVICE_NOT_CONFIGURED,
    ErrorCode.SERVICE_UNAVAILABLE,
    ErrorCode.SERVER_BUSY,
    ErrorCode.AGENT_TIMEOUT,
    ErrorCode.BAD_REQUEST,
)

ERRORES_CONSULTA = (
    *ERRORES_ASISTENTE,
    ErrorCode.EMPTY_QUESTION,
    ErrorCode.QUESTION_TOO_LONG,
    ErrorCode.INVALID_LOCATION,
    ErrorCode.INVALID_MAX_STEPS,
    ErrorCode.PENDING_APPROVAL,
    ErrorCode.THREAD_CLOSED,
    ErrorCode.TURN_LIMIT_REACHED,
)

ERRORES_IMAGEN = (
    *ERRORES_CONSULTA,
    ErrorCode.IMAGE_FILE_TOO_LARGE,
    ErrorCode.IMAGE_FORMAT_NOT_ALLOWED,
    ErrorCode.IMAGE_RESOLUTION_EXCEEDED,
    ErrorCode.IMAGE_CORRUPTED,
    ErrorCode.IMAGE_CONTENT_NOT_ALLOWED,
)

ERRORES_APROBACION = (
    *ERRORES_ASISTENTE,
    ErrorCode.NO_PENDING_APPROVAL,
    ErrorCode.STALE_APPROVAL,
)


# =========================================================
# ENDPOINTS DEL ASISTENTE
# =========================================================


@app.post(
    "/ask",
    response_model=AskOut,
    responses=build_error_responses(*ERRORES_CONSULTA),
    tags=["Asistente"],
)
def ask(
    request: Request,
    solicitud: AskIn,
    contexto: Annotated[
        AuthContext, Depends(require_api_key_context)
    ],
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    admision: Annotated[ControlAdmision, Depends(get_admision)],
    ejecutor: Annotated[EjecutorAsistente, Depends(get_ejecutor)],
) -> AskOut:
    """Procesa una consulta textual del asistente."""
    with ExitStack() as recursos:
        resultado, estado = coordinar_consulta_textual(
            engine,
            contexto,
            solicitud,
            admision,
            ejecutor,
            recursos,
            al_admitir=partial(
                registrar_uso_api_key,
                engine,
                request,
                contexto,
                store,
                thread_id=(
                    UUID(solicitud.thread_id)
                    if solicitud.thread_id is not None
                    else None
                ),
            ),
        )

        request.state.thread_id = resultado.thread_id

        return finalizar_resultado(
            engine,
            request,
            contexto,
            store,
            resultado,
            estado,
            admision,
        )
    

@app.post(
    "/approve",
    response_model=AskOut,
    responses=build_error_responses(*ERRORES_APROBACION),
    tags=["Asistente"],
)
def approve(
    request: Request,
    solicitud: ApproveIn,
    contexto: Annotated[
        AuthContext, Depends(require_api_key_context)
    ],
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    admision: Annotated[ControlAdmision, Depends(get_admision)],
    ejecutor: Annotated[EjecutorAsistente, Depends(get_ejecutor)],
) -> AskOut:
    """Aprueba o rechaza una propuesta pendiente de HITL."""
    with ExitStack() as recursos:
        resultado, estado = coordinar_decision_hitl(
            engine,
            contexto,
            solicitud,
            admision,
            ejecutor,
            recursos,
            al_admitir=partial(
                registrar_uso_api_key,
                engine,
                request,
                contexto,
                store,
                thread_id=UUID(solicitud.thread_id),
            ),
        )

        request.state.thread_id = resultado.thread_id

        return finalizar_resultado(
            engine,
            request,
            contexto,
            store,
            resultado,
            estado,
            admision,
        )
    
CONTRATO_MULTIPART = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["imagen", "pregunta"],
                    "additionalProperties": False,
                    "properties": {
                        "imagen": {
                            "type": "string",
                            "format": "binary",
                        },
                        "pregunta": {
                            "type": "string",
                            "maxLength": MAX_PREGUNTA_CARACTERES,
                        },
                        "thread_id": {
                            "type": "string",
                            "format": "uuid",
                        },
                        "auto_aprobar": {
                            "type": "boolean",
                            "default": True,
                        },
                        "latitud": {
                            "type": "number",
                            "minimum": GEO_MIN_LATITUDE,
                            "maximum": GEO_MAX_LATITUDE,
                        },
                        "longitud": {
                            "type": "number",
                            "minimum": GEO_MIN_LONGITUDE,
                            "maximum": GEO_MAX_LONGITUDE,
                        },
                        "max_steps": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": MAX_STEPS_LIMIT,
                        },
                    },
                },
            },
        },
    },
}


@app.post(
    "/ask/image",
    response_model=AskOut,
    responses=build_error_responses(*ERRORES_IMAGEN),
    openapi_extra=CONTRATO_MULTIPART,
    tags=["Asistente"],
)
async def ask_image(
    request: Request,
    contexto: Annotated[
        AuthContext, Depends(require_api_key_context)
    ],
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
    admision: Annotated[ControlAdmision, Depends(get_admision)],
    ejecutor: Annotated[EjecutorAsistente, Depends(get_ejecutor)],
) -> AskOut:
    """Procesa una consulta que incorpora una imagen."""
    with ExitStack() as recursos:
        async with request.form() as formulario:
            solicitud, imagen = convertir_consulta_multimodal(
                formulario,
            )

            resultado, estado = await coordinar_consulta_multimodal(
                engine,
                contexto,
                solicitud,
                imagen,
                settings,
                admision,
                ejecutor,
                recursos,
                al_admitir=partial(
                    registrar_uso_api_key,
                    engine,
                    request,
                    contexto,
                    store,
                    thread_id=(
                        UUID(solicitud.thread_id)
                        if solicitud.thread_id is not None
                        else None
                    ),
                ),
            )

            request.state.thread_id = resultado.thread_id

            return await run_in_threadpool(
                finalizar_resultado,
                engine,
                request,
                contexto,
                store,
                resultado,
                estado,
                admision,
            )
        
# =========================================================
# ENDPOINTS DE HISTORIAL
# =========================================================


ERRORES_HISTORIAL = (
    ErrorCode.API_KEY_REQUIRED,
    ErrorCode.INVALID_API_KEY,
    ErrorCode.INVALID_SESSION,
    ErrorCode.SESSION_EXPIRED,
    ErrorCode.API_KEY_INACTIVE,
    ErrorCode.USER_INACTIVE,
    ErrorCode.INSUFFICIENT_PERMISSIONS,
    ErrorCode.AMBIGUOUS_CREDENTIALS,
    ErrorCode.THREAD_NOT_FOUND,
    ErrorCode.API_KEY_NOT_FOUND,
    ErrorCode.INVALID_THREAD_ID,
    ErrorCode.VALIDATION_ERROR,
    ErrorCode.RATE_LIMIT_EXCEEDED,
    ErrorCode.INTERNAL_SERVER_ERROR,
    ErrorCode.SERVICE_UNAVAILABLE,
    ErrorCode.SERVICE_NOT_CONFIGURED,
)

ContextoHistorial = Annotated[
    AuthContext,
    Depends(require_roles(ApiKeyRole.USER, ApiKeyRole.ADMIN)),
]

ContextoSesion = Annotated[
    AuthContext,
    Depends(get_current_user),
]

SesionSQL = Annotated[Session, Depends(get_session)]


@app.get(
    "/threads",
    response_model=list[ConversationOut],
    responses=build_error_responses(*ERRORES_HISTORIAL),
    tags=["Historial"],
)
def list_threads(
    request: Request,
    contexto: ContextoHistorial,
    session: SesionSQL,
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> list[ConversationOut]:
    """Lista las conversaciones autorizadas para la credencial."""
    registrar_uso_en_sesion(
        session,
        request,
        contexto,
        store,
    )

    conversaciones = list_authorized_threads(session, contexto)

    return [
        to_conversation_out(conversacion)
        for conversacion in conversaciones
    ]


@app.get(
    "/threads/{thread_id}",
    response_model=ConversationOut,
    responses=build_error_responses(*ERRORES_HISTORIAL),
    tags=["Historial"],
)
def get_thread(
    request: Request,
    thread_id: UUID,
    contexto: ContextoHistorial,
    session: SesionSQL,
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> ConversationOut:
    """Recupera una conversación previamente autorizada."""
    conversacion = require_thread_access(
        session,
        contexto,
        thread_id,
    )

    registrar_uso_en_sesion(
        session,
        request,
        contexto,
        store,
        thread_id=thread_id,
    )

    return to_conversation_out(conversacion)


@app.get(
    "/threads/{thread_id}/messages",
    response_model=list[MessageOut],
    responses=build_error_responses(*ERRORES_HISTORIAL),
    tags=["Historial"],
)
def get_thread_messages(
    request: Request,
    thread_id: UUID,
    contexto: ContextoHistorial,
    session: SesionSQL,
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> list[MessageOut]:
    """Recupera los mensajes persistidos de un hilo autorizado."""
    conversacion = require_thread_access(
        session,
        contexto,
        thread_id,
    )

    registrar_uso_en_sesion(
        session,
        request,
        contexto,
        store,
        thread_id=thread_id,
    )

    return [
        to_message_out(mensaje)
        for mensaje in db.list_messages(session, conversacion.id)
    ]


@app.get(
    "/api-keys/{api_key_id}/threads",
    response_model=list[ConversationOut],
    responses=build_error_responses(*ERRORES_HISTORIAL),
    tags=["Historial"],
)
def list_key_threads(
    api_key_id: UUID,
    contexto: ContextoSesion,
    session: SesionSQL,
) -> list[ConversationOut]:
    """Lista las conversaciones de una clave propia."""
    conversaciones = list_session_threads(
        session,
        contexto,
        api_key_id,
    )

    return [
        to_conversation_out(conversacion)
        for conversacion in conversaciones
    ]


@app.get(
    "/api-keys/{api_key_id}/threads/{thread_id}",
    response_model=ConversationOut,
    responses=build_error_responses(*ERRORES_HISTORIAL),
    tags=["Historial"],
)
def get_key_thread(
    api_key_id: UUID,
    thread_id: UUID,
    contexto: ContextoSesion,
    session: SesionSQL,
) -> ConversationOut:
    """Recupera una conversación asociada a una clave propia."""
    conversacion = require_session_thread_access(
        session,
        contexto,
        api_key_id,
        thread_id,
    )

    return to_conversation_out(conversacion)


@app.get(
    "/api-keys/{api_key_id}/threads/{thread_id}/messages",
    response_model=list[MessageOut],
    responses=build_error_responses(*ERRORES_HISTORIAL),
    tags=["Historial"],
)
def get_key_thread_messages(
    api_key_id: UUID,
    thread_id: UUID,
    contexto: ContextoSesion,
    session: SesionSQL,
) -> list[MessageOut]:
    """Recupera los mensajes de una conversación propia."""
    conversacion = require_session_thread_access(
        session,
        contexto,
        api_key_id,
        thread_id,
    )

    return [
        to_message_out(mensaje)
        for mensaje in db.list_messages(session, conversacion.id)
    ]


# =========================================================
# ENDPOINTS DE AUTENTICACIÓN Y CUENTA
# =========================================================


ERRORES_CUENTA = (
    ErrorCode.INVALID_CREDENTIALS,
    ErrorCode.INVALID_SESSION,
    ErrorCode.SESSION_EXPIRED,
    ErrorCode.INVALID_API_KEY,
    ErrorCode.API_KEY_INACTIVE,
    ErrorCode.USER_INACTIVE,
    ErrorCode.INSUFFICIENT_PERMISSIONS,
    ErrorCode.AMBIGUOUS_CREDENTIALS,
    ErrorCode.INVALID_EMAIL,
    ErrorCode.INVALID_PASSWORD,
    ErrorCode.VALIDATION_ERROR,
    ErrorCode.RATE_LIMIT_EXCEEDED,
    ErrorCode.INTERNAL_SERVER_ERROR,
    ErrorCode.SERVICE_UNAVAILABLE,
    ErrorCode.SERVICE_NOT_CONFIGURED,
)

ERRORES_REGISTRO = (
    *ERRORES_CUENTA,
    ErrorCode.EMAIL_ALREADY_EXISTS,
)

ERRORES_IDENTIDAD_API_KEY = (
    ErrorCode.API_KEY_REQUIRED,
    ErrorCode.INVALID_API_KEY,
    ErrorCode.INVALID_SESSION,
    ErrorCode.SESSION_EXPIRED,
    ErrorCode.API_KEY_INACTIVE,
    ErrorCode.USER_INACTIVE,
    ErrorCode.INSUFFICIENT_PERMISSIONS,
    ErrorCode.AMBIGUOUS_CREDENTIALS,
    ErrorCode.VALIDATION_ERROR,
    ErrorCode.RATE_LIMIT_EXCEEDED,
    ErrorCode.INTERNAL_SERVER_ERROR,
    ErrorCode.SERVICE_UNAVAILABLE,
    ErrorCode.SERVICE_NOT_CONFIGURED,
)

TokenSesion = Annotated[str, Depends(get_session_token)]

LimitadorHTTP = Annotated[
    SlidingWindowLog,
    Depends(get_rate_limiter),
]

@app.post(
    "/auth/register",
    response_model=UserOut,
    status_code=201,
    responses=build_error_responses(*ERRORES_REGISTRO),
    tags=["Cuenta"],
)
def register(
    request: Request,
    solicitud: RegisterIn,
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
    limitador: LimitadorHTTP,
) -> UserOut:
    """Registra una nueva cuenta de usuario."""
    limitar_registro(limitador, obtener_origen(request))

    return register_user(
        engine,
        solicitud,
        rounds=settings.BCRYPT_ROUNDS,
    )


@app.post(
    "/auth/login",
    response_model=LoginOut,
    responses=build_error_responses(*ERRORES_CUENTA),
    tags=["Cuenta"],
)
def login(
    request: Request,
    response: Response,
    solicitud: LoginIn,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    dummy_hash: Annotated[str, Depends(get_dummy_password_hash)],
    limitador: LimitadorHTTP,
) -> LoginOut:
    """Autentica al usuario y emite una sesión temporal."""
    limitar_login(
        limitador,
        solicitud.email,
        obtener_origen(request),
    )

    resultado = login_user(
        engine,
        store,
        solicitud,
        dummy_password_hash=dummy_hash,
    )

    response.headers["Cache-Control"] = "no-store"

    return resultado


@app.post(
    "/auth/logout",
    status_code=204,
    responses=build_error_responses(*ERRORES_CUENTA),
    tags=["Cuenta"],
)
def logout(
    token: TokenSesion,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> Response:
    """Invalida exclusivamente la sesión utilizada."""
    logout_user(engine, store, token)

    return Response(status_code=204)


@app.get(
    "/auth/me",
    response_model=UserOut,
    responses=build_error_responses(*ERRORES_CUENTA),
    tags=["Cuenta"],
)
def me(
    token: TokenSesion,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> UserOut:
    """Recupera el perfil del usuario autenticado."""
    return get_user_profile(engine, store, token)



@app.get(
    "/auth/api-key",
    response_model=ApiKeyOut,
    responses=build_error_responses(*ERRORES_IDENTIDAD_API_KEY),
    tags=["Cuenta"],
)
def get_api_key_identity(
    request: Request,
    response: Response,
    contexto: Annotated[AuthContext, Depends(get_current_api_key)],
    session: SesionSQL,
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> ApiKeyOut:
    """Recupera los metadatos de la credencial original utilizada."""
    with autorizacion_final(
        session,
        request,
        contexto,
        store,
        thread_id=None,
    ) as api_key:
        db.update_api_key_last_used(api_key)
        resultado = to_api_key_out(api_key)
        session.commit()

    response.headers["Cache-Control"] = "no-store"

    return resultado


@app.patch(
    "/auth/password",
    response_model=UserOut,
    responses=build_error_responses(*ERRORES_CUENTA),
    tags=["Cuenta"],
)
def update_password(
    solicitud: PasswordChangeIn,
    token: TokenSesion,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
) -> UserOut:
    """Modifica la contraseña e invalida las sesiones existentes."""
    return change_password(
        engine,
        store,
        token,
        solicitud,
        rounds=settings.BCRYPT_ROUNDS,
    )

# =========================================================
# ENDPOINTS DE GESTIÓN DE API KEYS
# =========================================================


ERRORES_API_KEYS = (
    *ERRORES_CUENTA,
    ErrorCode.API_KEY_NOT_FOUND,
    ErrorCode.API_KEY_LIMIT_REACHED,
    ErrorCode.USER_TIER_NOT_AUTHORIZED,
)


@app.post(
    "/api-keys/free",
    response_model=ApiKeyCreatedOut,
    status_code=201,
    responses=build_error_responses(*ERRORES_API_KEYS),
    tags=["API keys"],
)
def create_anonymous_api_key(
    request: Request,
    response: Response,
    engine: Annotated[Engine, Depends(get_engine)],
    limitador: LimitadorHTTP,
) -> ApiKeyCreatedOut:
    """Emite una API key Free sin propietario registrado."""
    limitar_emision_anonima(
        limitador,
        obtener_origen(request),
    )

    resultado = issue_anonymous_api_key(engine)

    response.headers["Cache-Control"] = "no-store"

    return resultado


@app.post(
    "/api-keys",
    response_model=ApiKeyCreatedOut,
    status_code=201,
    responses=build_error_responses(*ERRORES_API_KEYS),
    tags=["API keys"],
)
def create_user_api_key(
    response: Response,
    solicitud: ApiKeyCreateIn,
    contexto: ContextoSesion,
    token: TokenSesion,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
    limitador: LimitadorHTTP,
) -> ApiKeyCreatedOut:
    """Emite una API key asociada al usuario autenticado."""
    if contexto.user_id is None:
        raise ApiError(ErrorCode.INVALID_SESSION)

    limitar_emision_registrada(
        limitador,
        contexto.user_id,
    )

    resultado = issue_user_api_key(
        engine,
        store,
        token,
        solicitud,
        settings=settings,
    )

    response.headers["Cache-Control"] = "no-store"

    return resultado


@app.get(
    "/api-keys",
    response_model=list[ApiKeyOut],
    responses=build_error_responses(*ERRORES_API_KEYS),
    tags=["API keys"],
)
def list_api_keys(
    contexto: ContextoSesion,
    session: SesionSQL,
) -> list[ApiKeyOut]:
    """Lista las claves ordinarias del usuario autenticado."""
    claves = list_owned_api_keys(session, contexto)

    return [
        to_api_key_out(clave)
        for clave in claves
    ]


@app.get(
    "/api-keys/{api_key_id}",
    response_model=ApiKeyOut,
    responses=build_error_responses(*ERRORES_API_KEYS),
    tags=["API keys"],
)
def get_api_key(
    api_key_id: UUID,
    contexto: ContextoSesion,
    session: SesionSQL,
) -> ApiKeyOut:
    """Recupera los metadatos de una API key propia."""
    clave = require_session_api_key(
        session,
        contexto,
        api_key_id,
    )

    return to_api_key_out(clave)


# =========================================================
# ENDPOINTS ADMINISTRATIVOS
# =========================================================


ERRORES_ADMIN = (
    ErrorCode.API_KEY_REQUIRED,
    ErrorCode.INVALID_API_KEY,
    ErrorCode.INVALID_SESSION,
    ErrorCode.SESSION_EXPIRED,
    ErrorCode.API_KEY_INACTIVE,
    ErrorCode.USER_INACTIVE,
    ErrorCode.INSUFFICIENT_PERMISSIONS,
    ErrorCode.AMBIGUOUS_CREDENTIALS,
    ErrorCode.USER_NOT_FOUND,
    ErrorCode.API_KEY_NOT_FOUND,
    ErrorCode.API_KEY_LIMIT_REACHED,
    ErrorCode.USER_DELETED,
    ErrorCode.API_KEY_DELETED,
    ErrorCode.VALIDATION_ERROR,
    ErrorCode.RATE_LIMIT_EXCEEDED,
    ErrorCode.INTERNAL_SERVER_ERROR,
    ErrorCode.SERVICE_UNAVAILABLE,
    ErrorCode.SERVICE_NOT_CONFIGURED,
)

ContextoAdmin = Annotated[
    AuthContext,
    Depends(require_admin),
]

@app.get(
    "/admin/users",
    response_model=list[UserOut],
    responses=build_error_responses(*ERRORES_ADMIN),
    tags=["Administración"],
)
def admin_list_users(
    request: Request,
    contexto: ContextoAdmin,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> list[UserOut]:
    """Lista todas las cuentas registradas."""
    registrar_uso_api_key(
        engine,
        request,
        contexto,
        store,
    )

    return list_admin_users(engine, contexto)


@app.get(
    "/admin/users/{user_id}",
    response_model=UserOut,
    responses=build_error_responses(*ERRORES_ADMIN),
    tags=["Administración"],
)
def admin_get_user(
    request: Request,
    user_id: UUID,
    contexto: ContextoAdmin,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> UserOut:
    """Recupera una cuenta mediante acceso administrativo."""
    registrar_uso_api_key(
        engine,
        request,
        contexto,
        store,
    )

    return get_admin_user(engine, contexto, user_id)


@app.patch(
    "/admin/users/{user_id}",
    response_model=UserOut,
    responses=build_error_responses(*ERRORES_ADMIN),
    tags=["Administración"],
)
def admin_update_user(
    request: Request,
    user_id: UUID,
    solicitud: ActiveStatusIn,
    contexto: ContextoAdmin,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
) -> UserOut:
    """Modifica el estado de una cuenta registrada."""
    registrar_uso_api_key(
        engine,
        request,
        contexto,
        store,
    )

    return update_user_status(
        engine,
        store,
        contexto,
        user_id,
        solicitud,
        settings=settings,
    )


@app.delete(
    "/admin/users/{user_id}",
    status_code=204,
    responses=build_error_responses(*ERRORES_ADMIN),
    tags=["Administración"],
)
def admin_delete_user(
    request: Request,
    user_id: UUID,
    contexto: ContextoAdmin,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
) -> Response:
    """Elimina lógicamente una cuenta registrada."""
    registrar_uso_api_key(
        engine,
        request,
        contexto,
        store,
    )

    delete_user_account(
        engine,
        store,
        contexto,
        user_id,
        settings=settings,
    )

    return Response(status_code=204)


@app.get(
    "/admin/api-keys",
    response_model=list[ApiKeyOut],
    responses=build_error_responses(*ERRORES_ADMIN),
    tags=["Administración"],
)
def admin_list_api_keys(
    request: Request,
    contexto: ContextoAdmin,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> list[ApiKeyOut]:
    """Lista todas las credenciales persistidas."""
    registrar_uso_api_key(
        engine,
        request,
        contexto,
        store,
    )

    return list_admin_api_keys(engine, contexto)


@app.get(
    "/admin/api-keys/{api_key_id}",
    response_model=ApiKeyOut,
    responses=build_error_responses(*ERRORES_ADMIN),
    tags=["Administración"],
)
def admin_get_api_key(
    request: Request,
    api_key_id: UUID,
    contexto: ContextoAdmin,
    engine: Annotated[Engine, Depends(get_engine)],
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> ApiKeyOut:
    """Recupera los metadatos de cualquier credencial."""
    registrar_uso_api_key(
        engine,
        request,
        contexto,
        store,
    )

    return get_admin_api_key(
        engine,
        contexto,
        api_key_id,
    )


@app.post(
    "/admin/api-keys",
    response_model=ApiKeyCreatedOut,
    status_code=201,
    responses=build_error_responses(*ERRORES_ADMIN),
    tags=["Administración"],
)
def admin_create_api_key(
    request: Request,
    response: Response,
    solicitud: AdminApiKeyCreateIn,
    contexto: ContextoAdmin,
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
    limitador: LimitadorHTTP,
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> ApiKeyCreatedOut:
    """Emite una clave mediante autorización administrativa."""
    if solicitud.user_id is None:
        limitar_emision_anonima(
            limitador,
            obtener_origen(request),
        )

    else:
        limitar_emision_registrada(
            limitador,
            solicitud.user_id,
        )

    registrar_uso_api_key(
        engine,
        request,
        contexto,
        store,
    )

    resultado = issue_admin_api_key(
        engine,
        contexto,
        solicitud,
        settings=settings,
    )

    response.headers["Cache-Control"] = "no-store"

    return resultado


@app.patch(
    "/admin/api-keys/{api_key_id}",
    response_model=ApiKeyOut,
    responses=build_error_responses(*ERRORES_ADMIN),
    tags=["Administración"],
)
def admin_update_api_key(
    request: Request,
    api_key_id: UUID,
    solicitud: ActiveStatusIn,
    contexto: ContextoAdmin,
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> ApiKeyOut:
    """Modifica el estado de una credencial administrada."""
    registrar_uso_api_key(
        engine,
        request,
        contexto,
        store,
    )

    return update_api_key_status(
        engine,
        contexto,
        api_key_id,
        solicitud,
        settings=settings,
    )


@app.delete(
    "/admin/api-keys/{api_key_id}",
    status_code=204,
    responses=build_error_responses(*ERRORES_ADMIN),
    tags=["Administración"],
)
def admin_delete_api_key(
    request: Request,
    api_key_id: UUID,
    contexto: ContextoAdmin,
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> Response:
    """Elimina lógicamente una credencial administrada."""
    registrar_uso_api_key(
        engine,
        request,
        contexto,
        store,
    )

    delete_api_key_credential(
        engine,
        contexto,
        api_key_id,
        settings=settings,
    )

    return Response(status_code=204)


# =========================================================
# DISPONIBILIDAD DEL BACKEND
# =========================================================


@app.get(
    "/health",
    response_model=HealthOut,
    responses=build_error_responses(
        ErrorCode.SERVICE_NOT_CONFIGURED,
        ErrorCode.SERVICE_UNAVAILABLE,
        ErrorCode.INTERNAL_SERVER_ERROR,
    ),
    tags=["Sistema"],
)
def health(
    settings: Annotated[ApiSettings, Depends(get_settings)],
    engine: Annotated[Engine, Depends(get_engine)],
) -> HealthOut:
    """Comprueba los recursos imprescindibles del backend."""
    if settings.missing_required_settings():
        raise ApiError(ErrorCode.SERVICE_NOT_CONFIGURED)

    try:
        check_database(engine)
        comprobar_coleccion()

    except Exception:
        raise ApiError(ErrorCode.SERVICE_UNAVAILABLE) from None

    return HealthOut(
        status="ok",
        storage="postgres",
    )