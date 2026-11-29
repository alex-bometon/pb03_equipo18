"""Cliente HTTP síncrono de ReciclaTIA."""

import os
from typing import TypeVar
from uuid import UUID

import httpx
from dotenv import dotenv_values
from pydantic import TypeAdapter, ValidationError

from api.schemas import (
    ApiKeyCreatedOut,
    ApiKeyCreateIn,
    ApiKeyOut,
    ApproveIn,
    AskIn,
    AskOut,
    ConversationOut,
    ErrorOut,
    HealthOut,
    LoginIn,
    LoginOut,
    MessageOut,
    PasswordChangeIn,
    RegisterIn,
    UserOut,
)
from config import BASE_DIR


API_BASE_URL_DEFAULT = "http://localhost:8000"
HTTP_TIMEOUT_SECONDS = 10.0
ASSISTANT_TIMEOUT_SECONDS = 90.0

T = TypeVar("T")


# =========================================================
# ERRORES DEL CLIENTE
# =========================================================


class ErrorCliente(Exception):
    """Error producido durante la comunicación con la API."""


class ErrorHTTP(ErrorCliente):
    """Error HTTP válido devuelto por el backend."""

    def __init__(
        self,
        status_code: int,
        error: ErrorOut,
        retry_after: int | None = None,
    ) -> None:
        self.status_code = status_code
        self.error = error
        self.retry_after = retry_after

        super().__init__(f"Error HTTP {status_code}: {error.code.value}")


class ErrorTransporte(ErrorCliente):
    """Fallo de comunicación sin una respuesta HTTP confirmada."""

    def __init__(self, timeout: bool = False) -> None:
        self.timeout = timeout

        mensaje = (
            "Se ha agotado el tiempo de espera del cliente."
            if timeout
            else "No se ha podido establecer comunicación con la API."
        )

        super().__init__(mensaje)


class RespuestaIncompatible(ErrorCliente):
    """Respuesta que no cumple el contrato HTTP esperado."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code

        super().__init__(
            "La respuesta del backend no cumple el contrato esperado."
        )


# =========================================================
# CONFIGURACIÓN Y CABECERAS
# =========================================================


def obtener_api_base_url() -> str:
    """Obtiene la URL respetando la prioridad del entorno."""
    valor = os.getenv("API_BASE_URL")

    if valor is None:
        valor = dotenv_values(BASE_DIR / ".env").get("API_BASE_URL")

    if valor is None:
        valor = API_BASE_URL_DEFAULT

    return valor


def _validar_base_url(valor: str) -> str:
    """Valida la dirección base sin admitir credenciales en la URL."""
    try:
        url = httpx.URL(valor.strip())

    except httpx.InvalidURL:
        raise ValueError("API_BASE_URL inválida.") from None

    if (
        url.scheme not in {"http", "https"}
        or not url.host
        or url.userinfo
        or url.query
        or url.fragment
        or url.path not in {"", "/"}
        or url.port == 0
    ):
        raise ValueError("API_BASE_URL inválida.")

    return str(url).rstrip("/")


def _cabeceras(
    *,
    api_key: str | None = None,
    session_token: str | None = None,
    api_key_id: UUID | None = None,
) -> dict[str, str]:
    """Construye las cabeceras de una modalidad de autenticación."""
    if api_key is not None and (
        session_token is not None or api_key_id is not None
    ):
        raise ValueError("No se pueden combinar credenciales.")

    if api_key_id is not None and session_token is None:
        raise ValueError("Seleccionar una clave requiere una sesión.")

    headers = {"Accept": "application/json"}

    if api_key is not None:
        if not api_key.strip():
            raise ValueError("La API key no puede estar vacía.")

        headers["X-API-Key"] = api_key

    if session_token is not None:
        if not session_token.strip():
            raise ValueError("El token de sesión no puede estar vacío.")

        headers["Authorization"] = f"Bearer {session_token}"

    if api_key_id is not None:
        headers["X-API-Key-Id"] = str(api_key_id)

    return headers


def _obtener_retry_after(response: httpx.Response) -> int | None:
    """Obtiene el tiempo de espera indicado por el backend."""
    valor = response.headers.get("Retry-After")

    if valor is None:
        return None

    try:
        segundos = int(valor)

    except ValueError:
        return None

    return segundos if segundos >= 0 else None


# =========================================================
# CLIENTE HTTP
# =========================================================


class ApiClient:
    """Centraliza la comunicación HTTP con el backend."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = _validar_base_url(
            obtener_api_base_url() if base_url is None else base_url
        )
        self._transport = transport

    
    def _peticion(
        self,
        metodo: str,
        ruta: str,
        contrato: TypeAdapter[T],
        *,
        headers: dict[str, str] | None = None,
        json: dict[str, object] | None = None,
        data: dict[str, str] | None = None,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        timeout: float = HTTP_TIMEOUT_SECONDS,
        status_esperado: int = 200,
    ) -> T:
        """Ejecuta una petición y valida su respuesta."""
        try:
            with httpx.Client(
                base_url=self.base_url,
                timeout=timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = client.request(
                    metodo,
                    ruta,
                    headers=headers,
                    json=json,
                    data=data,
                    files=files,
                )

        except httpx.TimeoutException:
            raise ErrorTransporte(timeout=True) from None

        except httpx.RequestError:
            raise ErrorTransporte() from None

        if 400 <= response.status_code <= 599:
            try:
                error = ErrorOut.model_validate_json(response.content)

            except ValidationError:
                raise RespuestaIncompatible(response.status_code) from None

            raise ErrorHTTP(
                response.status_code,
                error,
                _obtener_retry_after(response),
            )

        if response.status_code != status_esperado:
            raise RespuestaIncompatible(response.status_code)

        try:
            if status_esperado == 204:
                if response.content:
                    raise RespuestaIncompatible(response.status_code)

                return contrato.validate_python(None)

            return contrato.validate_json(response.content)

        except ValidationError:
            raise RespuestaIncompatible(response.status_code) from None


    def health(self) -> HealthOut:
        """Consulta la disponibilidad del backend."""
        return self._peticion(
            "GET",
            "/health",
            TypeAdapter(HealthOut),
            headers=_cabeceras(),
        )
    

    def ask(
        self,
        solicitud: AskIn,
        *,
        api_key: str | None = None,
        session_token: str | None = None,
        api_key_id: UUID | None = None,
    ) -> AskOut:
        """Envía una consulta textual al asistente."""
        return self._peticion(
            "POST",
            "/ask",
            TypeAdapter(AskOut),
            headers=_cabeceras(
                api_key=api_key,
                session_token=session_token,
                api_key_id=api_key_id,
            ),
            json=solicitud.model_dump(mode="json"),
            timeout=ASSISTANT_TIMEOUT_SECONDS,
        ) 

    def ask_image(
        self,
        solicitud: AskIn,
        nombre: str,
        contenido: bytes,
        content_type: str,
        *,
        api_key: str | None = None,
        session_token: str | None = None,
        api_key_id: UUID | None = None,
    ) -> AskOut:
        """Envía una consulta multimodal mediante multipart."""
        data = {
            "pregunta": solicitud.pregunta,
            "auto_aprobar": str(solicitud.auto_aprobar).lower(),
        }

        if solicitud.thread_id is not None:
            data["thread_id"] = solicitud.thread_id

        if solicitud.max_steps is not None:
            data["max_steps"] = str(solicitud.max_steps)

        if solicitud.ubicacion is not None:
            data["latitud"] = str(solicitud.ubicacion.latitud)
            data["longitud"] = str(solicitud.ubicacion.longitud)

        files = {"imagen": (nombre, contenido, content_type)}

        return self._peticion(
            "POST",
            "/ask/image",
            TypeAdapter(AskOut),
            headers=_cabeceras(
                api_key=api_key,
                session_token=session_token,
                api_key_id=api_key_id,
            ),
            data=data,
            files=files,
            timeout=ASSISTANT_TIMEOUT_SECONDS,
        )

    def approve(
        self,
        solicitud: ApproveIn,
        *,
        api_key: str | None = None,
        session_token: str | None = None,
        api_key_id: UUID | None = None,
    ) -> AskOut:
        """Envía una decisión humana sobre un plan pendiente."""
        return self._peticion(
            "POST",
            "/approve",
            TypeAdapter(AskOut),
            headers=_cabeceras(
                api_key=api_key,
                session_token=session_token,
                api_key_id=api_key_id,
            ),
            json=solicitud.model_dump(mode="json"),
            timeout=ASSISTANT_TIMEOUT_SECONDS,
        )
    
    def register(self, solicitud: RegisterIn) -> UserOut:
        """Registra una nueva cuenta de usuario."""
        return self._peticion(
            "POST",
            "/auth/register",
            TypeAdapter(UserOut),
            headers=_cabeceras(),
            json={
                "email": solicitud.email,
                "password": solicitud.password.get_secret_value(),
            },
            status_esperado=201,
        )
    
    def login(self, solicitud: LoginIn) -> LoginOut:
        """Autentica al usuario y obtiene su sesión temporal."""
        return self._peticion(
            "POST",
            "/auth/login",
            TypeAdapter(LoginOut),
            headers=_cabeceras(),
            json={
                "email": solicitud.email,
                "password": solicitud.password.get_secret_value(),
            },
        )
    
    def logout(self, session_token: str) -> None:
        """Solicita la invalidación de la sesión utilizada."""
        return self._peticion(
            "POST",
            "/auth/logout",
            TypeAdapter(type(None)),
            headers=_cabeceras(session_token=session_token),
            status_esperado=204,
        )
    
    def me(self, session_token: str) -> UserOut:
        """Consulta el perfil del usuario autenticado."""
        return self._peticion(
            "GET",
            "/auth/me",
            TypeAdapter(UserOut),
            headers=_cabeceras(session_token=session_token),
        )
    
    def get_api_key_identity(
        self,
        api_key: str,
    ) -> ApiKeyOut:
        """Consulta la identidad de una API key original."""
        return self._peticion(
            "GET",
            "/auth/api-key",
            TypeAdapter(ApiKeyOut),
            headers=_cabeceras(api_key=api_key),
        )
    
    def update_password(
        self,
        solicitud: PasswordChangeIn,
        session_token: str,
    ) -> UserOut:
        """Solicita la modificación de la contraseña."""
        return self._peticion(
            "PATCH",
            "/auth/password",
            TypeAdapter(UserOut),
            headers=_cabeceras(session_token=session_token),
            json={
                "current_password": (solicitud.current_password.get_secret_value()),
                "new_password": (solicitud.new_password.get_secret_value()),
            },
        )
    
    def create_anonymous_api_key(self) -> ApiKeyCreatedOut:
        """Solicita una API key Free sin propietario registrado."""
        return self._peticion(
            "POST",
            "/api-keys/free",
            TypeAdapter(ApiKeyCreatedOut),
            headers=_cabeceras(),
            status_esperado=201,
        )
    
    def create_user_api_key(
        self,
        solicitud: ApiKeyCreateIn,
        session_token: str,
    ) -> ApiKeyCreatedOut:
        """Solicita una API key asociada al usuario autenticado."""
        return self._peticion(
            "POST",
            "/api-keys",
            TypeAdapter(ApiKeyCreatedOut),
            headers=_cabeceras(session_token=session_token),
            json=solicitud.model_dump(mode="json"),
            status_esperado=201,
        )
    
    def list_api_keys(
        self,
        session_token: str,
    ) -> list[ApiKeyOut]:
        """Recupera las API keys propias del usuario autenticado."""
        return self._peticion(
            "GET",
            "/api-keys",
            TypeAdapter(list[ApiKeyOut]),
            headers=_cabeceras(session_token=session_token),
        )
    
    def get_api_key(
        self,
        api_key_id: UUID,
        session_token: str,
    ) -> ApiKeyOut:
        """Consulta los metadatos de una API key propia."""
        return self._peticion(
            "GET",
            f"/api-keys/{api_key_id}",
            TypeAdapter(ApiKeyOut),
            headers=_cabeceras(session_token=session_token),
        )
    
    def list_threads(
        self,
        api_key: str,
    ) -> list[ConversationOut]:
        """Lista las conversaciones autorizadas para una API key."""
        return self._peticion(
            "GET",
            "/threads",
            TypeAdapter(list[ConversationOut]),
            headers=_cabeceras(api_key=api_key),
        )

    def get_thread(
        self,
        thread_id: UUID,
        api_key: str,
    ) -> ConversationOut:
        """Consulta una conversación autorizada."""
        return self._peticion(
            "GET",
            f"/threads/{thread_id}",
            TypeAdapter(ConversationOut),
            headers=_cabeceras(api_key=api_key),
        )

    def get_thread_messages(
        self,
        thread_id: UUID,
        api_key: str,
    ) -> list[MessageOut]:
        """Recupera los mensajes persistidos de una conversación."""
        return self._peticion(
            "GET",
            f"/threads/{thread_id}/messages",
            TypeAdapter(list[MessageOut]),
            headers=_cabeceras(api_key=api_key),
        )
    
    def list_key_threads(
        self,
        api_key_id: UUID,
        session_token: str,
    ) -> list[ConversationOut]:
        """Lista las conversaciones de una API key propia."""
        return self._peticion(
            "GET",
            f"/api-keys/{api_key_id}/threads",
            TypeAdapter(list[ConversationOut]),
            headers=_cabeceras(session_token=session_token),
        )

    def get_key_thread(
        self,
        api_key_id: UUID,
        thread_id: UUID,
        session_token: str,
    ) -> ConversationOut:
        """Consulta una conversación de una API key propia."""
        return self._peticion(
            "GET",
            f"/api-keys/{api_key_id}/threads/{thread_id}",
            TypeAdapter(ConversationOut),
            headers=_cabeceras(session_token=session_token),
        )

    def get_key_thread_messages(
        self,
        api_key_id: UUID,
        thread_id: UUID,
        session_token: str,
    ) -> list[MessageOut]:
        """Recupera los mensajes de una conversación propia."""
        return self._peticion(
            "GET",
            f"/api-keys/{api_key_id}/threads/{thread_id}/messages",
            TypeAdapter(list[MessageOut]),
            headers=_cabeceras(session_token=session_token),
        )

