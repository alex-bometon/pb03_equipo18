"""Pruebas del estado de sesión de Streamlit."""

import pytest
from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import UUID

import app

from api.error_catalog import ErrorCode
from api_client import (
    ErrorHTTP,
    RespuestaIncompatible,
)
from api.schemas import (
    ApiKeyCreatedOut,
    ApiKeyCreateIn,
    ApiKeyOut,
    ErrorOut,
    LoginOut,
    UserOut,
)
from api_client import ApiClient, ErrorTransporte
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
    ["", "   ", "clave con espacios"],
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
