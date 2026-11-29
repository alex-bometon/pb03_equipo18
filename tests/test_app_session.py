"""Pruebas del estado de sesión de Streamlit."""

import pytest
from datetime import datetime, timezone
from unittest.mock import MagicMock, Mock
from uuid import UUID
from pathlib import Path

import app
from streamlit.testing.v1 import AppTest

from api.error_catalog import ErrorCode
from api_client import (
    ErrorHTTP,
    RespuestaIncompatible,
)
from api.schemas import (
    ApiKeyCreatedOut,
    ApiKeyCreateIn,
    ApiKeyOut,
    ApproveIn,
    AskIn,
    AskOut,
    ConversationOut,
    ErrorOut,
    FuenteOut,
    GeografiaOut,
    HealthOut,
    LoginOut,
    MessageOut,
    PuntoLimpioOut,
    UbicacionIn,
    UserOut,
)
from api_client import ApiClient, ErrorTransporte
from config import MAX_TURNS_DEFAULT
from src.enums import ApiKeyRole


@pytest.fixture
def sesion(monkeypatch):
    """Proporciona un estado de sesión aislado."""
    estado = {}

    monkeypatch.setattr(app.st, "session_state", estado)

    app._iniciar_sesion()

    return estado


def test_iniciar_sesion(sesion):
    assert sesion["rt_thread_id"] is None
    assert sesion["rt_estado"] is None
    assert sesion["rt_mensajes"] == []
    assert sesion["rt_modo_acceso"] is None
    assert sesion["rt_api_key"] is None
    assert sesion["rt_session_token"] is None
    assert sesion["rt_peticion_en_curso"] is False
    assert sesion["rt_hilo_disponible"] is True
    assert sesion["rt_usar_ubicacion"] is False
    assert "rt_max_turns" not in sesion


def test_rerun_conserva_estado(sesion):
    sesion["rt_api_key"] = "clave-ficticia"
    sesion["rt_thread_id"] = "hilo-de-prueba"
    sesion["rt_mensajes"] = [
        {"rol": "user", "texto": "Consulta de prueba."},
    ]

    app._iniciar_sesion()

    assert sesion["rt_api_key"] == "clave-ficticia"
    assert sesion["rt_thread_id"] == "hilo-de-prueba"
    assert len(sesion["rt_mensajes"]) == 1


def test_limpiar_contexto(sesion):
    sesion.update({
        "rt_thread_id": "hilo-de-prueba",
        "rt_estado": object(),
        "rt_mensajes": ["mensaje"],
        "rt_historial": ["conversacion"],
        "rt_historial_hilo": object(),
        "rt_historial_mensajes": ["mensaje"],
        "rt_usar_ubicacion": True,
        "rt_latitud": 40.4168,
        "rt_longitud": -3.7038,
        "rt_hilo_disponible": False,
        "rt_peticion_en_curso": True,
        "rt_version_imagen": 2,
    })

    app._limpiar_contexto()

    assert sesion["rt_thread_id"] is None
    assert sesion["rt_estado"] is None
    assert sesion["rt_mensajes"] == []
    assert sesion["rt_historial"] == []
    assert sesion["rt_historial_hilo"] is None
    assert sesion["rt_historial_mensajes"] == []
    assert sesion["rt_usar_ubicacion"] is False
    assert sesion["rt_latitud"] is None
    assert sesion["rt_longitud"] is None
    assert sesion["rt_hilo_disponible"] is True
    assert sesion["rt_peticion_en_curso"] is False
    assert sesion["rt_version_imagen"] == 3


@pytest.mark.parametrize(
    "modo, api_key, token",
    [
        ("anonimo", "clave-free", None),
        ("original", "clave-user", None),
        ("sesion", None, "token-ficticio"),
    ],
)
def test_nueva_conversacion_conserva_credenciales(
    sesion,
    modo,
    api_key,
    token,
):
    sesion.update({
        "rt_modo_acceso": modo,
        "rt_api_key": api_key,
        "rt_session_token": token,
        "rt_thread_id": "hilo-de-prueba",
        "rt_mostrar_mapa": False,
        "rt_max_steps": 2,
    })

    app._nueva_conversacion()

    assert sesion["rt_modo_acceso"] == modo
    assert sesion["rt_api_key"] == api_key
    assert sesion["rt_session_token"] == token
    assert sesion["rt_thread_id"] is None
    assert sesion["rt_estado"] is None
    assert sesion["rt_mostrar_mapa"] is False
    assert sesion["rt_max_steps"] == 2


def test_limpiar_autenticacion(sesion):
    sesion.update({
        "rt_modo_acceso": "sesion",
        "rt_session_token": "token-ficticio",
        "rt_usuario": object(),
        "rt_api_key": "clave-ficticia",
        "rt_api_key_id": object(),
        "rt_rol": "user",
        "rt_api_keys": ["clave"],
        "rt_thread_id": "hilo-de-prueba",
        "rt_mensajes": ["mensaje"],
    })

    app._limpiar_autenticacion()

    for clave in (
        "rt_modo_acceso",
        "rt_session_token",
        "rt_usuario",
        "rt_api_key",
        "rt_api_key_id",
        "rt_rol",
        "rt_thread_id",
        "rt_estado",
    ):
        assert sesion[clave] is None

    assert sesion["rt_api_keys"] == []
    assert sesion["rt_mensajes"] == []


def test_estado_inicial(sesion):
    assert app._estado() is None



# =========================================================
# AUTENTICACIÓN Y ACCESO
# =========================================================


@pytest.fixture
def cliente():
    """Simula el cliente HTTP sin acceder al backend."""
    return Mock(spec=ApiClient)


@pytest.fixture
def usuario():
    """Proporciona un perfil público de usuario."""
    return UserOut(
        id=UUID("550e8400-e29b-41d4-a716-446655440003"),
        email="usuario@example.com",
        created_at=datetime(
            2026, 1, 1, tzinfo=timezone.utc
        ),
        is_active=True,
        deleted_at=None,
    )


@pytest.fixture
def clave_anonima():
    """Proporciona una credencial Free de prueba."""
    return ApiKeyCreatedOut(
        id=UUID("550e8400-e29b-41d4-a716-446655440004"),
        role=ApiKeyRole.FREE,
        user_id=None,
        is_active=True,
        created_at=datetime(
            2026, 1, 1, tzinfo=timezone.utc
        ),
        last_used_at=None,
        deleted_at=None,
        api_key="clave-free-ficticia",
    )


@pytest.fixture
def resultado_login(usuario):
    """Proporciona una autenticación satisfactoria."""
    return LoginOut(
        session_token="token-ficticio",
        token_type="Bearer",
        expires_at=datetime(2027, 1, 1, tzinfo=timezone.utc),
        user=usuario,
    )


def test_continuar_anonimo(sesion, cliente, clave_anonima):
    cliente.create_anonymous_api_key.return_value = clave_anonima

    app._continuar_anonimo(cliente)

    assert sesion["rt_modo_acceso"] == "anonimo"
    assert sesion["rt_api_key"] == clave_anonima.api_key
    assert sesion["rt_rol"] == ApiKeyRole.FREE
    assert sesion["rt_thread_id"] is None
    assert sesion["rt_session_token"] is None

    cliente.create_anonymous_api_key.assert_called_once_with()


def test_acceso_anonimo_no_duplica_claves(
    sesion,
    cliente,
    clave_anonima,
):
    cliente.create_anonymous_api_key.return_value = clave_anonima

    app._continuar_anonimo(cliente)
    app._iniciar_sesion()
    app._nueva_conversacion()
    app._continuar_anonimo(cliente)

    cliente.create_anonymous_api_key.assert_called_once_with()

    assert sesion["rt_api_key"] == clave_anonima.api_key


def test_acceso_anonimo_timeout(sesion, cliente):
    cliente.create_anonymous_api_key.side_effect = (
        ErrorTransporte(timeout=True)
    )

    with pytest.raises(ErrorTransporte):
        app._continuar_anonimo(cliente)

    assert sesion["rt_modo_acceso"] is None
    assert sesion["rt_api_key"] is None

    cliente.create_anonymous_api_key.assert_called_once_with()


def test_acceso_anonimo_con_sesion_activa(sesion, cliente):
    sesion["rt_session_token"] = "token-ficticio"

    with pytest.raises(ValueError):
        app._continuar_anonimo(cliente)

    cliente.create_anonymous_api_key.assert_not_called()



def test_registrar_cuenta(sesion, cliente, usuario):
    cliente.register.return_value = usuario

    resultado = app._registrar_cuenta(
        cliente,
        " USUARIO@example.com ",
        "PasswordPrueba123",
        "PasswordPrueba123",
    )

    assert resultado == usuario

    solicitud = cliente.register.call_args.args[0]

    assert solicitud.email == "usuario@example.com"
    assert solicitud.password.get_secret_value() == (
        "PasswordPrueba123"
    )

    assert sesion["rt_session_token"] is None
    assert sesion["rt_modo_acceso"] is None
    assert sesion["rt_api_key"] is None


def test_registro_passwords_distintas(cliente):
    with pytest.raises(ValueError, match="no coinciden"):
        app._registrar_cuenta(
            cliente,
            "usuario@example.com",
            "PasswordPrueba123",
            "PasswordPrueba456",
        )

    cliente.register.assert_not_called()


def test_iniciar_cuenta(
    sesion,
    cliente,
    resultado_login,
):
    cliente.login.return_value = resultado_login

    sesion.update({
        "rt_modo_acceso": "anonimo",
        "rt_api_key": "clave-free",
        "rt_rol": ApiKeyRole.FREE,
        "rt_thread_id": "hilo-anterior",
        "rt_mensajes": ["mensaje anterior"],
    })

    app._iniciar_cuenta(
        cliente,
        "usuario@example.com",
        "PasswordPrueba123",
    )

    assert sesion["rt_modo_acceso"] == "sesion"
    assert sesion["rt_session_token"] == (
        resultado_login.session_token
    )
    assert sesion["rt_usuario"] == resultado_login.user
    assert sesion["rt_api_key"] is None
    assert sesion["rt_api_key_id"] is None
    assert sesion["rt_rol"] is None
    assert sesion["rt_thread_id"] is None
    assert sesion["rt_mensajes"] == []

    cliente.login.assert_called_once()
    cliente.create_user_api_key.assert_not_called()


def test_login_con_sesion_activa(sesion, cliente):
    sesion["rt_session_token"] = "token-ficticio"

    with pytest.raises(ValueError):
        app._iniciar_cuenta(
            cliente,
            "usuario@example.com",
            "PasswordPrueba123",
        )

    cliente.login.assert_not_called()


def test_login_fallido_conserva_identidad(sesion, cliente):
    sesion.update({
        "rt_modo_acceso": "anonimo",
        "rt_api_key": "clave-free",
        "rt_rol": ApiKeyRole.FREE,
    })

    cliente.login.side_effect = ErrorTransporte()

    with pytest.raises(ErrorTransporte):
        app._iniciar_cuenta(
            cliente,
            "usuario@example.com",
            "PasswordPrueba123",
        )

    assert sesion["rt_modo_acceso"] == "anonimo"
    assert sesion["rt_api_key"] == "clave-free"
    assert sesion["rt_session_token"] is None



def test_registrar_cuenta(sesion, cliente, usuario):
    cliente.register.return_value = usuario

    resultado = app._registrar_cuenta(
        cliente,
        " USUARIO@example.com ",
        "PasswordPrueba123",
        "PasswordPrueba123",
    )

    assert resultado == usuario

    solicitud = cliente.register.call_args.args[0]

    assert solicitud.email == "usuario@example.com"
    assert solicitud.password.get_secret_value() == (
        "PasswordPrueba123"
    )

    assert sesion["rt_session_token"] is None
    assert sesion["rt_modo_acceso"] is None
    assert sesion["rt_api_key"] is None


def test_registro_passwords_distintas(cliente):
    with pytest.raises(ValueError, match="no coinciden"):
        app._registrar_cuenta(
            cliente,
            "usuario@example.com",
            "PasswordPrueba123",
            "PasswordPrueba456",
        )

    cliente.register.assert_not_called()


def test_iniciar_cuenta(
    sesion,
    cliente,
    resultado_login,
):
    cliente.login.return_value = resultado_login

    sesion.update({
        "rt_modo_acceso": "anonimo",
        "rt_api_key": "clave-free",
        "rt_rol": ApiKeyRole.FREE,
        "rt_thread_id": "hilo-anterior",
        "rt_mensajes": ["mensaje anterior"],
    })

    app._iniciar_cuenta(
        cliente,
        "usuario@example.com",
        "PasswordPrueba123",
    )

    assert sesion["rt_modo_acceso"] == "sesion"
    assert sesion["rt_session_token"] == (
        resultado_login.session_token
    )
    assert sesion["rt_usuario"] == resultado_login.user
    assert sesion["rt_api_key"] is None
    assert sesion["rt_api_key_id"] is None
    assert sesion["rt_rol"] is None
    assert sesion["rt_thread_id"] is None
    assert sesion["rt_mensajes"] == []

    cliente.login.assert_called_once()
    cliente.create_user_api_key.assert_not_called()


def test_login_con_sesion_activa(sesion, cliente):
    sesion["rt_session_token"] = "token-ficticio"

    with pytest.raises(ValueError):
        app._iniciar_cuenta(
            cliente,
            "usuario@example.com",
            "PasswordPrueba123",
        )

    cliente.login.assert_not_called()


def test_login_fallido_conserva_identidad(sesion, cliente):
    sesion.update({
        "rt_modo_acceso": "anonimo",
        "rt_api_key": "clave-free",
        "rt_rol": ApiKeyRole.FREE,
    })

    cliente.login.side_effect = ErrorTransporte()

    with pytest.raises(ErrorTransporte):
        app._iniciar_cuenta(
            cliente,
            "usuario@example.com",
            "PasswordPrueba123",
        )

    assert sesion["rt_modo_acceso"] == "anonimo"
    assert sesion["rt_api_key"] == "clave-free"
    assert sesion["rt_session_token"] is None


def test_actualizar_usuario(sesion, cliente, usuario):
    sesion["rt_session_token"] = "token-ficticio"
    cliente.me.return_value = usuario

    resultado = app._actualizar_usuario(cliente)

    assert resultado == usuario
    assert sesion["rt_usuario"] == usuario

    cliente.me.assert_called_once_with("token-ficticio")


def test_actualizar_usuario_sin_sesion(sesion, cliente):
    with pytest.raises(ValueError):
        app._actualizar_usuario(cliente)

    cliente.me.assert_not_called()


@pytest.mark.parametrize("fallo_remoto", [True, False])
def test_cerrar_sesion(sesion, cliente, fallo_remoto):
    sesion.update({
        "rt_modo_acceso": "sesion",
        "rt_session_token": "token-ficticio",
        "rt_mensajes": ["mensaje protegido"],
        "rt_thread_id": "hilo-anterior",
    })

    if fallo_remoto:
        cliente.logout.side_effect = ErrorTransporte()

        with pytest.raises(ErrorTransporte):
            app._cerrar_sesion(cliente)

    else:
        app._cerrar_sesion(cliente)

    assert sesion["rt_session_token"] is None
    assert sesion["rt_modo_acceso"] is None
    assert sesion["rt_thread_id"] is None
    assert sesion["rt_mensajes"] == []

    cliente.logout.assert_called_once_with("token-ficticio")


def test_cerrar_acceso_anonimo(sesion, cliente):
    sesion.update({
        "rt_modo_acceso": "anonimo",
        "rt_api_key": "clave-free",
        "rt_rol": ApiKeyRole.FREE,
    })

    app._cerrar_sesion(cliente)

    assert sesion["rt_modo_acceso"] is None
    assert sesion["rt_api_key"] is None
    assert sesion["rt_rol"] is None

    cliente.logout.assert_not_called()


def test_cambiar_password(sesion, cliente, usuario):
    sesion["rt_session_token"] = "token-ficticio"

    cliente.update_password.return_value = usuario

    app._cambiar_password(
        cliente,
        "PasswordPrueba123",
        "PasswordNueva456",
        "PasswordNueva456",
    )

    solicitud, token = cliente.update_password.call_args.args

    assert solicitud.current_password.get_secret_value() == (
        "PasswordPrueba123"
    )
    assert solicitud.new_password.get_secret_value() == (
        "PasswordNueva456"
    )
    assert token == "token-ficticio"
    assert sesion["rt_session_token"] is None
    assert sesion["rt_modo_acceso"] is None


def test_cambiar_passwords_distintas(sesion, cliente):
    sesion["rt_session_token"] = "token-ficticio"

    with pytest.raises(ValueError, match="no coinciden"):
        app._cambiar_password(
            cliente,
            "PasswordPrueba123",
            "PasswordNueva456",
            "PasswordNueva789",
        )

    assert sesion["rt_session_token"] == "token-ficticio"

    cliente.update_password.assert_not_called()


def test_cambiar_password_fallo_remoto(sesion, cliente):
    sesion["rt_session_token"] = "token-ficticio"
    cliente.update_password.side_effect = ErrorTransporte()

    with pytest.raises(ErrorTransporte):
        app._cambiar_password(
            cliente,
            "PasswordPrueba123",
            "PasswordNueva456",
            "PasswordNueva456",
        )

    assert sesion["rt_session_token"] == "token-ficticio"


@pytest.mark.parametrize(
    "role",
    [
        ApiKeyRole.FREE,
        ApiKeyRole.USER,
        ApiKeyRole.ADMIN,
    ],
)
def test_acceder_api_key(
    sesion,
    cliente,
    usuario,
    role,
):
    identidad = ApiKeyOut(
        id=UUID("550e8400-e29b-41d4-a716-446655440004"),
        role=role,
        user_id=usuario.id,
        is_active=True,
        created_at=datetime(
            2026, 1, 1, tzinfo=timezone.utc
        ),
        last_used_at=None,
        deleted_at=None,
    )

    cliente.get_api_key_identity.return_value = identidad

    sesion["rt_thread_id"] = "hilo-anterior"
    sesion["rt_mensajes"] = ["mensaje anterior"]

    app._acceder_api_key(
        cliente,
        " clave-original-ficticia ",
    )

    assert sesion["rt_modo_acceso"] == "original"
    assert sesion["rt_api_key"] == "clave-original-ficticia"
    assert sesion["rt_rol"] == role
    assert sesion["rt_api_key_id"] is None
    assert sesion["rt_session_token"] is None
    assert sesion["rt_thread_id"] is None
    assert sesion["rt_mensajes"] == []

    cliente.get_api_key_identity.assert_called_once_with(
        "clave-original-ficticia",
    )


@pytest.mark.parametrize(
    "secreto",
    [
        "",
        "   ",
        "clave con espacios",
        "clave-con-ñ",
        "clave\x00invalida",
    ],
)
def test_acceder_api_key_invalida(
    cliente,
    sesion,
    secreto,
):
    with pytest.raises(ValueError):
        app._acceder_api_key(cliente, secreto)

    cliente.get_api_key_identity.assert_not_called()


def test_acceder_api_key_con_sesion_activa(sesion, cliente):
    sesion["rt_session_token"] = "token-ficticio"

    with pytest.raises(ValueError):
        app._acceder_api_key(
            cliente,
            "clave-original-ficticia",
        )

    cliente.get_api_key_identity.assert_not_called()


def test_acceder_api_key_fallo_remoto(sesion, cliente):
    sesion.update({
        "rt_modo_acceso": "anonimo",
        "rt_api_key": "clave-anterior",
        "rt_rol": ApiKeyRole.FREE,
    })

    cliente.get_api_key_identity.side_effect = ErrorTransporte()

    with pytest.raises(ErrorTransporte):
        app._acceder_api_key(
            cliente,
            "nueva-clave-ficticia",
        )

    assert sesion["rt_modo_acceso"] == "anonimo"
    assert sesion["rt_api_key"] == "clave-anterior"
    assert sesion["rt_rol"] == ApiKeyRole.FREE


# =========================================================
# GESTIÓN Y SELECCIÓN DE API KEYS
# =========================================================


@pytest.fixture
def cuenta_autenticada(sesion, usuario):
    """Establece una cuenta sin credencial seleccionada."""
    sesion.update({
        "rt_modo_acceso": "sesion",
        "rt_session_token": "token-ficticio",
        "rt_usuario": usuario,
    })

    return sesion


@pytest.fixture
def clave_registrada(usuario):
    """Proporciona los metadatos de una clave propia."""
    return ApiKeyOut(
        id=UUID("550e8400-e29b-41d4-a716-446655440005"),
        role=ApiKeyRole.USER,
        user_id=usuario.id,
        is_active=True,
        created_at=datetime(
            2026, 1, 1, tzinfo=timezone.utc
        ),
        last_used_at=None,
        deleted_at=None,
    )


@pytest.fixture
def cuenta_con_clave(
    cuenta_autenticada,
    clave_registrada,
):
    """Establece una cuenta con una credencial seleccionada."""
    cuenta_autenticada.update({
        "rt_api_keys": [clave_registrada],
        "rt_api_key_id": clave_registrada.id,
        "rt_rol": clave_registrada.role,
    })

    return cuenta_autenticada



def test_actualizar_claves(
    cuenta_autenticada,
    cliente,
    clave_registrada,
):
    cliente.list_api_keys.return_value = [clave_registrada]

    resultado = app._actualizar_claves(cliente)

    assert resultado == [clave_registrada]
    assert cuenta_autenticada["rt_api_keys"] == resultado
    assert cuenta_autenticada["rt_api_key_id"] is None

    cliente.list_api_keys.assert_called_once_with(
        "token-ficticio",
    )


def test_actualizar_claves_sin_cuenta(sesion, cliente):
    with pytest.raises(ValueError):
        app._actualizar_claves(cliente)

    cliente.list_api_keys.assert_not_called()


def test_actualizar_claves_conserva_conversacion(
    cuenta_con_clave,
    cliente,
    clave_registrada,
):
    cuenta_con_clave["rt_thread_id"] = "hilo-anterior"
    cliente.list_api_keys.return_value = [clave_registrada]

    app._actualizar_claves(cliente)

    assert cuenta_con_clave["rt_thread_id"] == "hilo-anterior"
    assert cuenta_con_clave["rt_api_key_id"] == clave_registrada.id


def test_actualizar_clave_desactivada(
    cuenta_con_clave,
    cliente,
    clave_registrada,
):
    cuenta_con_clave["rt_thread_id"] = "hilo-anterior"

    inactiva = clave_registrada.model_copy(
        update={"is_active": False},
    )

    cliente.list_api_keys.return_value = [inactiva]

    app._actualizar_claves(cliente)

    assert cuenta_con_clave["rt_thread_id"] is None
    assert cuenta_con_clave["rt_api_key_id"] == inactiva.id
    assert app._clave_seleccionada().is_active is False
    assert app._credenciales_asistente() is None


def test_actualizar_clave_desaparecida(
    cuenta_con_clave,
    cliente,
):
    cuenta_con_clave["rt_thread_id"] = "hilo-anterior"
    cuenta_con_clave["rt_mensajes"] = ["mensaje anterior"]

    cliente.list_api_keys.return_value = []

    app._actualizar_claves(cliente)

    assert cuenta_con_clave["rt_thread_id"] is None
    assert cuenta_con_clave["rt_mensajes"] == []
    assert cuenta_con_clave["rt_api_key_id"] is None
    assert cuenta_con_clave["rt_rol"] is None
    assert cuenta_con_clave["rt_api_keys"] == []



@pytest.mark.parametrize(
    "role",
    [ApiKeyRole.FREE, ApiKeyRole.USER],
)
def test_emitir_clave(
    cuenta_autenticada,
    cliente,
    clave_registrada,
    role,
):
    resultado = ApiKeyCreatedOut(
        **{
            **clave_registrada.model_dump(),
            "role": role,
            "api_key": "secreto-original-ficticio",
        }
    )

    cliente.create_user_api_key.return_value = resultado

    emitida = app._emitir_clave(cliente, role)

    assert emitida.api_key == "secreto-original-ficticio"
    assert emitida.role == role

    claves = cuenta_autenticada["rt_api_keys"]

    assert len(claves) == 1
    assert type(claves[0]) is ApiKeyOut
    assert claves[0].role == role
    assert "api_key" not in claves[0].model_dump()

    assert cuenta_autenticada["rt_api_key"] is None
    assert cuenta_autenticada["rt_api_key_id"] is None

    cliente.create_user_api_key.assert_called_once_with(
        ApiKeyCreateIn(role=role),
        "token-ficticio",
    )

    cliente.list_api_keys.assert_not_called()


def test_emitir_clave_timeout(
    cuenta_autenticada,
    cliente,
):
    cliente.create_user_api_key.side_effect = (
        ErrorTransporte(timeout=True)
    )

    with pytest.raises(ErrorTransporte):
        app._emitir_clave(cliente, ApiKeyRole.FREE)

    assert cuenta_autenticada["rt_api_keys"] == []
    assert cuenta_autenticada["rt_api_key_id"] is None

    cliente.create_user_api_key.assert_called_once()



@pytest.mark.parametrize("is_active", [True, False])
def test_seleccionar_clave(
    cuenta_autenticada,
    cliente,
    clave_registrada,
    is_active,
):
    clave = clave_registrada.model_copy(
        update={"is_active": is_active},
    )

    cliente.get_api_key.return_value = clave

    cuenta_autenticada["rt_thread_id"] = "hilo-anterior"
    cuenta_autenticada["rt_mensajes"] = ["mensaje anterior"]
    cuenta_autenticada["rt_usar_ubicacion"] = True

    app._seleccionar_clave(cliente, clave.id)

    assert cuenta_autenticada["rt_api_key_id"] == clave.id
    assert cuenta_autenticada["rt_rol"] == clave.role
    assert cuenta_autenticada["rt_thread_id"] is None
    assert cuenta_autenticada["rt_mensajes"] == []
    assert cuenta_autenticada["rt_usar_ubicacion"] is False
    assert app._clave_seleccionada() == clave

    cliente.get_api_key.assert_called_once_with(
        clave.id,
        "token-ficticio",
    )

    if is_active:
        assert app._credenciales_asistente() == {
            "session_token": "token-ficticio",
            "api_key_id": clave.id,
        }

    else:
        assert app._credenciales_asistente() is None


def test_seleccionar_misma_clave(
    cuenta_con_clave,
    cliente,
    clave_registrada,
):
    cuenta_con_clave["rt_thread_id"] = "hilo-anterior"
    cuenta_con_clave["rt_mensajes"] = ["mensaje anterior"]

    cliente.get_api_key.return_value = clave_registrada

    app._seleccionar_clave(
        cliente,
        clave_registrada.id,
    )

    assert cuenta_con_clave["rt_thread_id"] == "hilo-anterior"
    assert cuenta_con_clave["rt_mensajes"] == [
        "mensaje anterior",
    ]


def test_seleccionar_otra_clave(
    cuenta_con_clave,
    cliente,
    clave_registrada,
):
    otra = clave_registrada.model_copy(
        update={
            "id": UUID(
                "550e8400-e29b-41d4-a716-446655440006"
            ),
            "role": ApiKeyRole.FREE,
        },
    )

    cuenta_con_clave["rt_thread_id"] = "hilo-anterior"
    cuenta_con_clave["rt_mensajes"] = ["mensaje anterior"]

    cliente.get_api_key.return_value = otra

    app._seleccionar_clave(cliente, otra.id)

    assert cuenta_con_clave["rt_api_key_id"] == otra.id
    assert cuenta_con_clave["rt_rol"] == ApiKeyRole.FREE
    assert cuenta_con_clave["rt_thread_id"] is None
    assert cuenta_con_clave["rt_mensajes"] == []


def test_seleccionar_clave_fallo_remoto(
    cuenta_con_clave,
    cliente,
    clave_registrada,
):
    cuenta_con_clave["rt_thread_id"] = "hilo-anterior"

    cliente.get_api_key.side_effect = ErrorTransporte()

    with pytest.raises(ErrorTransporte):
        app._seleccionar_clave(
            cliente,
            clave_registrada.id,
        )

    assert cuenta_con_clave["rt_api_key_id"] == clave_registrada.id
    assert cuenta_con_clave["rt_thread_id"] == "hilo-anterior"



def test_credenciales_sin_autenticacion(sesion):
    assert app._credenciales_asistente() is None


def test_credenciales_cuenta_sin_clave(cuenta_autenticada):
    assert app._credenciales_asistente() is None


@pytest.mark.parametrize(
    "modo, role",
    [
        ("anonimo", ApiKeyRole.FREE),
        ("original", ApiKeyRole.FREE),
        ("original", ApiKeyRole.USER),
        ("original", ApiKeyRole.ADMIN),
    ],
)
def test_credenciales_originales(sesion, modo, role):
    sesion.update({
        "rt_modo_acceso": modo,
        "rt_api_key": "clave-ficticia",
        "rt_rol": role,
    })

    assert app._credenciales_asistente() == {
        "api_key": "clave-ficticia",
    }


def test_credenciales_clave_activa(
    cuenta_con_clave,
    clave_registrada,
):
    assert app._credenciales_asistente() == {
        "session_token": "token-ficticio",
        "api_key_id": clave_registrada.id,
    }


def test_credenciales_clave_inactiva(
    cuenta_con_clave,
    clave_registrada,
):
    cuenta_con_clave["rt_api_keys"] = [
        clave_registrada.model_copy(
            update={"is_active": False},
        ),
    ]

    assert app._credenciales_asistente() is None



# =========================================================
# PRESENTACIÓN SEGURA
# =========================================================


def test_etiqueta_clave(clave_registrada):
    etiqueta = app._etiqueta_clave(clave_registrada)

    assert "USER" in etiqueta
    assert "Activa" in etiqueta
    assert str(clave_registrada.id)[:8] in etiqueta


def test_etiqueta_clave_inactiva(clave_registrada):
    clave = clave_registrada.model_copy(
        update={"is_active": False},
    )

    assert "Inactiva" in app._etiqueta_clave(clave)


def test_mensaje_error_no_expone_contenido():
    error = ErrorHTTP(
        401,
        ErrorOut(
            code=ErrorCode.INVALID_CREDENTIALS,
            message="secreto-ficticio",
            request_id="550e8400-e29b-41d4-a716-446655440010",
        ),
    )

    mensaje = app._mensaje_error_cliente(error)

    assert "secreto-ficticio" not in mensaje
    assert mensaje == (
        "Las credenciales proporcionadas no son válidas."
    )


def test_mensaje_error_rate_limit():
    error = ErrorHTTP(
        429,
        ErrorOut(
            code=ErrorCode.RATE_LIMIT_EXCEEDED,
            message="Límite alcanzado.",
            request_id="550e8400-e29b-41d4-a716-446655440010",
        ),
        retry_after=30,
    )

    mensaje = app._mensaje_error_cliente(error)

    assert "30 segundos" in mensaje


@pytest.mark.parametrize(
    "error, fragmento",
    [
        (
            ErrorTransporte(timeout=True),
            "No se ha podido confirmar",
        ),
        (
            ErrorTransporte(),
            "comunicación",
        ),
        (
            RespuestaIncompatible(200),
            "no es compatible",
        ),
    ],
)
def test_mensaje_error_local(error, fragmento):
    mensaje = app._mensaje_error_cliente(error)

    assert fragmento in mensaje


def test_gestionar_sesion_caducada(
    cuenta_autenticada,
    monkeypatch,
):
    rerun = Mock()

    monkeypatch.setattr(app.st, "rerun", rerun)
    monkeypatch.setattr(app.st, "error", Mock())

    error = ErrorHTTP(
        401,
        ErrorOut(
            code=ErrorCode.SESSION_EXPIRED,
            message="Sesión caducada.",
            request_id="550e8400-e29b-41d4-a716-446655440010",
        ),
    )

    app._gestionar_error_acceso(error)

    assert cuenta_autenticada["rt_session_token"] is None
    assert cuenta_autenticada["rt_modo_acceso"] is None
    assert cuenta_autenticada["rt_usuario"] is None

    rerun.assert_called_once()



# =========================================================
# CONSULTAS TEXTUALES Y MULTIMODALES
# =========================================================


THREAD_ID = "550e8400-e29b-41d4-a716-446655440020"
APPROVAL_ID = "550e8400-e29b-41d4-a716-446655440021"


@pytest.fixture
def cuenta_anonima(sesion):
    """Establece una credencial Free disponible."""
    sesion.update({
        "rt_modo_acceso": "anonimo",
        "rt_api_key": "clave-free-ficticia",
        "rt_rol": ApiKeyRole.FREE,
    })

    return sesion


@pytest.fixture
def propuesta():
    """Representa una respuesta válida pendiente de HITL."""
    return AskOut(
        thread_id=THREAD_ID,
        respuesta="Las pilas requieren recogida separada.",
        plan=[
            "Separar las pilas.",
            "Llevarlas a un punto autorizado.",
        ],
        plan_aprobado=None,
        done=False,
        pendiente_hitl=True,
        fuentes=[],
        geografia=[],
        abstencion=False,
        motivo=None,
        estado_evidencia="suficiente",
        limitaciones=[],
        turnos_consumidos=1,
        error=None,
        approval_id=APPROVAL_ID,
    )


@pytest.fixture
def archivo_imagen():
    """Simula un archivo recibido por Streamlit."""
    archivo = Mock()
    archivo.name = "residuo.png"
    archivo.type = "image/png"
    archivo.getvalue.return_value = b"imagen-ficticia"

    return archivo



def test_ubicacion_no_autorizada(sesion):
    sesion["rt_latitud"] = 40.4168
    sesion["rt_longitud"] = -3.7038

    assert app._ubicacion() is None


def test_ubicacion_autorizada(sesion):
    sesion.update({
        "rt_usar_ubicacion": True,
        "rt_latitud": 40.4168,
        "rt_longitud": -3.7038,
    })

    assert app._ubicacion() == UbicacionIn(
        latitud=40.4168,
        longitud=-3.7038,
    )


@pytest.mark.parametrize(
    "latitud, longitud",
    [
        (None, None),
        (40.4168, None),
        (None, -3.7038),
        (91.0, 0.0),
        (0.0, 181.0),
        (float("nan"), 0.0),
    ],
)
def test_ubicacion_invalida(sesion, latitud, longitud):
    sesion.update({
        "rt_usar_ubicacion": True,
        "rt_latitud": latitud,
        "rt_longitud": longitud,
    })

    with pytest.raises(ValueError):
        app._ubicacion()



def test_consultar_texto(
    cuenta_anonima,
    cliente,
    propuesta,
):
    cliente.ask.return_value = propuesta

    app._consultar(
        cliente,
        "  ¿Dónde tiro las pilas?  ",
    )

    cliente.ask.assert_called_once_with(
        AskIn(
            pregunta="¿Dónde tiro las pilas?",
            auto_aprobar=False,
            max_steps=cuenta_anonima["rt_max_steps"],
        ),
        api_key="clave-free-ficticia",
    )

    cliente.ask_image.assert_not_called()

    assert cuenta_anonima["rt_thread_id"] == THREAD_ID
    assert cuenta_anonima["rt_estado"] == propuesta
    assert cuenta_anonima["rt_peticion_en_curso"] is False
    assert len(cuenta_anonima["rt_mensajes"]) == 2

    respuesta = cuenta_anonima["rt_mensajes"][1]

    assert respuesta["texto"] == propuesta.respuesta
    assert respuesta["plan"] == propuesta.plan
    assert respuesta["approval_id"] == APPROVAL_ID


def test_consultar_respuesta_previa(
    cuenta_anonima,
    cliente,
):
    respuesta = AskOut(
        thread_id=None,
        respuesta="Describe el material del residuo.",
        plan=[],
        plan_aprobado=None,
        done=False,
        pendiente_hitl=False,
        fuentes=[],
        geografia=[],
        abstencion=True,
        motivo=None,
        estado_evidencia="insuficiente",
        limitaciones=[],
        turnos_consumidos=0,
        error=None,
        approval_id=None,
    )

    cliente.ask.return_value = respuesta

    app._consultar(cliente, "¿Dónde tiro esto?")

    assert cuenta_anonima["rt_thread_id"] is None
    assert cuenta_anonima["rt_estado"] == respuesta
    assert app._motivo_bloqueo_consulta() is None
    assert len(cuenta_anonima["rt_mensajes"]) == 2


@pytest.mark.parametrize(
    "pregunta",
    ["", "   ", "a" * 501],
)
def test_consultar_pregunta_invalida(
    cuenta_anonima,
    cliente,
    pregunta,
):
    app._consultar(cliente, pregunta)

    cliente.ask.assert_not_called()
    cliente.ask_image.assert_not_called()

    assert cuenta_anonima["rt_mensajes"] == []
    assert cuenta_anonima["rt_peticion_en_curso"] is False
    assert cuenta_anonima["rt_aviso"][0] == "error"


def test_consultar_sin_credencial(sesion, cliente):
    app._consultar(cliente, "¿Dónde tiro las pilas?")

    cliente.ask.assert_not_called()
    assert sesion["rt_mensajes"] == []


@pytest.mark.parametrize(
    "variable, valor",
    [
        ("rt_peticion_en_curso", True),
        ("rt_hilo_disponible", False),
    ],
)
def test_consultar_hilo_bloqueado(
    cuenta_anonima,
    cliente,
    variable,
    valor,
):
    cuenta_anonima[variable] = valor

    app._consultar(cliente, "Consulta de prueba.")

    cliente.ask.assert_not_called()


def test_consultar_hitl_pendiente(
    cuenta_anonima,
    cliente,
    propuesta,
):
    app._actualizar_estado(propuesta)

    app._consultar(cliente, "Nueva consulta.")

    cliente.ask.assert_not_called()


def test_consultar_hilo_finalizado(
    cuenta_anonima,
    cliente,
    propuesta,
):
    finalizada = propuesta.model_copy(update={
        "pendiente_hitl": False,
        "done": True,
        "plan_aprobado": True,
        "approval_id": None,
    })

    app._actualizar_estado(finalizada)

    app._consultar(cliente, "Nueva consulta.")

    cliente.ask.assert_not_called()


def test_consultar_limite_turnos(
    cuenta_anonima,
    cliente,
    propuesta,
):
    agotada = propuesta.model_copy(update={
        "pendiente_hitl": False,
        "plan_aprobado": False,
        "approval_id": None,
        "plan": [],
        "turnos_consumidos": MAX_TURNS_DEFAULT,
    })

    app._actualizar_estado(agotada)

    app._consultar(cliente, "Nueva consulta.")

    cliente.ask.assert_not_called()



def test_consultar_imagen(
    cuenta_con_clave,
    cliente,
    propuesta,
    archivo_imagen,
    clave_registrada,
):
    cliente.ask_image.return_value = propuesta

    version = cuenta_con_clave["rt_version_imagen"]

    app._consultar(
        cliente,
        "Identifica este residuo.",
        archivo_imagen,
    )

    cliente.ask_image.assert_called_once_with(
        AskIn(
            pregunta="Identifica este residuo.",
            auto_aprobar=False,
            max_steps=cuenta_con_clave["rt_max_steps"],
        ),
        "residuo.png",
        b"imagen-ficticia",
        "image/png",
        session_token="token-ficticio",
        api_key_id=clave_registrada.id,
    )

    cliente.ask.assert_not_called()

    assert cuenta_con_clave["rt_estado"] == propuesta
    assert cuenta_con_clave["rt_version_imagen"] == version + 1
    assert cuenta_con_clave["rt_mensajes"][0]["imagen"] == (
        "residuo.png"
    )


def test_consultar_imagen_free(
    cuenta_anonima,
    cliente,
    archivo_imagen,
):
    app._consultar(
        cliente,
        "Identifica este residuo.",
        archivo_imagen,
    )

    cliente.ask_image.assert_not_called()
    cliente.ask.assert_not_called()
    archivo_imagen.getvalue.assert_not_called()


@pytest.mark.parametrize(
    "role, esperado",
    [
        (ApiKeyRole.FREE, False),
        (ApiKeyRole.USER, True),
        (ApiKeyRole.ADMIN, True),
    ],
)
def test_permisos_imagen(sesion, role, esperado):
    sesion.update({
        "rt_modo_acceso": "original",
        "rt_api_key": "clave-ficticia",
        "rt_rol": role,
    })

    assert app._permite_imagen() is esperado



@pytest.mark.parametrize(
    "error",
    [
        ErrorTransporte(timeout=True),
        ErrorTransporte(),
        RespuestaIncompatible(200),
    ],
)
def test_consulta_resultado_incierto(
    cuenta_anonima,
    cliente,
    error,
):
    cliente.ask.side_effect = error

    app._consultar(cliente, "Consulta de prueba.")

    assert cuenta_anonima["rt_hilo_disponible"] is False
    assert cuenta_anonima["rt_peticion_en_curso"] is False
    assert cuenta_anonima["rt_estado"] is None
    assert cuenta_anonima["rt_mensajes"] == []

    app._consultar(cliente, "Segundo intento.")

    cliente.ask.assert_called_once()


@pytest.mark.parametrize(
    "status_code, codigo, disponible",
    [
        (429, ErrorCode.RATE_LIMIT_EXCEEDED, True),
        (503, ErrorCode.SERVER_BUSY, True),
        (504, ErrorCode.AGENT_TIMEOUT, False),
        (500, ErrorCode.INTERNAL_SERVER_ERROR, False),
        (409, ErrorCode.THREAD_STATE_LOST, False),
        (409, ErrorCode.THREAD_BUSY, False),
    ],
)
def test_consulta_error_http(
    cuenta_anonima,
    cliente,
    status_code,
    codigo,
    disponible,
):
    cliente.ask.side_effect = ErrorHTTP(
        status_code,
        ErrorOut(
            code=codigo,
            message="Error de prueba.",
            request_id="550e8400-e29b-41d4-a716-446655440010",
        ),
    )

    app._consultar(cliente, "Consulta de prueba.")

    assert cuenta_anonima["rt_hilo_disponible"] is disponible
    assert cuenta_anonima["rt_peticion_en_curso"] is False
    assert cuenta_anonima["rt_mensajes"] == []


def test_consulta_thread_id_incompatible(
    cuenta_anonima,
    cliente,
    propuesta,
):
    cuenta_anonima["rt_thread_id"] = (
        "550e8400-e29b-41d4-a716-446655440099"
    )

    cliente.ask.return_value = propuesta

    app._consultar(cliente, "Consulta de prueba.")

    assert cuenta_anonima["rt_hilo_disponible"] is False
    assert cuenta_anonima["rt_estado"] is None
    assert cuenta_anonima["rt_mensajes"] == []


def test_consulta_aprobacion_inesperada(
    cuenta_anonima,
    cliente,
    propuesta,
):
    cliente.ask.return_value = propuesta.model_copy(update={
        "done": True,
        "pendiente_hitl": False,
        "plan_aprobado": True,
        "approval_id": None,
    })

    app._consultar(cliente, "Consulta de prueba.")

    assert cuenta_anonima["rt_hilo_disponible"] is False
    assert cuenta_anonima["rt_mensajes"] == []



# =========================================================
# VISUALIZACIÓN DE RESULTADOS
# =========================================================


@pytest.fixture
def interfaz(monkeypatch):
    """Simula los componentes visuales de Streamlit."""
    componentes = {}

    nombres = (
        "expander",
        "chat_message",
        "text",
        "caption",
        "link_button",
        "info",
        "warning",
        "success",
        "dataframe",
        "map",
        "markdown",
        "write",
        "json",
    )

    for nombre in nombres:
        componente = MagicMock()

        monkeypatch.setattr(
            app.st,
            nombre,
            componente,
        )

        componentes[nombre] = componente

    return componentes



@pytest.mark.parametrize("con_url", [True, False])
def test_mostrar_fuentes(interfaz, con_url):
    fuente = FuenteOut(
        chunk_id="chunk-001",
        source="Documento municipal",
        url=(
            "https://www.madrid.es/"
            if con_url
            else None
        ),
        rol="residuos",
    )

    app._mostrar_fuentes([
        fuente.model_dump(mode="json"),
    ])

    interfaz["text"].assert_called_once_with(
        "[chunk-001] Documento municipal",
    )

    if con_url:
        interfaz["link_button"].assert_called_once_with(
            "Consultar fuente",
            "https://www.madrid.es/",
        )

    else:
        interfaz["link_button"].assert_not_called()


def test_mostrar_fuentes_vacias(interfaz):
    app._mostrar_fuentes([])

    interfaz["caption"].assert_called_once()
    interfaz["link_button"].assert_not_called()



@pytest.fixture
def resultado_geografico():
    """Representa una búsqueda geográfica válida."""
    punto = PuntoLimpioOut(
        tipo="proximidad",
        direccion="Dirección ficticia",
        distrito="Centro",
        latitud=40.4168,
        longitud=-3.7038,
        distancia_metros=230.0,
    )

    return GeografiaOut(
        fuente="api",
        tipo_solicitado="proximidad",
        radio_metros=1500,
        total_encontrados=1,
        puntos=[punto],
    )


@pytest.mark.parametrize("mostrar_mapa", [True, False])
def test_mostrar_geografia(
    sesion,
    interfaz,
    resultado_geografico,
    mostrar_mapa,
):
    sesion["rt_mostrar_mapa"] = mostrar_mapa

    app._mostrar_geografia([
        resultado_geografico.model_dump(mode="json"),
    ])

    interfaz["dataframe"].assert_called_once()

    tabla = interfaz["dataframe"].call_args.args[0]

    assert tabla.iloc[0]["Dirección"] == "Dirección ficticia"
    assert tabla.iloc[0]["Distrito"] == "Centro"
    assert tabla.iloc[0]["Distancia (m)"] == 230.0

    if mostrar_mapa:
        interfaz["map"].assert_called_once()

        mapa = interfaz["map"].call_args.args[0]

        assert mapa.iloc[0]["lat"] == 40.4168
        assert mapa.iloc[0]["lon"] == -3.7038

    else:
        interfaz["map"].assert_not_called()


def test_mostrar_geografia_sin_coincidencias(
    interfaz,
):
    resultado = GeografiaOut(
        fuente="api",
        tipo_solicitado="todos",
        radio_metros=1500,
        total_encontrados=0,
        puntos=[],
    )

    app._mostrar_geografia([
        resultado.model_dump(mode="json"),
    ])

    interfaz["info"].assert_called_once()
    interfaz["dataframe"].assert_not_called()
    interfaz["map"].assert_not_called()


def test_mostrar_geografia_respaldo_local(
    sesion,
    interfaz,
    resultado_geografico,
):
    resultado = resultado_geografico.model_copy(
        update={
            "fuente": "corpus_local",
            "aviso": "Resultados del respaldo documental.",
        }
    )

    app._mostrar_geografia([
        resultado.model_dump(mode="json"),
    ])

    interfaz["warning"].assert_called_once()

    interfaz["info"].assert_called_once_with(
        "Resultados del respaldo documental.",
    )

    interfaz["dataframe"].assert_called_once()



def test_mostrar_chat(
    sesion,
    interfaz,
    propuesta,
):
    sesion["rt_mensajes"].append({
        "rol": "user",
        "texto": "¿Dónde tiro las pilas?",
        "imagen": None,
    })

    app._registrar_respuesta(propuesta)
    app._mostrar_chat()

    assert interfaz["chat_message"].call_count == 2

    interfaz["markdown"].assert_any_call(
        propuesta.respuesta,
        unsafe_allow_html=False,
    )

    interfaz["write"].assert_any_call(
        f"1. {propuesta.plan[0]}"
    )


@pytest.mark.parametrize(
    "decision, componente",
    [
        ("aprobado", "success"),
        ("rechazado", "warning"),
    ],
)
def test_mostrar_decision_chat(
    sesion,
    interfaz,
    propuesta,
    decision,
    componente,
):
    app._registrar_respuesta(propuesta)

    sesion["rt_mensajes"][0]["decision"] = decision

    app._mostrar_chat()

    interfaz[componente].assert_called_once()



def test_diagnostico_desactivado(
    sesion,
    interfaz,
    propuesta,
):
    app._mostrar_diagnostico(propuesta)

    interfaz["expander"].assert_not_called()
    interfaz["json"].assert_not_called()


def test_diagnostico_sin_respuesta(sesion, interfaz):
    sesion["rt_mostrar_debug"] = True

    app._mostrar_diagnostico(None)

    interfaz["json"].assert_called_once()
    interfaz["caption"].assert_called_once()


def test_diagnostico_publico(
    sesion,
    interfaz,
    propuesta,
):
    sesion["rt_mostrar_debug"] = True
    app._actualizar_estado(propuesta)

    app._mostrar_diagnostico(propuesta)

    assert interfaz["json"].call_count == 2

    datos = interfaz["json"].call_args.args[0]

    assert datos["thread_id"] == propuesta.thread_id
    assert datos["pendiente_hitl"] is True
    assert datos["turnos_consumidos"] == 1

    assert "log" not in datos
    assert "traza_tools" not in datos
    assert "tool_calls_turno" not in datos
    assert "api_key" not in datos
    assert "session_token" not in datos



# =========================================================
# SUPERVISIÓN HUMANA — HITL
# =========================================================


@pytest.fixture
def hitl_pendiente(cuenta_anonima, propuesta):
    """Establece una propuesta operativa pendiente de decisión."""
    app._actualizar_estado(propuesta)
    app._registrar_respuesta(propuesta)

    return cuenta_anonima


def _resultado_hitl(
    propuesta: AskOut,
    aprobado: bool,
) -> AskOut:
    """Construye una respuesta válida de resolución de HITL."""
    datos = propuesta.model_dump(mode="json")

    datos.update({
        "plan_aprobado": aprobado,
        "pendiente_hitl": False,
        "approval_id": None,
        "done": aprobado,
    })

    if not aprobado:
        datos.update({
            "respuesta": (
                "Plan rechazado. Puedes reformular tu consulta."
            ),
            "plan": [],
            "fuentes": [],
            "geografia": [],
            "abstencion": True,
            "estado_evidencia": "insuficiente",
        })

    return AskOut.model_validate(datos)



def test_hitl_disponible(hitl_pendiente):
    assert app._puede_resolver_hitl() is True


def test_hitl_sin_propuesta(cuenta_anonima):
    assert app._puede_resolver_hitl() is False


@pytest.mark.parametrize(
    "variable, valor",
    [
        ("rt_peticion_en_curso", True),
        ("rt_hilo_disponible", False),
        ("rt_api_key", None),
        ("rt_thread_id", None),
        (
            "rt_thread_id",
            "550e8400-e29b-41d4-a716-446655440099",
        ),
    ],
)
def test_hitl_bloqueado(
    hitl_pendiente,
    cliente,
    variable,
    valor,
):
    hitl_pendiente[variable] = valor

    assert app._puede_resolver_hitl() is False

    app._resolver_hitl(cliente, True)

    cliente.approve.assert_not_called()


def test_hitl_disponible_ultimo_turno(
    hitl_pendiente,
    propuesta,
):
    propuesta_final = propuesta.model_copy(
        update={
            "turnos_consumidos": MAX_TURNS_DEFAULT,
        }
    )

    app._actualizar_estado(propuesta_final)

    assert app._puede_resolver_hitl() is True
    assert app._motivo_bloqueo_consulta() is not None



@pytest.mark.parametrize("aprobado", [True, False])
def test_resolver_hitl(
    hitl_pendiente,
    cliente,
    propuesta,
    aprobado,
):
    resultado = _resultado_hitl(
        propuesta,
        aprobado,
    )

    cliente.approve.return_value = resultado

    app._resolver_hitl(cliente, aprobado)

    cliente.approve.assert_called_once_with(
        ApproveIn(
            thread_id=THREAD_ID,
            approval_id=APPROVAL_ID,
            aprobado=aprobado,
        ),
        api_key="clave-free-ficticia",
    )

    assert hitl_pendiente["rt_estado"] == resultado
    assert hitl_pendiente["rt_thread_id"] == THREAD_ID
    assert hitl_pendiente["rt_peticion_en_curso"] is False
    assert hitl_pendiente["rt_hilo_disponible"] is True

    assert resultado.turnos_consumidos == 1
    assert app._puede_resolver_hitl() is False

    registro = hitl_pendiente["rt_mensajes"][0]

    assert registro["plan"] == propuesta.plan

    if aprobado:
        assert registro["decision"] == "aprobado"
        assert app._motivo_bloqueo_consulta() is not None

    else:
        assert registro["decision"] == "rechazado"
        assert registro["respuesta_decision"] == (
            resultado.respuesta
        )
        assert app._motivo_bloqueo_consulta() is None


def test_resolver_hitl_cuenta_autenticada(
    cuenta_con_clave,
    cliente,
    propuesta,
    clave_registrada,
):
    app._actualizar_estado(propuesta)
    app._registrar_respuesta(propuesta)

    cliente.approve.return_value = _resultado_hitl(
        propuesta,
        True,
    )

    app._resolver_hitl(cliente, True)

    cliente.approve.assert_called_once_with(
        ApproveIn(
            thread_id=THREAD_ID,
            approval_id=APPROVAL_ID,
            aprobado=True,
        ),
        session_token="token-ficticio",
        api_key_id=clave_registrada.id,
    )


def test_rechazar_ultimo_turno(
    hitl_pendiente,
    cliente,
    propuesta,
):
    propuesta_final = propuesta.model_copy(
        update={
            "turnos_consumidos": MAX_TURNS_DEFAULT,
        }
    )

    app._actualizar_estado(propuesta_final)

    cliente.approve.return_value = _resultado_hitl(
        propuesta_final,
        False,
    )

    app._resolver_hitl(cliente, False)

    assert app._puede_resolver_hitl() is False
    assert app._motivo_bloqueo_consulta() is not None

    assert "límite" in hitl_pendiente["rt_aviso"][1]


def test_hitl_no_duplica_decision(
    hitl_pendiente,
    cliente,
    propuesta,
):
    cliente.approve.return_value = _resultado_hitl(
        propuesta,
        True,
    )

    app._resolver_hitl(cliente, True)
    app._resolver_hitl(cliente, True)

    cliente.approve.assert_called_once()



def test_reformular_despues_rechazo(
    hitl_pendiente,
    cliente,
    propuesta,
):
    cliente.approve.return_value = _resultado_hitl(
        propuesta,
        False,
    )

    app._resolver_hitl(cliente, False)

    nueva_propuesta = propuesta.model_copy(update={
        "turnos_consumidos": 2,
        "approval_id": (
            "550e8400-e29b-41d4-a716-446655440022"
        ),
    })

    cliente.ask.return_value = nueva_propuesta

    app._consultar(
        cliente,
        "Reformulo mi consulta sobre las pilas.",
    )

    solicitud = cliente.ask.call_args.args[0]

    assert solicitud.thread_id == THREAD_ID
    assert solicitud.auto_aprobar is False
    assert hitl_pendiente["rt_estado"] == nueva_propuesta

    assert app._puede_resolver_hitl() is True

    registros = hitl_pendiente["rt_mensajes"]

    assert registros[0]["decision"] == "rechazado"
    assert registros[-1]["decision"] is None
    assert registros[-1]["approval_id"] == (
        nueva_propuesta.approval_id
    )



@pytest.mark.parametrize(
    "status_code, codigo, disponible",
    [
        (409, ErrorCode.STALE_APPROVAL, False),
        (409, ErrorCode.NO_PENDING_APPROVAL, False),
        (409, ErrorCode.THREAD_STATE_LOST, False),
        (409, ErrorCode.THREAD_BUSY, False),
        (504, ErrorCode.AGENT_TIMEOUT, False),
        (429, ErrorCode.RATE_LIMIT_EXCEEDED, True),
        (503, ErrorCode.SERVER_BUSY, True),
    ],
)
def test_hitl_error_http(
    hitl_pendiente,
    cliente,
    propuesta,
    status_code,
    codigo,
    disponible,
):
    cliente.approve.side_effect = ErrorHTTP(
        status_code,
        ErrorOut(
            code=codigo,
            message="Error de prueba.",
            request_id=(
                "550e8400-e29b-41d4-a716-446655440010"
            ),
        ),
    )

    app._resolver_hitl(cliente, True)

    assert hitl_pendiente["rt_estado"] == propuesta
    assert hitl_pendiente["rt_hilo_disponible"] is disponible
    assert hitl_pendiente["rt_peticion_en_curso"] is False
    assert hitl_pendiente["rt_mensajes"][0]["decision"] is None

    assert app._puede_resolver_hitl() is disponible



@pytest.mark.parametrize(
    "error",
    [
        ErrorTransporte(timeout=True),
        ErrorTransporte(),
        RespuestaIncompatible(200),
    ],
)
def test_hitl_resultado_incierto(
    hitl_pendiente,
    cliente,
    propuesta,
    error,
):
    cliente.approve.side_effect = error

    app._resolver_hitl(cliente, True)

    assert hitl_pendiente["rt_estado"] == propuesta
    assert hitl_pendiente["rt_hilo_disponible"] is False
    assert hitl_pendiente["rt_peticion_en_curso"] is False
    assert hitl_pendiente["rt_mensajes"][0]["decision"] is None

    assert app._puede_resolver_hitl() is False

    app._resolver_hitl(cliente, True)

    cliente.approve.assert_called_once()



@pytest.mark.parametrize(
    "cambio",
    [
        {
            "thread_id": (
                "550e8400-e29b-41d4-a716-446655440099"
            ),
        },
        {"turnos_consumidos": 2},
    ],
)
def test_hitl_respuesta_incompatible(
    hitl_pendiente,
    cliente,
    propuesta,
    cambio,
):
    resultado = _resultado_hitl(propuesta, True)

    cliente.approve.return_value = resultado.model_copy(
        update=cambio,
    )

    app._resolver_hitl(cliente, True)

    assert hitl_pendiente["rt_estado"] == propuesta
    assert hitl_pendiente["rt_hilo_disponible"] is False
    assert hitl_pendiente["rt_mensajes"][0]["decision"] is None


def test_hitl_decision_contraria(
    hitl_pendiente,
    cliente,
    propuesta,
):
    cliente.approve.return_value = _resultado_hitl(
        propuesta,
        False,
    )

    app._resolver_hitl(cliente, True)

    assert hitl_pendiente["rt_estado"] == propuesta
    assert hitl_pendiente["rt_hilo_disponible"] is False
    assert hitl_pendiente["rt_mensajes"][0]["decision"] is None



# =========================================================
# HISTORIAL PERSISTENTE
# =========================================================


@pytest.fixture
def conversacion_historica(clave_registrada):
    """Proporciona una conversación persistida."""
    return ConversationOut(
        thread_id=THREAD_ID,
        api_key_id=str(clave_registrada.id),
        created_at=datetime(
            2026, 1, 1, 10, 0,
            tzinfo=timezone.utc,
        ),
    )


@pytest.fixture
def mensajes_persistidos():
    """Proporciona los mensajes de una conversación SQL."""
    return [
        MessageOut(
            role="user",
            content="¿Dónde tiro las pilas?",
            created_at=datetime(
                2026, 1, 1, 10, 0,
                tzinfo=timezone.utc,
            ),
        ),
        MessageOut(
            role="assistant",
            content="Deposítalas en un punto autorizado.",
            created_at=datetime(
                2026, 1, 1, 10, 1,
                tzinfo=timezone.utc,
            ),
        ),
    ]



@pytest.mark.parametrize(
    "modo, role, permitido",
    [
        ("anonimo", ApiKeyRole.FREE, False),
        ("original", ApiKeyRole.FREE, False),
        ("original", ApiKeyRole.USER, True),
        ("original", ApiKeyRole.ADMIN, True),
    ],
)
def test_credenciales_historial_original(
    sesion,
    modo,
    role,
    permitido,
):
    sesion.update({
        "rt_modo_acceso": modo,
        "rt_api_key": "clave-ficticia",
        "rt_rol": role,
    })

    resultado = app._credenciales_historial()

    if permitido:
        assert resultado == {
            "api_key": "clave-ficticia",
        }

    else:
        assert resultado is None


def test_historial_sin_identidad(sesion):
    assert app._credenciales_historial() is None


def test_historial_cuenta_sin_clave(cuenta_autenticada):
    assert app._credenciales_historial() is None


@pytest.mark.parametrize(
    "role, activa",
    [
        (ApiKeyRole.FREE, True),
        (ApiKeyRole.FREE, False),
        (ApiKeyRole.USER, True),
        (ApiKeyRole.USER, False),
    ],
)
def test_historial_cuenta_con_clave(
    cuenta_con_clave,
    clave_registrada,
    role,
    activa,
):
    clave = clave_registrada.model_copy(update={
        "role": role,
        "is_active": activa,
    })

    cuenta_con_clave["rt_api_keys"] = [clave]
    cuenta_con_clave["rt_rol"] = role

    assert app._credenciales_historial() == {
        "session_token": "token-ficticio",
        "api_key_id": clave.id,
    }


def test_historial_clave_eliminada(
    cuenta_con_clave,
    clave_registrada,
):
    clave = clave_registrada.model_copy(update={
        "is_active": False,
        "deleted_at": datetime(
            2026, 1, 2,
            tzinfo=timezone.utc,
        ),
    })

    cuenta_con_clave["rt_api_keys"] = [clave]

    assert app._credenciales_historial() is None



def test_actualizar_historial_cuenta(
    cuenta_con_clave,
    cliente,
    conversacion_historica,
    clave_registrada,
):
    cliente.list_key_threads.return_value = [
        conversacion_historica,
    ]

    resultado = app._actualizar_historial(cliente)

    assert resultado == [conversacion_historica]
    assert cuenta_con_clave["rt_historial"] == resultado

    cliente.list_key_threads.assert_called_once_with(
        api_key_id=clave_registrada.id,
        session_token="token-ficticio",
    )

    cliente.list_threads.assert_not_called()


@pytest.mark.parametrize(
    "role",
    [ApiKeyRole.USER, ApiKeyRole.ADMIN],
)
def test_actualizar_historial_original(
    sesion,
    cliente,
    conversacion_historica,
    role,
):
    sesion.update({
        "rt_modo_acceso": "original",
        "rt_api_key": "clave-ficticia",
        "rt_rol": role,
    })

    cliente.list_threads.return_value = [
        conversacion_historica,
    ]

    app._actualizar_historial(cliente)

    cliente.list_threads.assert_called_once_with(
        api_key="clave-ficticia",
    )

    cliente.list_key_threads.assert_not_called()


def test_actualizar_historial_vacio(
    cuenta_con_clave,
    cliente,
):
    cliente.list_key_threads.return_value = []

    assert app._actualizar_historial(cliente) == []
    assert cuenta_con_clave["rt_historial_hilo"] is None
    assert cuenta_con_clave["rt_historial_mensajes"] == []


def test_actualizar_historial_no_autorizado(
    cuenta_anonima,
    cliente,
):
    with pytest.raises(ValueError):
        app._actualizar_historial(cliente)

    cliente.list_threads.assert_not_called()
    cliente.list_key_threads.assert_not_called()


def test_historial_clave_incompatible(
    cuenta_con_clave,
    cliente,
    conversacion_historica,
):
    ajena = conversacion_historica.model_copy(update={
        "api_key_id": (
            "550e8400-e29b-41d4-a716-446655440099"
        ),
    })

    cliente.list_key_threads.return_value = [ajena]

    with pytest.raises(RespuestaIncompatible):
        app._actualizar_historial(cliente)

    assert cuenta_con_clave["rt_historial"] == []



def test_consultar_historial_cuenta(
    cuenta_con_clave,
    cliente,
    clave_registrada,
    conversacion_historica,
    mensajes_persistidos,
):
    cliente.get_key_thread.return_value = (
        conversacion_historica
    )

    cliente.get_key_thread_messages.return_value = (
        mensajes_persistidos
    )

    app._consultar_historial(
        cliente,
        UUID(THREAD_ID),
    )

    credenciales = {
        "thread_id": UUID(THREAD_ID),
        "api_key_id": clave_registrada.id,
        "session_token": "token-ficticio",
    }

    cliente.get_key_thread.assert_called_once_with(
        **credenciales,
    )

    cliente.get_key_thread_messages.assert_called_once_with(
        **credenciales,
    )

    assert cuenta_con_clave["rt_historial_hilo"] == (
        conversacion_historica
    )

    assert cuenta_con_clave["rt_historial_mensajes"] == (
        mensajes_persistidos
    )


def test_consultar_historial_original(
    sesion,
    cliente,
    conversacion_historica,
    mensajes_persistidos,
):
    sesion.update({
        "rt_modo_acceso": "original",
        "rt_api_key": "clave-ficticia",
        "rt_rol": ApiKeyRole.USER,
    })

    cliente.get_thread.return_value = (
        conversacion_historica
    )

    cliente.get_thread_messages.return_value = (
        mensajes_persistidos
    )

    app._consultar_historial(
        cliente,
        UUID(THREAD_ID),
    )

    cliente.get_thread.assert_called_once_with(
        UUID(THREAD_ID),
        api_key="clave-ficticia",
    )

    cliente.get_thread_messages.assert_called_once_with(
        UUID(THREAD_ID),
        api_key="clave-ficticia",
    )

    assert sesion["rt_historial_mensajes"] == (
        mensajes_persistidos
    )


def test_historial_no_modifica_conversacion_activa(
    cuenta_con_clave,
    cliente,
    propuesta,
    conversacion_historica,
    mensajes_persistidos,
):
    app._actualizar_estado(propuesta)
    app._registrar_respuesta(propuesta)

    mensajes_activos = list(
        cuenta_con_clave["rt_mensajes"]
    )

    cliente.get_key_thread.return_value = (
        conversacion_historica
    )

    cliente.get_key_thread_messages.return_value = (
        mensajes_persistidos
    )

    app._consultar_historial(
        cliente,
        UUID(THREAD_ID),
    )

    assert cuenta_con_clave["rt_thread_id"] == THREAD_ID
    assert cuenta_con_clave["rt_estado"] == propuesta
    assert cuenta_con_clave["rt_mensajes"] == mensajes_activos

    assert app._puede_resolver_hitl() is True


def test_historial_detalle_incompatible(
    cuenta_con_clave,
    cliente,
    conversacion_historica,
):
    cliente.get_key_thread.return_value = (
        conversacion_historica.model_copy(update={
            "thread_id": (
                "550e8400-e29b-41d4-a716-446655440099"
            ),
        })
    )

    with pytest.raises(RespuestaIncompatible):
        app._consultar_historial(
            cliente,
            UUID(THREAD_ID),
        )

    cliente.get_key_thread_messages.assert_not_called()

    assert cuenta_con_clave["rt_historial_hilo"] is None


def test_historial_fallo_recuperacion_mensajes(
    cuenta_con_clave,
    cliente,
    conversacion_historica,
):
    cliente.get_key_thread.return_value = (
        conversacion_historica
    )

    cliente.get_key_thread_messages.side_effect = (
        ErrorTransporte(timeout=True)
    )

    with pytest.raises(ErrorTransporte):
        app._consultar_historial(
            cliente,
            UUID(THREAD_ID),
        )

    assert cuenta_con_clave["rt_historial_hilo"] is None
    assert cuenta_con_clave["rt_historial_mensajes"] == []



def test_error_historial_no_bloquea_hilo(
    cuenta_con_clave,
    propuesta,
    conversacion_historica,
):
    app._actualizar_estado(propuesta)

    cuenta_con_clave["rt_historial"] = [
        conversacion_historica,
    ]

    app._gestionar_error_historial(
        ErrorTransporte(timeout=True),
    )

    assert cuenta_con_clave["rt_historial"] == []
    assert cuenta_con_clave["rt_hilo_disponible"] is True
    assert cuenta_con_clave["rt_estado"] == propuesta

    assert app._puede_resolver_hitl() is True


def test_error_historial_sesion_caducada(
    cuenta_con_clave,
):
    error = ErrorHTTP(
        401,
        ErrorOut(
            code=ErrorCode.SESSION_EXPIRED,
            message="Sesión caducada.",
            request_id=(
                "550e8400-e29b-41d4-a716-446655440010"
            ),
        ),
    )

    app._gestionar_error_historial(error)

    assert cuenta_con_clave["rt_session_token"] is None
    assert cuenta_con_clave["rt_usuario"] is None
    assert cuenta_con_clave["rt_api_key_id"] is None
    assert cuenta_con_clave["rt_historial"] == []



def test_etiqueta_conversacion(conversacion_historica):
    etiqueta = app._etiqueta_conversacion(
        conversacion_historica
    )

    assert "01/01/2026" in etiqueta
    assert "10:00 UTC" in etiqueta
    assert THREAD_ID[:8] in etiqueta


def test_mostrar_mensajes_persistidos(
    interfaz,
    mensajes_persistidos,
):
    app._mostrar_mensajes_persistidos(
        mensajes_persistidos,
    )

    assert interfaz["chat_message"].call_count == 2

    for mensaje in mensajes_persistidos:
        interfaz["markdown"].assert_any_call(
            mensaje.content,
            unsafe_allow_html=False,
        )


def test_mostrar_historial_sin_mensajes(interfaz):
    app._mostrar_mensajes_persistidos([])

    interfaz["info"].assert_called_once()
    interfaz["chat_message"].assert_not_called()


def test_comprobar_backend_disponible(sesion, cliente):
    cliente.health.return_value = HealthOut(
        status="ok",
        storage="postgres",
    )

    app._comprobar_backend(cliente)

    assert sesion["rt_estado_backend"] == "disponible"

    cliente.health.assert_called_once_with()


def test_comprobar_backend_no_disponible(sesion, cliente):
    cliente.health.side_effect = ErrorTransporte(
        timeout=True,
    )

    app._comprobar_backend(cliente)

    assert sesion["rt_estado_backend"] == "no confirmado"
    assert sesion["rt_hilo_disponible"] is True


def test_rerun_conserva_estado_backend(sesion):
    sesion["rt_estado_backend"] = "disponible"

    app._iniciar_sesion()

    assert sesion["rt_estado_backend"] == "disponible"


def test_registrar_error_diagnostico_http(sesion):
    request_id = "550e8400-e29b-41d4-a716-446655440010"

    error = ErrorHTTP(
        429,
        ErrorOut(
            code=ErrorCode.RATE_LIMIT_EXCEEDED,
            message="Contenido sensible ficticio.",
            request_id=request_id,
        ),
        retry_after=30,
    )

    app._registrar_error_diagnostico(error)

    assert sesion["rt_ultimo_error"] == {
        "tipo": "ErrorHTTP",
        "status_code": 429,
        "code": "RATE_LIMIT_EXCEEDED",
        "request_id": request_id,
    }


@pytest.mark.parametrize("timeout", [True, False])
def test_registrar_error_diagnostico_transporte(
    sesion,
    timeout,
):
    app._registrar_error_diagnostico(
        ErrorTransporte(timeout=timeout),
    )

    assert sesion["rt_ultimo_error"] == {
        "tipo": "ErrorTransporte",
        "timeout": timeout,
    }


def test_diagnostico_respuesta_incompatible(sesion):
    app._registrar_error_diagnostico(
        RespuestaIncompatible(200),
    )

    assert sesion["rt_ultimo_error"] == {
        "tipo": "RespuestaIncompatible",
    }


def test_nueva_conversacion_invalida_widgets(sesion):
    version_contexto = sesion["rt_version_contexto"]
    version_imagen = sesion["rt_version_imagen"]

    sesion["rt_ultimo_error"] = {
        "tipo": "ErrorTransporte",
    }

    app._nueva_conversacion()

    assert sesion["rt_version_contexto"] == (
        version_contexto + 1
    )

    assert sesion["rt_version_imagen"] == (
        version_imagen + 1
    )

    assert sesion["rt_ultimo_error"] is None
    assert sesion["rt_usar_ubicacion"] is False
    assert sesion["rt_latitud"] is None
    assert sesion["rt_longitud"] is None


@pytest.mark.parametrize(
    "clase",
    ["info", "error", "success"],
)
def test_mostrar_aviso_una_vez(
    sesion,
    monkeypatch,
    clase,
):
    componente = Mock()

    monkeypatch.setattr(
        app.st,
        clase,
        componente,
    )

    sesion["rt_aviso"] = (
        clase,
        "Mensaje de prueba.",
    )

    app._mostrar_aviso()
    app._mostrar_aviso()

    componente.assert_called_once_with(
        "Mensaje de prueba.",
    )

    assert sesion["rt_aviso"] is None


def test_enviar_consulta(
    cuenta_anonima,
    cliente,
    propuesta,
    monkeypatch,
):
    monkeypatch.setattr(
        app.st,
        "spinner",
        MagicMock(),
    )

    rerun = Mock()

    monkeypatch.setattr(
        app.st,
        "rerun",
        rerun,
    )

    cliente.ask.return_value = propuesta

    version = cuenta_anonima["rt_version_accion"]

    app._enviar_consulta(
        cliente,
        "¿Dónde tiro las pilas?",
    )

    cliente.ask.assert_called_once()
    rerun.assert_called_once()

    assert cuenta_anonima["rt_version_accion"] == (
        version + 1
    )

    app._iniciar_sesion()

    cliente.ask.assert_called_once()



# =========================================================
# ARRANQUE DE LA INTERFAZ
# =========================================================


def test_arranque_streamlit(monkeypatch):
    """Comprueba el arranque y un rerun sin peticiones duplicadas."""
    monkeypatch.setenv(
        "API_BASE_URL",
        "http://localhost:8000",
    )

    health = Mock(
        return_value=HealthOut(
            status="ok",
            storage="postgres",
        )
    )

    monkeypatch.setattr(
        ApiClient,
        "health",
        health,
    )

    monkeypatch.setattr(
        ApiClient,
        "_peticion",
        Mock(
            side_effect=AssertionError(
                "Petición HTTP inesperada durante el arranque."
            )
        ),
    )

    interfaz = AppTest.from_file(
        str(Path(__file__).resolve().parents[1] / "app.py"),
        default_timeout=15,
    )

    interfaz.run()

    assert len(interfaz.exception) == 0

    assert interfaz.session_state["rt_estado_backend"] == (
        "disponible"
    )

    assert interfaz.session_state["rt_modo_acceso"] is None
    assert interfaz.session_state["rt_thread_id"] is None

    health.assert_called_once_with()

    interfaz.run()

    assert len(interfaz.exception) == 0

    health.assert_called_once_with()
