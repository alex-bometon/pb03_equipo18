"""Pruebas unitarias del cliente HTTP de ReciclaTIA."""

import os
import subprocess
import sys
from uuid import UUID, uuid4
import json
from email.parser import BytesParser
from email.policy import default

import httpx
import pytest

from api.schemas import (
    ApiKeyCreatedOut,
    ApiKeyCreateIn,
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
    UbicacionIn,
    UserOut,
)
from api_client import (
    ApiClient,
    ErrorHTTP,
    ErrorTransporte,
    RespuestaIncompatible,
    _cabeceras,
    obtener_api_base_url,
)
from src.enums import ApiKeyRole


BASE_URL = "http://localhost:8000"
REQUEST_ID = str(uuid4())
KEY_ID = UUID("550e8400-e29b-41d4-a716-446655440000")
THREAD_ID = "550e8400-e29b-41d4-a716-446655440001"
APPROVAL_ID = "550e8400-e29b-41d4-a716-446655440002"
USER_ID = "550e8400-e29b-41d4-a716-446655440003"
EMAIL = "usuario@example.com"
PASSWORD = "PasswordPrueba123"
NEW_PASSWORD = "NuevaPassword456"
SESSION_TOKEN = "token-ficticio"
API_KEY_SECRET = "clave-original-ficticia"

# =========================================================
# CONFIGURACIÓN
# =========================================================


@pytest.mark.parametrize(
    "valor, esperado",
    [
        ("http://localhost:8000", "http://localhost:8000"),
        ("http://localhost:8000/", "http://localhost:8000"),
        ("https://reciclatia.onrender.com/",
         "https://reciclatia.onrender.com"),
    ],
)
def test_base_url_valida(valor, esperado):
    assert ApiClient(valor).base_url == esperado


@pytest.mark.parametrize(
    "valor",
    [
        "",
        "localhost:8000",
        "ftp://localhost",
        "http://",
        "http://localhost:0",
        "https://user:password@example.com",
        "https://example.com?api_key=secreto",
        "https://example.com#fragmento",
        "https://example.com/ruta",
    ],
)
def test_base_url_invalida(valor):
    with pytest.raises(ValueError, match="API_BASE_URL inválida"):
        ApiClient(valor)


def test_api_base_url_desde_entorno(monkeypatch):
    monkeypatch.setenv("API_BASE_URL", BASE_URL)

    assert obtener_api_base_url() == BASE_URL


# =========================================================
# AUTENTICACIÓN
# =========================================================


def test_cabeceras_publicas():
    assert _cabeceras() == {
        "Accept": "application/json",
    }


def test_cabeceras_api_key():
    assert _cabeceras(api_key="clave-ficticia") == {
        "Accept": "application/json",
        "X-API-Key": "clave-ficticia",
    }


def test_cabeceras_sesion():
    assert _cabeceras(session_token="token-ficticio") == {
        "Accept": "application/json",
        "Authorization": "Bearer token-ficticio",
    }


def test_cabeceras_clave_seleccionada():
    assert _cabeceras(
        session_token="token-ficticio",
        api_key_id=KEY_ID,
    ) == {
        "Accept": "application/json",
        "Authorization": "Bearer token-ficticio",
        "X-API-Key-Id": str(KEY_ID),
    }


@pytest.mark.parametrize(
    "credenciales",
    [
        {"api_key": "clave", "session_token": "token"},
        {"api_key": "clave", "api_key_id": KEY_ID},
        {"api_key_id": KEY_ID},
        {"api_key": ""},
        {"api_key": "   "},
        {"session_token": ""},
        {"session_token": "   "},
    ],
)
def test_cabeceras_invalidas(credenciales):
    with pytest.raises(ValueError):
        _cabeceras(**credenciales)


# =========================================================
# HEALTH CHECK
# =========================================================


def test_health_correcto():
    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/health"
        assert request.headers["Accept"] == "application/json"
        assert "X-API-Key" not in request.headers
        assert "Authorization" not in request.headers
        assert request.extensions["timeout"]["read"] == 10.0

        return httpx.Response(
            200,
            json={"status": "ok", "storage": "postgres"},
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.health()

    assert isinstance(resultado, HealthOut)
    assert resultado.status == "ok"
    assert resultado.storage == "postgres"


@pytest.mark.parametrize(
    "status_code, codigo",
    [
        (401, "INVALID_API_KEY"),
        (429, "RATE_LIMIT_EXCEEDED"),
        (500, "INTERNAL_SERVER_ERROR"),
        (503, "SERVICE_UNAVAILABLE"),
        (504, "AGENT_TIMEOUT"),
    ],
)
def test_error_http(status_code, codigo):
    def handler(request):
        return httpx.Response(
            status_code,
            json={
                "code": codigo,
                "message": "Error de prueba.",
                "request_id": REQUEST_ID,
            },
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ErrorHTTP) as exc:
        cliente.health()

    assert exc.value.status_code == status_code
    assert exc.value.error.code.value == codigo
    assert exc.value.error.request_id == REQUEST_ID


@pytest.mark.parametrize(
    "cabecera, esperado",
    [
        ("30", 30),
        ("0", 0),
        ("-1", None),
        ("invalido", None),
        (None, None),
    ],
)
def test_retry_after(cabecera, esperado):
    def handler(request):
        headers = (
            {"Retry-After": cabecera}
            if cabecera is not None
            else {}
        )

        return httpx.Response(
            429,
            headers=headers,
            json={
                "code": "RATE_LIMIT_EXCEEDED",
                "message": "Límite alcanzado.",
                "request_id": REQUEST_ID,
            },
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ErrorHTTP) as exc:
        cliente.health()

    assert exc.value.retry_after == esperado


# =========================================================
# RESPUESTAS INCOMPATIBLES
# =========================================================


@pytest.mark.parametrize(
    "contenido",
    [
        b"HTML no esperado",
        b"{}",
        b'{"status":"ok","storage":"sqlite"}',
        b'{"status":"error","storage":"postgres"}',
        b'{"status":"ok","storage":"postgres","extra":true}',
    ],
)
def test_health_respuesta_incompatible(contenido):
    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=contenido)
        ),
    )

    with pytest.raises(RespuestaIncompatible) as exc:
        cliente.health()

    assert exc.value.status_code == 200


def test_error_http_sin_contrato():
    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                503,
                text="<html>Service unavailable</html>",
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible) as exc:
        cliente.health()

    assert exc.value.status_code == 503


def test_no_se_siguen_redirecciones():
    llamadas = []

    def handler(request):
        llamadas.append(request)

        return httpx.Response(
            302,
            headers={"Location": "https://example.com"},
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.health()

    assert len(llamadas) == 1


# =========================================================
# TRANSPORTE
# =========================================================


@pytest.mark.parametrize(
    "tipo_error, timeout_esperado",
    [
        (httpx.ConnectError, False),
        (httpx.ConnectTimeout, True),
        (httpx.ReadTimeout, True),
        (httpx.ReadError, False),
    ],
)
def test_error_transporte_sin_reintentos(
    tipo_error,
    timeout_esperado,
):
    llamadas = []

    def handler(request):
        llamadas.append(request)

        raise tipo_error("Detalle interno.", request=request)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ErrorTransporte) as exc:
        cliente.health()

    assert exc.value.timeout is timeout_esperado
    assert len(llamadas) == 1
    assert "Detalle interno" not in str(exc.value)


# =========================================================
# INDEPENDENCIA DEL BACKEND
# =========================================================



@pytest.mark.parametrize(
    "modulo",
    ["api_client", "app"],
)
def test_importacion_sin_inicializar_backend(modulo):
    entorno = os.environ.copy()

    for variable in (
        "DATABASE_URL",
        "GEMINI_API_KEY",
        "API_KEY",
        "ADMIN_EMAIL",
        "ADMIN_PASSWORD",
    ):
        entorno.pop(variable, None)

    script = """
import importlib
import sys

importlib.import_module(sys.argv[1])

modulos = (
    "api.main",
    "api.dependencies",
    "api.service",
    "api.auth_service",
    "src.agent",
    "src.graph",
    "src.state",
    "src.nodes",
    "src.retrieve",
    "src.db",
    "chromadb",
    "langgraph",
    "google.genai",
    "psycopg",
    "sqlmodel",
)

for modulo in modulos:
    assert modulo not in sys.modules, modulo
"""

    resultado = subprocess.run(
        [sys.executable, "-c", script, modulo],
        env=entorno,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert resultado.returncode == 0, resultado.stderr




# =========================================================
# CONSULTAS DEL ASISTENTE
# =========================================================


@pytest.fixture
def respuesta_consulta():
    """Representa una propuesta válida pendiente de HITL."""
    return {
        "thread_id": THREAD_ID,
        "respuesta": "Las pilas requieren recogida separada.",
        "plan": [
            "Separar las pilas de otros residuos.",
            "Depositarlas en un punto autorizado.",
        ],
        "plan_aprobado": None,
        "done": False,
        "pendiente_hitl": True,
        "fuentes": [],
        "geografia": [],
        "abstencion": False,
        "motivo": None,
        "estado_evidencia": "suficiente",
        "limitaciones": [],
        "turnos_consumidos": 1,
        "error": None,
        "approval_id": APPROVAL_ID,
    }


def test_ask_correcto(respuesta_consulta):
    solicitud = AskIn(
        pregunta="¿Dónde tiro las pilas?",
        auto_aprobar=False,
    )

    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/ask"
        assert request.headers["X-API-Key"] == "clave-ficticia"
        assert request.headers["Content-Type"] == "application/json"
        assert request.extensions["timeout"]["read"] == 90.0

        assert json.loads(request.content) == {
            "pregunta": "¿Dónde tiro las pilas?",
            "thread_id": None,
            "auto_aprobar": False,
            "ubicacion": None,
            "max_steps": None,
        }

        return httpx.Response(200, json=respuesta_consulta)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.ask(
        solicitud,
        api_key="clave-ficticia",
    )

    assert isinstance(resultado, AskOut)
    assert resultado.thread_id == THREAD_ID
    assert resultado.approval_id == APPROVAL_ID
    assert resultado.pendiente_hitl is True


def test_ask_con_sesion_y_ubicacion(respuesta_consulta):
    solicitud = AskIn(
        pregunta="Busca puntos limpios cercanos.",
        thread_id=THREAD_ID,
        auto_aprobar=False,
        ubicacion=UbicacionIn(
            latitud=40.4168,
            longitud=-3.7038,
        ),
        max_steps=3,
    )

    def handler(request):
        assert request.headers["Authorization"] == (
            "Bearer token-ficticio"
        )
        assert request.headers["X-API-Key-Id"] == str(KEY_ID)
        assert "X-API-Key" not in request.headers

        datos = json.loads(request.content)

        assert datos["thread_id"] == THREAD_ID
        assert datos["auto_aprobar"] is False
        assert datos["max_steps"] == 3
        assert datos["ubicacion"] == {
            "latitud": 40.4168,
            "longitud": -3.7038,
        }

        return httpx.Response(200, json=respuesta_consulta)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.ask(
        solicitud,
        session_token="token-ficticio",
        api_key_id=KEY_ID,
    )

    assert resultado.pendiente_hitl is True


# =========================================================
# CONSULTAS MULTIMODALES
# =========================================================


def _leer_multipart(request):
    """Extrae los campos multipart de una petición de prueba."""
    cabecera = (
        f"Content-Type: {request.headers['Content-Type']}\r\n"
        "MIME-Version: 1.0\r\n\r\n"
    ).encode()

    mensaje = BytesParser(policy=default).parsebytes(
        cabecera + request.content
    )

    return {
        parte.get_param(
            "name",
            header="content-disposition",
        ): parte
        for parte in mensaje.iter_parts()
    }


def test_ask_image_correcto(respuesta_consulta):
    solicitud = AskIn(
        pregunta="¿Dónde tiro este residuo?",
        auto_aprobar=False,
    )

    contenido = b"contenido-binario-de-prueba"

    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/ask/image"
        assert request.headers["X-API-Key"] == "clave-ficticia"
        assert request.extensions["timeout"]["read"] == 90.0
        assert request.headers["Content-Type"].startswith(
            "multipart/form-data;"
        )

        partes = _leer_multipart(request)

        assert set(partes) == {
            "pregunta",
            "auto_aprobar",
            "imagen",
        }

        assert partes["pregunta"].get_payload(decode=True).decode(
            "utf-8"
        ) == "¿Dónde tiro este residuo?"
        assert partes["auto_aprobar"].get_content() == "false"
        assert partes["imagen"].get_filename() == "residuo.png"
        assert partes["imagen"].get_content_type() == "image/png"
        assert partes["imagen"].get_payload(decode=True) == contenido

        return httpx.Response(200, json=respuesta_consulta)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.ask_image(
        solicitud,
        "residuo.png",
        contenido,
        "image/png",
        api_key="clave-ficticia",
    )

    assert isinstance(resultado, AskOut)
    assert resultado.pendiente_hitl is True


def test_ask_image_campos_opcionales(respuesta_consulta):
    solicitud = AskIn(
        pregunta="Identifica este residuo.",
        thread_id=THREAD_ID,
        auto_aprobar=False,
        ubicacion=UbicacionIn(
            latitud=40.4168,
            longitud=-3.7038,
        ),
        max_steps=4,
    )

    def handler(request):
        partes = _leer_multipart(request)

        assert set(partes) == {
            "pregunta",
            "thread_id",
            "auto_aprobar",
            "latitud",
            "longitud",
            "max_steps",
            "imagen",
        }

        assert partes["thread_id"].get_content() == THREAD_ID
        assert partes["max_steps"].get_content() == "4"
        assert partes["latitud"].get_content() == "40.4168"
        assert partes["longitud"].get_content() == "-3.7038"

        assert partes["imagen"].get_content_type() == "image/jpeg"
        assert request.headers["Authorization"] == (
            "Bearer token-ficticio"
        )
        assert request.headers["X-API-Key-Id"] == str(KEY_ID)

        return httpx.Response(200, json=respuesta_consulta)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.ask_image(
        solicitud,
        "residuo.jpg",
        b"contenido-binario-de-prueba",
        "image/jpeg",
        session_token="token-ficticio",
        api_key_id=KEY_ID,
    )

    assert resultado.pendiente_hitl is True


# =========================================================
# ERRORES DURANTE LAS CONSULTAS
# =========================================================


def test_ask_error_de_backend():
    solicitud = AskIn(
        pregunta="¿Dónde tiro las pilas?",
        auto_aprobar=False,
    )

    def handler(request):
        return httpx.Response(
            504,
            json={
                "code": "AGENT_TIMEOUT",
                "message": "Tiempo de ejecución agotado.",
                "request_id": REQUEST_ID,
            },
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ErrorHTTP) as exc:
        cliente.ask(
            solicitud,
            api_key="clave-ficticia",
        )

    assert exc.value.status_code == 504
    assert exc.value.error.code.value == "AGENT_TIMEOUT"


def test_ask_timeout_sin_reintentos():
    solicitud = AskIn(
        pregunta="¿Dónde tiro las pilas?",
        auto_aprobar=False,
    )

    llamadas = []

    def handler(request):
        llamadas.append(request)

        raise httpx.ReadTimeout(
            "Tiempo agotado.",
            request=request,
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ErrorTransporte) as exc:
        cliente.ask(
            solicitud,
            api_key="clave-ficticia",
        )

    assert exc.value.timeout is True
    assert len(llamadas) == 1


def test_ask_respuesta_hitl_incompatible(respuesta_consulta):
    respuesta_consulta["approval_id"] = None

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=respuesta_consulta,
            )
        ),
    )

    solicitud = AskIn(
        pregunta="¿Dónde tiro las pilas?",
        auto_aprobar=False,
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.ask(
            solicitud,
            api_key="clave-ficticia",
        )


# =========================================================
# RESOLUCIÓN HITL
# =========================================================


@pytest.mark.parametrize("aprobado", [True, False])
@pytest.mark.parametrize(
    "credenciales, cabeceras_esperadas",
    [
        (
            {"api_key": "clave-ficticia"},
            {"X-API-Key": "clave-ficticia"},
        ),
        (
            {
                "session_token": "token-ficticio",
                "api_key_id": KEY_ID,
            },
            {
                "Authorization": "Bearer token-ficticio",
                "X-API-Key-Id": str(KEY_ID),
            },
        ),
    ],
)
def test_approve_correcto(
    respuesta_consulta,
    aprobado,
    credenciales,
    cabeceras_esperadas,
):
    solicitud = ApproveIn(
        thread_id=THREAD_ID,
        approval_id=APPROVAL_ID,
        aprobado=aprobado,
    )

    respuesta_consulta.update({
        "plan_aprobado": aprobado,
        "done": aprobado,
        "pendiente_hitl": False,
        "approval_id": None,
    })

    if not aprobado:
        respuesta_consulta["plan"] = []

    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/approve"
        assert request.extensions["timeout"]["read"] == 90.0

        for nombre in (
            "X-API-Key",
            "Authorization",
            "X-API-Key-Id",
        ):
            assert request.headers.get(nombre) == (
                cabeceras_esperadas.get(nombre)
            )

        assert json.loads(request.content) == {
            "thread_id": THREAD_ID,
            "approval_id": APPROVAL_ID,
            "aprobado": aprobado,
        }

        return httpx.Response(200, json=respuesta_consulta)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.approve(
        solicitud,
        **credenciales,
    )

    assert isinstance(resultado, AskOut)
    assert resultado.thread_id == THREAD_ID
    assert resultado.plan_aprobado is aprobado
    assert resultado.done is aprobado
    assert resultado.pendiente_hitl is False
    assert resultado.approval_id is None
    assert resultado.turnos_consumidos == 1

    if aprobado:
        assert len(resultado.plan) == 2

    else:
        assert resultado.plan == []


@pytest.mark.parametrize(
    "codigo",
    [
        "NO_PENDING_APPROVAL",
        "STALE_APPROVAL",
        "THREAD_BUSY",
        "THREAD_STATE_LOST",
    ],
)
def test_approve_conflicto(codigo):
    solicitud = ApproveIn(
        thread_id=THREAD_ID,
        approval_id=APPROVAL_ID,
        aprobado=True,
    )

    def handler(request):
        return httpx.Response(
            409,
            json={
                "code": codigo,
                "message": "Conflicto durante la aprobación.",
                "request_id": REQUEST_ID,
            },
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ErrorHTTP) as exc:
        cliente.approve(
            solicitud,
            api_key="clave-ficticia",
        )

    assert exc.value.status_code == 409
    assert exc.value.error.code.value == codigo


def test_approve_timeout_sin_reintentos():
    solicitud = ApproveIn(
        thread_id=THREAD_ID,
        approval_id=APPROVAL_ID,
        aprobado=True,
    )

    llamadas = []

    def handler(request):
        llamadas.append(request)

        raise httpx.ReadTimeout(
            "Tiempo agotado.",
            request=request,
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ErrorTransporte) as exc:
        cliente.approve(
            solicitud,
            api_key="clave-ficticia",
        )

    assert exc.value.timeout is True
    assert len(llamadas) == 1


def test_approve_respuesta_incompatible(respuesta_consulta):
    respuesta_consulta.update({
        "plan_aprobado": True,
        "done": False,
        "pendiente_hitl": False,
        "approval_id": None,
    })

    solicitud = ApproveIn(
        thread_id=THREAD_ID,
        approval_id=APPROVAL_ID,
        aprobado=True,
    )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=respuesta_consulta,
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.approve(
            solicitud,
            api_key="clave-ficticia",
        )



# =========================================================
# AUTENTICACIÓN Y CUENTAS
# =========================================================


@pytest.fixture
def respuesta_usuario():
    """Representa la información pública de una cuenta."""
    return {
        "id": USER_ID,
        "email": EMAIL,
        "created_at": "2026-01-01T10:00:00Z",
        "is_active": True,
        "deleted_at": None,
    }


def test_register_correcto(respuesta_usuario):
    solicitud = RegisterIn(
        email=EMAIL,
        password=PASSWORD,
    )

    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/auth/register"
        assert request.extensions["timeout"]["read"] == 10.0

        assert "Authorization" not in request.headers
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers

        assert json.loads(request.content) == {
            "email": EMAIL,
            "password": PASSWORD,
        }

        return httpx.Response(201, json=respuesta_usuario)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.register(solicitud)

    assert isinstance(resultado, UserOut)
    assert str(resultado.id) == USER_ID
    assert resultado.email == EMAIL
    assert resultado.is_active is True


def test_login_correcto(respuesta_usuario):
    solicitud = LoginIn(
        email=EMAIL,
        password=PASSWORD,
    )

    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/auth/login"
        assert request.extensions["timeout"]["read"] == 10.0

        assert "Authorization" not in request.headers
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers

        assert json.loads(request.content) == {
            "email": EMAIL,
            "password": PASSWORD,
        }

        return httpx.Response(
            200,
            json={
                "session_token": SESSION_TOKEN,
                "token_type": "Bearer",
                "expires_at": "2026-01-01T18:00:00Z",
                "user": respuesta_usuario,
            },
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.login(solicitud)

    assert isinstance(resultado, LoginOut)
    assert resultado.session_token == SESSION_TOKEN
    assert resultado.token_type == "Bearer"
    assert resultado.user.email == EMAIL


def test_logout_correcto():
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/auth/logout"
        assert request.extensions["timeout"]["read"] == 10.0

        assert request.headers["Authorization"] == (
            f"Bearer {SESSION_TOKEN}"
        )
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers
        assert request.content == b""

        return httpx.Response(204)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    assert cliente.logout(SESSION_TOKEN) is None


def test_me_correcto(respuesta_usuario):
    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/auth/me"
        assert request.extensions["timeout"]["read"] == 10.0

        assert request.headers["Authorization"] == (
            f"Bearer {SESSION_TOKEN}"
        )
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers

        return httpx.Response(200, json=respuesta_usuario)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.me(SESSION_TOKEN)

    assert isinstance(resultado, UserOut)
    assert resultado.email == EMAIL


def test_update_password_correcto(respuesta_usuario):
    solicitud = PasswordChangeIn(
        current_password=PASSWORD,
        new_password=NEW_PASSWORD,
    )

    def handler(request):
        assert request.method == "PATCH"
        assert request.url.path == "/auth/password"
        assert request.extensions["timeout"]["read"] == 10.0

        assert request.headers["Authorization"] == (
            f"Bearer {SESSION_TOKEN}"
        )
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers

        assert json.loads(request.content) == {
            "current_password": PASSWORD,
            "new_password": NEW_PASSWORD,
        }

        return httpx.Response(200, json=respuesta_usuario)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.update_password(
        solicitud,
        SESSION_TOKEN,
    )

    assert isinstance(resultado, UserOut)
    assert str(resultado.id) == USER_ID



@pytest.mark.parametrize(
    "operacion, status_code, codigo",
    [
        ("register", 409, "EMAIL_ALREADY_EXISTS"),
        ("login", 401, "INVALID_CREDENTIALS"),
        ("logout", 401, "INVALID_SESSION"),
        ("me", 401, "SESSION_EXPIRED"),
        ("update_password", 401, "INVALID_CREDENTIALS"),
    ],
)
def test_errores_autenticacion(
    operacion,
    status_code,
    codigo,
):
    def handler(request):
        return httpx.Response(
            status_code,
            json={
                "code": codigo,
                "message": "Error de autenticación de prueba.",
                "request_id": REQUEST_ID,
            },
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    argumentos = {
        "register": (
            RegisterIn(email=EMAIL, password=PASSWORD),
        ),
        "login": (
            LoginIn(email=EMAIL, password=PASSWORD),
        ),
        "logout": (SESSION_TOKEN,),
        "me": (SESSION_TOKEN,),
        "update_password": (
            PasswordChangeIn(
                current_password=PASSWORD,
                new_password=NEW_PASSWORD,
            ),
            SESSION_TOKEN,
        ),
    }

    metodo = getattr(cliente, operacion)

    with pytest.raises(ErrorHTTP) as exc:
        metodo(*argumentos[operacion])

    assert exc.value.status_code == status_code
    assert exc.value.error.code.value == codigo
    assert exc.value.error.request_id == REQUEST_ID
    assert PASSWORD not in str(exc.value)
    assert NEW_PASSWORD not in str(exc.value)
    assert SESSION_TOKEN not in str(exc.value)


@pytest.mark.parametrize(
    "status_code, contenido",
    [
        (200, b""),
        (200, b"{}"),
        (204, b"contenido-inesperado"),
    ],
)
def test_logout_respuesta_incompatible(
    status_code,
    contenido,
):
    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                status_code,
                content=contenido,
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.logout(SESSION_TOKEN)


def test_register_status_incompatible(respuesta_usuario):
    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=respuesta_usuario,
            )
        ),
    )

    solicitud = RegisterIn(
        email=EMAIL,
        password=PASSWORD,
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.register(solicitud)


def test_login_respuesta_incompatible(respuesta_usuario):
    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "session_token": "",
                    "token_type": "Bearer",
                    "expires_at": "2026-01-01T18:00:00Z",
                    "user": respuesta_usuario,
                },
            )
        ),
    )

    solicitud = LoginIn(
        email=EMAIL,
        password=PASSWORD,
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.login(solicitud)


def test_logout_timeout_sin_reintentos():
    llamadas = []

    def handler(request):
        llamadas.append(request)

        raise httpx.ReadTimeout(
            "Tiempo agotado.",
            request=request,
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ErrorTransporte) as exc:
        cliente.logout(SESSION_TOKEN)

    assert exc.value.timeout is True
    assert len(llamadas) == 1
    assert SESSION_TOKEN not in str(exc.value)


def test_cliente_no_conserva_token(respuesta_usuario):
    def handler(request):
        if request.url.path == "/auth/me":
            assert request.headers["Authorization"] == (
                f"Bearer {SESSION_TOKEN}"
            )

            return httpx.Response(200, json=respuesta_usuario)

        assert request.url.path == "/health"
        assert "Authorization" not in request.headers
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers

        return httpx.Response(
            200,
            json={
                "status": "ok",
                "storage": "postgres",
            },
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    cliente.me(SESSION_TOKEN)
    cliente.health()


# =========================================================
# GESTIÓN DE API KEYS
# =========================================================


@pytest.fixture
def respuesta_api_key():
    """Representa los metadatos públicos de una API key."""
    return {
        "id": str(KEY_ID),
        "role": "free",
        "user_id": USER_ID,
        "is_active": True,
        "created_at": "2026-01-01T10:00:00Z",
        "last_used_at": None,
        "deleted_at": None,
    }


def test_create_anonymous_api_key_correcto(respuesta_api_key):
    respuesta_api_key.update({
        "user_id": None,
        "api_key": API_KEY_SECRET,
    })

    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/api-keys/free"
        assert request.extensions["timeout"]["read"] == 10.0

        assert "Authorization" not in request.headers
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers
        assert request.content == b""

        return httpx.Response(201, json=respuesta_api_key)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.create_anonymous_api_key()

    assert isinstance(resultado, ApiKeyCreatedOut)
    assert resultado.id == KEY_ID
    assert resultado.role == ApiKeyRole.FREE
    assert resultado.user_id is None
    assert resultado.api_key == API_KEY_SECRET
    assert resultado.is_active is True


@pytest.mark.parametrize(
    "role",
    [ApiKeyRole.FREE, ApiKeyRole.USER],
)
def test_create_user_api_key_correcto(
    respuesta_api_key,
    role,
):
    respuesta_api_key.update({
        "role": role.value,
        "api_key": API_KEY_SECRET,
    })

    solicitud = ApiKeyCreateIn(role=role)

    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/api-keys"
        assert request.extensions["timeout"]["read"] == 10.0

        assert request.headers["Authorization"] == (
            f"Bearer {SESSION_TOKEN}"
        )
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers

        assert json.loads(request.content) == {
            "role": role.value,
        }

        return httpx.Response(201, json=respuesta_api_key)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.create_user_api_key(
        solicitud,
        SESSION_TOKEN,
    )

    assert isinstance(resultado, ApiKeyCreatedOut)
    assert resultado.id == KEY_ID
    assert resultado.role == role
    assert str(resultado.user_id) == USER_ID
    assert resultado.api_key == API_KEY_SECRET


@pytest.mark.parametrize("cantidad", [0, 1, 2])
def test_list_api_keys_correcto(
    respuesta_api_key,
    cantidad,
):
    claves = [
        {
            **respuesta_api_key,
            "id": str(uuid4()),
        }
        for _ in range(cantidad)
    ]

    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/api-keys"
        assert request.extensions["timeout"]["read"] == 10.0

        assert request.headers["Authorization"] == (
            f"Bearer {SESSION_TOKEN}"
        )
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers

        return httpx.Response(200, json=claves)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.list_api_keys(SESSION_TOKEN)

    assert isinstance(resultado, list)
    assert len(resultado) == cantidad
    assert all(
        isinstance(clave, ApiKeyOut)
        for clave in resultado
    )

    for clave, esperada in zip(resultado, claves):
        assert str(clave.id) == esperada["id"]
        assert not hasattr(clave, "api_key")


@pytest.mark.parametrize("is_active", [True, False])
def test_get_api_key_correcto(
    respuesta_api_key,
    is_active,
):
    respuesta_api_key["is_active"] = is_active

    def handler(request):
        assert request.method == "GET"
        assert request.url.path == f"/api-keys/{KEY_ID}"
        assert request.extensions["timeout"]["read"] == 10.0

        assert request.headers["Authorization"] == (
            f"Bearer {SESSION_TOKEN}"
        )
        assert "X-API-Key" not in request.headers
        assert "X-API-Key-Id" not in request.headers

        return httpx.Response(200, json=respuesta_api_key)

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.get_api_key(
        KEY_ID,
        SESSION_TOKEN,
    )

    assert isinstance(resultado, ApiKeyOut)
    assert resultado.id == KEY_ID
    assert resultado.is_active is is_active
    assert not hasattr(resultado, "api_key")


@pytest.mark.parametrize(
    "operacion, status_code, codigo",
    [
        (
            "create_anonymous_api_key",
            429,
            "RATE_LIMIT_EXCEEDED",
        ),
        (
            "create_user_api_key",
            403,
            "USER_TIER_NOT_AUTHORIZED",
        ),
        (
            "create_user_api_key",
            409,
            "API_KEY_LIMIT_REACHED",
        ),
        (
            "list_api_keys",
            401,
            "SESSION_EXPIRED",
        ),
        (
            "get_api_key",
            404,
            "API_KEY_NOT_FOUND",
        ),
    ],
)
def test_errores_api_keys(
    operacion,
    status_code,
    codigo,
):
    def handler(request):
        return httpx.Response(
            status_code,
            json={
                "code": codigo,
                "message": "Error de prueba.",
                "request_id": REQUEST_ID,
            },
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    argumentos = {
        "create_anonymous_api_key": (),
        "create_user_api_key": (
            ApiKeyCreateIn(role=ApiKeyRole.USER),
            SESSION_TOKEN,
        ),
        "list_api_keys": (SESSION_TOKEN,),
        "get_api_key": (
            KEY_ID,
            SESSION_TOKEN,
        ),
    }

    metodo = getattr(cliente, operacion)

    with pytest.raises(ErrorHTTP) as exc:
        metodo(*argumentos[operacion])

    assert exc.value.status_code == status_code
    assert exc.value.error.code.value == codigo
    assert exc.value.error.request_id == REQUEST_ID


@pytest.mark.parametrize(
    "operacion",
    [
        "create_anonymous_api_key",
        "create_user_api_key",
    ],
)
def test_emision_api_key_sin_reintentos(operacion):
    llamadas = []

    def handler(request):
        llamadas.append(request)

        raise httpx.ReadTimeout(
            "Tiempo agotado.",
            request=request,
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    argumentos = {
        "create_anonymous_api_key": (),
        "create_user_api_key": (
            ApiKeyCreateIn(),
            SESSION_TOKEN,
        ),
    }

    metodo = getattr(cliente, operacion)

    with pytest.raises(ErrorTransporte) as exc:
        metodo(*argumentos[operacion])

    assert exc.value.timeout is True
    assert len(llamadas) == 1


@pytest.mark.parametrize(
    "operacion",
    ["list_api_keys", "get_api_key"],
)
def test_consulta_api_key_no_admite_secreto(
    respuesta_api_key,
    operacion,
):
    respuesta_api_key["api_key"] = API_KEY_SECRET

    contenido = (
        [respuesta_api_key]
        if operacion == "list_api_keys"
        else respuesta_api_key
    )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=contenido,
            )
        ),
    )

    argumentos = {
        "list_api_keys": (SESSION_TOKEN,),
        "get_api_key": (KEY_ID, SESSION_TOKEN),
    }

    metodo = getattr(cliente, operacion)

    with pytest.raises(RespuestaIncompatible) as exc:
        metodo(*argumentos[operacion])

    assert API_KEY_SECRET not in str(exc.value)


@pytest.mark.parametrize(
    "secreto",
    [None, "", "   "],
)
def test_emision_api_key_respuesta_incompatible(
    respuesta_api_key,
    secreto,
):
    respuesta_api_key["user_id"] = None

    if secreto is not None:
        respuesta_api_key["api_key"] = secreto

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                201,
                json=respuesta_api_key,
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.create_anonymous_api_key()


def test_api_key_user_sin_propietario(respuesta_api_key):
    respuesta_api_key.update({
        "role": "user",
        "user_id": None,
    })

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=respuesta_api_key,
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.get_api_key(
            KEY_ID,
            SESSION_TOKEN,
        )


def test_api_key_eliminada_activa(respuesta_api_key):
    respuesta_api_key.update({
        "is_active": True,
        "deleted_at": "2026-01-02T10:00:00Z",
    })

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=respuesta_api_key,
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.get_api_key(
            KEY_ID,
            SESSION_TOKEN,
        )


# =========================================================
# HISTORIAL PERSISTENTE
# =========================================================


@pytest.fixture
def respuesta_conversacion():
    """Representa una conversación persistida."""
    return {
        "thread_id": THREAD_ID,
        "api_key_id": str(KEY_ID),
        "created_at": "2026-01-01T10:00:00Z",
    }


@pytest.fixture
def respuesta_mensajes():
    """Representa los mensajes persistidos de una conversación."""
    return [
        {
            "role": "user",
            "content": "¿Dónde tiro las pilas?",
            "created_at": "2026-01-01T10:00:00Z",
        },
        {
            "role": "assistant",
            "content": "Debes llevarlas a un punto de recogida.",
            "created_at": "2026-01-01T10:00:01Z",
        },
    ]


CASOS_HISTORIAL = [
    (
        "list_threads",
        (API_KEY_SECRET,),
        "/threads",
        "api_key",
        "conversaciones",
    ),
    (
        "get_thread",
        (UUID(THREAD_ID), API_KEY_SECRET),
        f"/threads/{THREAD_ID}",
        "api_key",
        "conversacion",
    ),
    (
        "get_thread_messages",
        (UUID(THREAD_ID), API_KEY_SECRET),
        f"/threads/{THREAD_ID}/messages",
        "api_key",
        "mensajes",
    ),
    (
        "list_key_threads",
        (KEY_ID, SESSION_TOKEN),
        f"/api-keys/{KEY_ID}/threads",
        "sesion",
        "conversaciones",
    ),
    (
        "get_key_thread",
        (KEY_ID, UUID(THREAD_ID), SESSION_TOKEN),
        f"/api-keys/{KEY_ID}/threads/{THREAD_ID}",
        "sesion",
        "conversacion",
    ),
    (
        "get_key_thread_messages",
        (KEY_ID, UUID(THREAD_ID), SESSION_TOKEN),
        f"/api-keys/{KEY_ID}/threads/{THREAD_ID}/messages",
        "sesion",
        "mensajes",
    ),
]



@pytest.mark.parametrize(
    "operacion, argumentos, ruta, modalidad, tipo",
    CASOS_HISTORIAL,
)
def test_historial_correcto(
    respuesta_conversacion,
    respuesta_mensajes,
    operacion,
    argumentos,
    ruta,
    modalidad,
    tipo,
):
    respuestas = {
        "conversaciones": [respuesta_conversacion],
        "conversacion": respuesta_conversacion,
        "mensajes": respuesta_mensajes,
    }

    def handler(request):
        assert request.method == "GET"
        assert request.url.path == ruta
        assert request.extensions["timeout"]["read"] == 10.0
        assert request.content == b""

        if modalidad == "api_key":
            assert request.headers["X-API-Key"] == API_KEY_SECRET
            assert "Authorization" not in request.headers

        else:
            assert request.headers["Authorization"] == (
                f"Bearer {SESSION_TOKEN}"
            )
            assert "X-API-Key" not in request.headers

        assert "X-API-Key-Id" not in request.headers

        return httpx.Response(
            200,
            json=respuestas[tipo],
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    metodo = getattr(cliente, operacion)

    resultado = metodo(*argumentos)

    if tipo == "conversacion":
        assert isinstance(resultado, ConversationOut)
        assert resultado.thread_id == THREAD_ID
        assert resultado.api_key_id == str(KEY_ID)

    elif tipo == "conversaciones":
        assert isinstance(resultado, list)
        assert len(resultado) == 1
        assert isinstance(resultado[0], ConversationOut)
        assert resultado[0].thread_id == THREAD_ID

    else:
        assert isinstance(resultado, list)
        assert len(resultado) == 2

        assert all(
            isinstance(mensaje, MessageOut)
            for mensaje in resultado
        )

        assert [
            mensaje.role.value
            for mensaje in resultado
        ] == ["user", "assistant"]

        assert [
            mensaje.content
            for mensaje in resultado
        ] == [
            mensaje["content"]
            for mensaje in respuesta_mensajes
        ]



@pytest.mark.parametrize(
    "operacion, argumentos",
    [
        ("list_threads", (API_KEY_SECRET,)),
        (
            "get_thread_messages",
            (UUID(THREAD_ID), API_KEY_SECRET),
        ),
        (
            "list_key_threads",
            (KEY_ID, SESSION_TOKEN),
        ),
        (
            "get_key_thread_messages",
            (KEY_ID, UUID(THREAD_ID), SESSION_TOKEN),
        ),
    ],
)
def test_historial_vacio(operacion, argumentos):
    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=[])
        ),
    )

    metodo = getattr(cliente, operacion)

    assert metodo(*argumentos) == []



@pytest.mark.parametrize(
    "operacion, argumentos, status_code, codigo",
    [
        (
            "list_threads",
            (API_KEY_SECRET,),
            403,
            "INSUFFICIENT_PERMISSIONS",
        ),
        (
            "get_thread",
            (UUID(THREAD_ID), API_KEY_SECRET),
            404,
            "THREAD_NOT_FOUND",
        ),
        (
            "list_key_threads",
            (KEY_ID, SESSION_TOKEN),
            401,
            "SESSION_EXPIRED",
        ),
        (
            "get_key_thread_messages",
            (KEY_ID, UUID(THREAD_ID), SESSION_TOKEN),
            404,
            "API_KEY_NOT_FOUND",
        ),
    ],
)
def test_errores_historial(
    operacion,
    argumentos,
    status_code,
    codigo,
):
    def handler(request):
        return httpx.Response(
            status_code,
            json={
                "code": codigo,
                "message": "Error de acceso al historial.",
                "request_id": REQUEST_ID,
            },
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    metodo = getattr(cliente, operacion)

    with pytest.raises(ErrorHTTP) as exc:
        metodo(*argumentos)

    assert exc.value.status_code == status_code
    assert exc.value.error.code.value == codigo
    assert exc.value.error.request_id == REQUEST_ID



def test_conversacion_identificador_invalido(
    respuesta_conversacion,
):
    respuesta_conversacion["thread_id"] = "hilo-invalido"

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=respuesta_conversacion,
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.get_thread(
            UUID(THREAD_ID),
            API_KEY_SECRET,
        )


@pytest.mark.parametrize(
    "campo, valor",
    [
        ("role", "system"),
        ("content", ""),
        ("created_at", "2026-01-01T10:00:00"),
    ],
)
def test_mensajes_respuesta_incompatible(
    respuesta_mensajes,
    campo,
    valor,
):
    respuesta_mensajes[0][campo] = valor

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=respuesta_mensajes,
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.get_thread_messages(
            UUID(THREAD_ID),
            API_KEY_SECRET,
        )


def test_listado_conversaciones_incompatible(
    respuesta_conversacion,
):
    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=respuesta_conversacion,
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.list_threads(API_KEY_SECRET)



@pytest.mark.parametrize(
    "role",
    [
        ApiKeyRole.FREE,
        ApiKeyRole.USER,
        ApiKeyRole.ADMIN,
    ],
)
def test_get_api_key_identity_correcto(
    respuesta_api_key,
    role,
):
    respuesta_api_key["role"] = role.value

    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/auth/api-key"
        assert request.headers["X-API-Key"] == API_KEY_SECRET
        assert request.extensions["timeout"]["read"] == 10.0

        assert "Authorization" not in request.headers
        assert "X-API-Key-Id" not in request.headers
        assert request.content == b""

        return httpx.Response(
            200,
            json=respuesta_api_key,
        )

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    resultado = cliente.get_api_key_identity(API_KEY_SECRET)

    assert isinstance(resultado, ApiKeyOut)
    assert resultado.id == KEY_ID
    assert resultado.role == role
    assert not hasattr(resultado, "api_key")


def test_get_api_key_identity_invalida():
    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                401,
                json={
                    "code": "INVALID_API_KEY",
                    "message": "Credencial no válida.",
                    "request_id": REQUEST_ID,
                },
            )
        ),
    )

    with pytest.raises(ErrorHTTP) as exc:
        cliente.get_api_key_identity(API_KEY_SECRET)

    assert exc.value.status_code == 401
    assert exc.value.error.code.value == "INVALID_API_KEY"


def test_get_api_key_identity_no_admite_secreto(
    respuesta_api_key,
):
    respuesta_api_key["api_key"] = API_KEY_SECRET

    cliente = ApiClient(
        BASE_URL,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=respuesta_api_key,
            )
        ),
    )

    with pytest.raises(RespuestaIncompatible):
        cliente.get_api_key_identity(API_KEY_SECRET)
