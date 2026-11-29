"""Coordina la admisión y ejecución del asistente desde la API."""


import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
from typing import TypeVar
from threading import BoundedSemaphore, Event, Lock
from uuid import UUID
import logging
from contextvars import copy_context

from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from api.auth_service import translate_db_error
from api.schemas import AskIn, AskOut, UbicacionIn
from api.error_catalog import ErrorCode
from api.errors import ApiError
from api.images import imagen_temporal
from config import MAX_TURNS_LIMIT
from src import db
from src.agent import nuevo_thread_id, obtener_estado_hilo, procesar_turno
from src.state import (
    ESTADOS_IDENTIFICACION_IMAGEN,
    EstadoProducto,
    IdentificacionImagen,
    crear_estado_producto,
)
from src.tools.describir_imagen import identificar_imagen
from src.domain import es_consulta_programacion, evaluar_ambito
from src.generation_validation import MENSAJE_ABSTENCION
from src.rag_intents import (
    MENSAJE_ACLARACION_CONTEXTO,
    MENSAJE_ACLARACION_HORARIO_MOVIL,
    MENSAJE_ACLARACION_PROXIMIDAD,
    consulta_proximidad,
    es_consulta_reparacion_telefonos,
    es_horario_movil_sin_ubicacion,
    requiere_antecedente,
)
from src.agent import (
    aprobar_plan,
    nuevo_thread_id,
    obtener_estado_hilo,
    procesar_turno,
)
from src.observability import registrar_evento
from src.input_validation import validar_pregunta
from api.config import ApiSettings
from api.mappers import to_ask_out
from api.rate_limit import (
    SlidingWindowLog,
    reservar_cuota_comercial,
)
from api.request_context import AuthContext
from src.text_utils import normalizar_texto

T = TypeVar("T")

class ControlAdmision:
    """Controla la exclusión por hilo y la capacidad del asistente."""

    def __init__(self, max_workers: int) -> None:
        """Inicializa los recursos compartidos de admisión."""
        self._lock = Lock()
        self._hilos_ocupados: set[UUID] = set()
        self._hilos_invalidados: set[UUID] = set()
        self._capacidad = BoundedSemaphore(max_workers)

    @contextmanager
    def reservar_hilo(self, thread_id: UUID) -> Iterator[None]:
        """Reserva exclusivamente una conversación reutilizable."""
        error_code = None

        with self._lock:
            if thread_id in self._hilos_ocupados:
                error_code = ErrorCode.THREAD_BUSY

            elif thread_id in self._hilos_invalidados:
                error_code = ErrorCode.THREAD_STATE_LOST

            else:
                self._hilos_ocupados.add(thread_id)

        if error_code is not None:
            registrar_evento(
                "thread_rejected",
                nivel=logging.WARNING,
                thread_id=thread_id,
                error_code=error_code.value,
            )

            raise ApiError(error_code)

        try:
            yield

        finally:
            with self._lock:
                self._hilos_ocupados.remove(thread_id)

    def invalidar_hilo(self, thread_id: UUID) -> None:
        """Impide reutilizar una conversación inconsistente."""
        with self._lock:
            if thread_id in self._hilos_invalidados:
                return

            self._hilos_invalidados.add(thread_id)

        registrar_evento(
            "checkpoint_invalidated",
            nivel=logging.WARNING,
            thread_id=thread_id,
            error_code=ErrorCode.THREAD_STATE_LOST.value,
        )

    @contextmanager
    def reservar_capacidad(self) -> Iterator[None]:
        """Reserva capacidad de ejecución sin acumular solicitudes."""
        if not self._capacidad.acquire(blocking=False):
            registrar_evento(
                "capacity_exhausted",
                nivel=logging.WARNING,
                error_code=ErrorCode.SERVER_BUSY.value,
            )

            raise ApiError(ErrorCode.SERVER_BUSY)

        try:
            yield

        finally:
            self._capacidad.release()

class PresupuestoEjecucion:
    """Gestiona el plazo y la vigencia de una ejecución."""

    def __init__(
        self,
        timeout_seconds: float,
        *,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        """Establece el plazo absoluto de finalización."""
        self._reloj = reloj
        self._iniciado_en = reloj()
        self.deadline = self._iniciado_en + timeout_seconds
        self._lock = Lock()
        self._invalidado = False
        self._checkpoint_expuesto = False
        self._finalizado_en: float | None = None

    def restante(self) -> float:
        """Devuelve el tiempo disponible hasta el plazo."""
        return max(0.0, self.deadline - self._reloj())

    def comprobar_vigencia(
        self,
        *,
        modifica_checkpoint: bool = False,
    ) -> None:
        """Autoriza una fase si la ejecución continúa vigente."""
        with self._lock:
            if (
                self._invalidado
                or self._reloj() >= self.deadline
            ):
                self._invalidado = True
                raise ApiError(ErrorCode.AGENT_TIMEOUT)

            if modifica_checkpoint:
                self._checkpoint_expuesto = True

    def invalidar(self) -> bool:
        """Invalida la ejecución e indica si expuso el checkpoint."""
        with self._lock:
            self._invalidado = True

            return self._checkpoint_expuesto

    def finalizar(self) -> None:
        """Registra el instante real de finalización."""
        with self._lock:
            self._finalizado_en = self._reloj()

    def finalizo_a_tiempo(self) -> bool:
        """Comprueba si la ejecución terminó dentro del plazo."""
        with self._lock:
            return (
                not self._invalidado
                and self._finalizado_en is not None
                and self._finalizado_en < self.deadline
            )
        
    def duracion_ms(self) -> float | None:
        """Devuelve la duración real de la ejecución finalizada."""
        with self._lock:
            if self._finalizado_en is None:
                return None

            return (self._finalizado_en - self._iniciado_en) * 1000
    

class EjecutorAsistente:
    """Coordina la ejecución costosa y su presupuesto temporal."""

    def __init__(
        self,
        settings: ApiSettings,
        admision: ControlAdmision,
        limitador: SlidingWindowLog,
        *,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        """Inicializa el executor compartido del backend."""
        self._admision = admision
        self._limitador = limitador
        self._timeout_seconds = settings.ASK_TIMEOUT_SECONDS
        self._reloj = reloj

        self._executor = ThreadPoolExecutor(
            max_workers=settings.AGENT_MAX_WORKERS,
        )

    def ejecutar(
        self,
        tarea: Callable[[PresupuestoEjecucion], T],
        recursos: ExitStack,
        *,
        thread_id: UUID,
        contexto_cuota: AuthContext | None,
        al_admitir: Callable[[], None] | None = None,
    ) -> T:
        """Admite una tarea y devuelve su resultado dentro del plazo."""
        recursos.enter_context(self._admision.reservar_capacidad())

        reserva = None

        if contexto_cuota is not None:
            reserva = reservar_cuota_comercial(
                self._limitador,
                contexto_cuota,
            )

        if reserva is not None:
            registrar_evento(
                "quota_reserved",
                thread_id=thread_id,
                ambitos=(reserva[0][0],),
            )

        presupuesto = PresupuestoEjecucion(
            self._timeout_seconds,
            reloj=self._reloj,
        )

        registro_completado = Event()
        registro_correcto = False

        def ejecutar_tarea() -> T:
            """Espera la confirmación y ejecuta la tarea admitida."""
            try:
                registro_completado.wait()

                if not registro_correcto:
                    raise ApiError(ErrorCode.INTERNAL_SERVER_ERROR)

                presupuesto.comprobar_vigencia()

                return tarea(presupuesto)

            finally:
                presupuesto.finalizar()

        contexto = copy_context()

        try:
            futuro = self._executor.submit(
                contexto.run,
                ejecutar_tarea,
            )

        except BaseException:
            if reserva is not None:
                revertida = self._limitador.revertir(*reserva)

                if revertida:
                    registrar_evento(
                        "quota_reverted",
                        thread_id=thread_id,
                        ambitos=(reserva[0][0],),
                    )

            registrar_evento(
                "execution_admission_failed",
                nivel=logging.ERROR,
                thread_id=thread_id,
                error_code=ErrorCode.INTERNAL_SERVER_ERROR.value,
            )

            raise

        try:
            try:
                registrar_evento(
                    "execution_admitted",
                    thread_id=thread_id,
                )

                if al_admitir is not None:
                    al_admitir()

                registro_correcto = True

            finally:
                registro_completado.set()

            terminados, _ = wait(
                (futuro,),
                timeout=presupuesto.restante(),
            )

            if (
                futuro not in terminados
                or not presupuesto.finalizo_a_tiempo()
            ):
                raise ApiError(ErrorCode.AGENT_TIMEOUT)

        except BaseException as exc:
            if presupuesto.invalidar():
                self._admision.invalidar_hilo(thread_id)

            if (
                isinstance(exc, ApiError)
                and exc.code == ErrorCode.AGENT_TIMEOUT
            ):
                registrar_evento(
                    "execution_timeout",
                    nivel=logging.WARNING,
                    thread_id=thread_id,
                    error_code=ErrorCode.AGENT_TIMEOUT.value,
                )

            else:
                registrar_evento(
                    "execution_wait_failed",
                    nivel=logging.ERROR,
                    thread_id=thread_id,
                    error_code=ErrorCode.INTERNAL_SERVER_ERROR.value,
                )

            self._retener_recursos(
                futuro,
                recursos,
                presupuesto=presupuesto,
                thread_id=thread_id,
            )

            raise

        try:
            resultado = futuro.result()

        except BaseException:
            if presupuesto.invalidar():
                self._admision.invalidar_hilo(thread_id)

            registrar_evento(
                "execution_failed",
                nivel=logging.ERROR,
                thread_id=thread_id,
                duration_ms=presupuesto.duracion_ms(),
            )

            raise

        registrar_evento(
            "execution_completed",
            thread_id=thread_id,
            duration_ms=presupuesto.duracion_ms(),
        )

        return resultado

    @staticmethod
    def _retener_recursos(
        futuro: Future,
        recursos: ExitStack,
        *,
        presupuesto: PresupuestoEjecucion,
        thread_id: UUID,
    ) -> None:
        """Conserva las reservas hasta que termine el worker."""
        retenidos = recursos.pop_all()
        contexto = copy_context()

        def finalizar_tardio(terminado: Future) -> None:
            """Registra el descarte y libera los recursos retenidos."""
            try:
                evento = (
                    "execution_cancelled"
                    if terminado.cancelled()
                    else "execution_discarded"
                )

                contexto.run(
                    registrar_evento,
                    evento,
                    nivel=logging.WARNING,
                    thread_id=thread_id,
                    duration_ms=presupuesto.duracion_ms(),
                )

            finally:
                retenidos.close()

        futuro.add_done_callback(finalizar_tardio)

        futuro.cancel()

    def cerrar(self) -> None:
        """Espera la finalización segura durante el apagado."""
        self._executor.shutdown(wait=True, cancel_futures=True)


def _respuesta_previa(
    respuesta: str,
    motivo: str,
    *,
    thread_id: str | None,
    turnos_consumidos: int,
) -> AskOut:
    """Construye una respuesta anterior a la ejecución del agente."""
    return AskOut(
        thread_id=thread_id,
        respuesta=respuesta,
        plan=[],
        plan_aprobado=None,
        done=False,
        pendiente_hitl=False,
        fuentes=[],
        geografia=[],
        abstencion=True,
        motivo=motivo,
        estado_evidencia="insuficiente",
        limitaciones=[],
        turnos_consumidos=turnos_consumidos,
        error=None,
        approval_id=None,
    )


def filtrar_entrada(
    pregunta: str,
    *,
    contexto_revision: str = "",
    ubicacion: UbicacionIn | None = None,
    hay_imagen: bool = False,
    thread_id: str | None = None,
    turnos_consumidos: int = 0,
) -> AskOut | None:
    """Resuelve consultas inequívocas antes de ejecutar el agente."""
    normalizada = normalizar_texto(pregunta)

    if requiere_antecedente(normalizada):
        if contexto_revision or hay_imagen:
            return None

        return _respuesta_previa(
            MENSAJE_ACLARACION_CONTEXTO,
            "ambiguedad",
            thread_id=thread_id,
            turnos_consumidos=turnos_consumidos,
        )

    if (
        es_consulta_reparacion_telefonos(normalizada)
        or es_consulta_programacion(normalizada)
        or evaluar_ambito(normalizada) == "fuera_de_dominio"
    ):
        return _respuesta_previa(
            MENSAJE_ABSTENCION,
            "fuera_de_dominio",
            thread_id=thread_id,
            turnos_consumidos=turnos_consumidos,
        )

    if hay_imagen:
        return None

    if (
        not contexto_revision
        and es_horario_movil_sin_ubicacion(normalizada)
    ):
        return _respuesta_previa(
            MENSAJE_ACLARACION_HORARIO_MOVIL,
            "ambiguedad",
            thread_id=thread_id,
            turnos_consumidos=turnos_consumidos,
        )

    if ubicacion is None and consulta_proximidad(normalizada, exclusiva=True):
        return _respuesta_previa(
            MENSAJE_ACLARACION_PROXIMIDAD,
            "ambiguedad",
            thread_id=thread_id,
            turnos_consumidos=turnos_consumidos,
        )

    return None


def identificar_entrada_visual(
    datos: bytes,
    formato: str,
    *,
    thread_id: str | None = None,
    turnos_consumidos: int = 0,
) -> IdentificacionImagen | AskOut:
    """Identifica una imagen y resuelve su admisibilidad."""
    with imagen_temporal(datos, formato) as ruta:
        identificacion = identificar_imagen(ruta)

    estado = identificacion["estado"]

    if estado in ESTADOS_IDENTIFICACION_IMAGEN:
        registrar_evento(
            "image_identification_completed",
            nivel=(
                logging.INFO
                if estado == "allowed"
                else logging.WARNING
            ),
            ambitos=(estado,),
        )

    if estado == "allowed":
        return identificacion

    if estado == "policy_violation":
        raise ApiError(ErrorCode.IMAGE_CONTENT_NOT_ALLOWED)

    if estado == "out_of_domain":
        return _respuesta_previa(
            MENSAJE_ABSTENCION,
            "fuera_de_dominio",
            thread_id=thread_id,
            turnos_consumidos=turnos_consumidos,
        )

    if estado == "uncertain":
        return _respuesta_previa(
            "No puedo identificar suficientemente el residuo. "
            "Proporciona otra imagen en la que se vea con claridad.",
            "ambiguedad",
            thread_id=thread_id,
            turnos_consumidos=turnos_consumidos,
        )

    raise RuntimeError("Estado de identificación visual inválido.")

def validar_resultado_agente(
    estado: EstadoProducto,
    *,
    thread_id: UUID,
    turnos_esperados: int,
    aprobado_esperado: bool | None,
) -> AskOut:
    """Valida el resultado del agente y su coherencia operativa."""
    try:
        resultado = to_ask_out(estado)

        if resultado.thread_id != str(thread_id):
            raise ValueError("Identificador de conversación inesperado.")

        if resultado.turnos_consumidos != turnos_esperados:
            raise ValueError("Contador de turnos inesperado.")

        if resultado.plan_aprobado is not aprobado_esperado:
            raise ValueError("Decisión HITL inesperada.")

    except (RuntimeError, ValueError, TypeError, KeyError):
        registrar_evento(
            "agent_result_invalid",
            nivel=logging.ERROR,
            thread_id=thread_id,
            error_code=ErrorCode.INTERNAL_SERVER_ERROR.value,
        )

        raise ApiError(
            ErrorCode.INTERNAL_SERVER_ERROR,
        ) from None

    return resultado


def extraer_turno_resuelto(
    resultado: AskOut,
    estado: EstadoProducto | None,
) -> tuple[int, str, str] | None:
    """Extrae los mensajes correspondientes a un turno resuelto."""
    try:
        if estado is None:
            if (
                resultado.pendiente_hitl
                or resultado.plan_aprobado is not None
            ):
                raise ValueError("Resultado sin estado operativo.")

            return None

        if to_ask_out(estado) != resultado:
            raise ValueError("Resultado y estado inconsistentes.")

        if resultado.pendiente_hitl:
            return None

        historial = estado["historial_turnos"]

        if not isinstance(historial, list) or not historial:
            raise ValueError("Historial de turnos inválido.")

        registro = historial[-1]

        if registro["aprobado"] is not resultado.plan_aprobado:
            raise ValueError("Decisión HITL inconsistente.")

        pregunta = validar_pregunta(registro["pedido"])

        if pregunta != estado["pedido_original"]:
            raise ValueError("Pregunta original inconsistente.")

        respuesta = estado["respuesta"]

        if resultado.plan_aprobado is True:
            if registro["respuesta"] != respuesta:
                raise ValueError("Respuesta aprobada inconsistente.")

        return (
            resultado.turnos_consumidos,
            pregunta,
            respuesta,
        )

    except (RuntimeError, ValueError, TypeError, KeyError):
        registrar_evento(
            "resolved_turn_invalid",
            nivel=logging.ERROR,
            thread_id=resultado.thread_id,
            error_code=ErrorCode.INTERNAL_SERVER_ERROR.value,
        )

        raise ApiError(
            ErrorCode.INTERNAL_SERVER_ERROR,
        ) from None


def recuperar_estado_operativo(
    thread_id: UUID,
    admision: ControlAdmision,
) -> EstadoProducto:
    """Recupera el checkpoint de una conversación autorizada."""
    try:
        estado = obtener_estado_hilo(str(thread_id))

        if estado is None:
            raise RuntimeError("Checkpoint inexistente.")

        resultado = to_ask_out(estado)

        if resultado.thread_id != str(thread_id):
            raise ValueError("Identificador de hilo inconsistente.")

        max_turns = estado["max_turns"]

        if (
            type(max_turns) is not int
            or not 1 <= max_turns <= MAX_TURNS_LIMIT
            or resultado.turnos_consumidos > max_turns
        ):
            raise ValueError("Límites de conversación inconsistentes.")

        if not isinstance(estado["contexto_revision"], str):
            raise ValueError("Contexto de revisión inválido.")

    except (RuntimeError, ValueError, TypeError, KeyError):
        admision.invalidar_hilo(thread_id)

        raise ApiError(
            ErrorCode.THREAD_STATE_LOST,
        ) from None

    return estado


def validar_nuevo_turno(estado: EstadoProducto) -> None:
    """Comprueba si la conversación admite una nueva consulta."""
    if estado["done"]:
        raise ApiError(ErrorCode.THREAD_CLOSED)

    if estado["pendiente_hitl"]:
        raise ApiError(ErrorCode.PENDING_APPROVAL)

    if estado["turnos_consumidos"] >= estado["max_turns"]:
        raise ApiError(ErrorCode.TURN_LIMIT_REACHED)
    

def validar_decision_hitl(
    estado: EstadoProducto,
    approval_id: str,
) -> None:
    """Comprueba que la decisión corresponde a la propuesta vigente."""
    if not estado["pendiente_hitl"]:
        raise ApiError(ErrorCode.NO_PENDING_APPROVAL)

    if estado["approval_id"] != approval_id:
        raise ApiError(ErrorCode.STALE_APPROVAL)
    

def ejecutar_consulta_admitida(
    tarea: Callable[[UUID, PresupuestoEjecucion], T],
    recursos: ExitStack,
    *,
    estado: EstadoProducto | None,
    contexto: AuthContext,
    admision: ControlAdmision,
    ejecutor: EjecutorAsistente,
    al_admitir: Callable[[], None] | None = None,
) -> tuple[UUID, T]:
    """Reserva la identidad operativa y admite una consulta costosa."""
    if estado is None:
        thread_id = UUID(nuevo_thread_id())

        recursos.enter_context(admision.reservar_hilo(thread_id))

    else:
        thread_id = UUID(estado["thread_id"])

    resultado = ejecutor.ejecutar(
        lambda presupuesto: tarea(thread_id, presupuesto),
        recursos,
        thread_id=thread_id,
        contexto_cuota=contexto,
        al_admitir=al_admitir,
    )

    return thread_id, resultado


def identificar_imagen_admitida(
    imagen_adaptada: tuple[bytes, str] | None,
    *,
    estado: EstadoProducto | None,
    presupuesto: PresupuestoEjecucion,
) -> IdentificacionImagen | AskOut | None:
    """Identifica una imagen dentro del presupuesto de ejecución."""
    if imagen_adaptada is None:
        return None

    presupuesto.comprobar_vigencia()

    datos, formato = imagen_adaptada

    identificacion = identificar_entrada_visual(
        datos,
        formato,
        thread_id=(estado["thread_id"] if estado is not None else None),
        turnos_consumidos=estado["turnos_consumidos"] if estado is not None else 0
    )

    presupuesto.comprobar_vigencia()

    return identificacion


def preparar_estado_ejecucion(
    engine: Engine,
    contexto: AuthContext,
    thread_id: UUID,
    *,
    estado: EstadoProducto | None,
    presupuesto: PresupuestoEjecucion,
) -> EstadoProducto:
    """Prepara el estado operativo y crea la conversación si procede."""
    presupuesto.comprobar_vigencia()

    if estado is not None:
        return estado

    api_key_id = contexto.api_key_id

    if api_key_id is None:
        raise ApiError(ErrorCode.API_KEY_REQUIRED)

    try:
        with Session(engine) as session:
            db.create_conversation(session, thread_id, api_key_id)

            session.commit()

    except SQLAlchemyError as exc:
        raise translate_db_error(exc) from None

    presupuesto.comprobar_vigencia()

    return crear_estado_producto(thread_id=str(thread_id))


def resolver_hitl_worker(
    estado: EstadoProducto,
    thread_id: UUID,
    *,
    aprobado: bool,
    approval_id: str,
    presupuesto: PresupuestoEjecucion,
    auto_aprobar: bool = False,
) -> tuple[AskOut, EstadoProducto]:
    """Resuelve una propuesta HITL dentro del presupuesto vigente."""
    validar_decision_hitl(estado, approval_id)

    turnos_esperados = estado["turnos_consumidos"]

    presupuesto.comprobar_vigencia(modifica_checkpoint=True)

    estado_resultante = aprobar_plan(
        str(thread_id),
        aprobado,
        approval_id=approval_id,
    )

    presupuesto.comprobar_vigencia()

    resultado = validar_resultado_agente(
        estado_resultante,
        thread_id=thread_id,
        turnos_esperados=turnos_esperados,
        aprobado_esperado=aprobado,
    )

    if auto_aprobar:
        approval_id = resultado.approval_id

        if approval_id is None:
            raise ApiError(ErrorCode.INTERNAL_SERVER_ERROR)

        return resolver_hitl_worker(
            estado_resultante,
            thread_id,
            aprobado=True,
            approval_id=approval_id,
            presupuesto=presupuesto,
        )

    return resultado, estado_resultante


def ejecutar_turno_worker(
    engine: Engine,
    contexto: AuthContext,
    thread_id: UUID,
    pregunta: str,
    *,
    estado: EstadoProducto | None,
    presupuesto: PresupuestoEjecucion,
    ubicacion: UbicacionIn | None = None,
    max_steps: int | None = None,
    imagen_adaptada: tuple[bytes, str] | None = None,
    auto_aprobar: bool = False,
) -> tuple[AskOut, EstadoProducto | None]:
    """Ejecuta un turno admitido y resuelve HITL cuando procede."""
    """Ejecuta un turno admitido hasta alcanzar una propuesta HITL."""
    identificacion = identificar_imagen_admitida(
        imagen_adaptada,
        estado=estado,
        presupuesto=presupuesto,
    )

    if isinstance(identificacion, AskOut):
        return identificacion, None

    estado_base = preparar_estado_ejecucion(
        engine,
        contexto,
        thread_id,
        estado=estado,
        presupuesto=presupuesto,
    )

    turnos_esperados = estado_base["turnos_consumidos"] + 1

    coordenadas = (
        {
            "latitud": ubicacion.latitud,
            "longitud": ubicacion.longitud,
        }
        if ubicacion is not None
        else None
    )

    presupuesto.comprobar_vigencia(modifica_checkpoint=True)

    estado_resultante = procesar_turno(
        estado_base,
        pregunta,
        str(thread_id),
        max_steps=max_steps,
        ubicacion=coordenadas,
        identificacion_imagen=identificacion,
    )

    presupuesto.comprobar_vigencia()

    resultado = validar_resultado_agente(
        estado_resultante,
        thread_id=thread_id,
        turnos_esperados=turnos_esperados,
        aprobado_esperado=None,
    )

    if auto_aprobar:
        approval_id = resultado.approval_id

        if approval_id is None:
            raise ApiError(ErrorCode.INTERNAL_SERVER_ERROR)

        return resolver_hitl_worker(
            estado_resultante,
            thread_id,
            aprobado=True,
            approval_id=approval_id,
            presupuesto=presupuesto,
        )

    return resultado, estado_resultante


def ejecutar_consulta_preparada(
    engine: Engine,
    contexto: AuthContext,
    solicitud: AskIn,
    pregunta: str,
    recursos: ExitStack,
    *,
    estado: EstadoProducto | None,
    respuesta: AskOut | None,
    admision: ControlAdmision,
    ejecutor: EjecutorAsistente,
    imagen_adaptada: tuple[bytes, str] | None = None,
    al_admitir: Callable[[], None] | None = None,
) -> tuple[AskOut, EstadoProducto | None]:
    """Resuelve una consulta preparada o admite su ejecución."""
    if respuesta is not None:
        if al_admitir is not None:
            al_admitir()

        return respuesta, None

    _, resultado = ejecutar_consulta_admitida(
        lambda hilo, presupuesto: ejecutar_turno_worker(
            engine,
            contexto,
            hilo,
            pregunta,
            estado=estado,
            auto_aprobar=solicitud.auto_aprobar,
            presupuesto=presupuesto,
            ubicacion=solicitud.ubicacion,
            max_steps=solicitud.max_steps,
            imagen_adaptada=imagen_adaptada,
        ),
        recursos,
        estado=estado,
        contexto=contexto,
        admision=admision,
        ejecutor=ejecutor,
        al_admitir=al_admitir,
    )

    return resultado