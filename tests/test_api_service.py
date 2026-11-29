"""Pruebas del filtrado previo a la ejecución del agente."""

import json
import logging
from uuid import UUID, uuid4
import pytest
from pathlib import Path
from unittest.mock import Mock, MagicMock
from contextlib import ExitStack
from copy import deepcopy

from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from api.security import generate_secret, hash_secret
from src import db
from src.models import ApiKey

from config import MAX_TURNS_LIMIT
from api.config import ApiSettings
from api.schemas import AskOut, UbicacionIn
from api.service import filtrar_entrada, identificar_entrada_visual
from src.generation_validation import MENSAJE_ABSTENCION
from api.error_catalog import ErrorCode
from api.errors import ApiError
from api.rate_limit import (
    SlidingWindowLog,
    crear_limitador,
    reservar_cuota_comercial,
)
from api.request_context import AuthContext
import api.service as servicio
from api.service import (
    ControlAdmision,
    EjecutorAsistente,
    PresupuestoEjecucion,
    ejecutar_consulta_admitida,
    ejecutar_turno_worker,
    extraer_turno_resuelto,
    filtrar_entrada,
    identificar_entrada_visual,
    identificar_imagen_admitida,
    preparar_estado_ejecucion,
    recuperar_estado_operativo,
    resolver_hitl_worker,
    validar_decision_hitl,
    validar_nuevo_turno,
    validar_resultado_agente,
)
from src.enums import ApiKeyRole
from src.observability import (
    EVENT_LOGGER,
    registrar_evento,
    request_id_context,
)
from src.rag_intents import (
    MENSAJE_ACLARACION_CONTEXTO,
    MENSAJE_ACLARACION_HORARIO_MOVIL,
    MENSAJE_ACLARACION_PROXIMIDAD,
)
from src.state import EstadoProducto, crear_estado_producto, registrar_turno

from concurrent.futures import ThreadPoolExecutor
from threading import Event


def test_filtrado_resuelve_reparacion_fuera_de_dominio():
    """Una reparación obtiene una respuesta anterior al agente."""
    resultado = filtrar_entrada("¿Dónde reparan teléfonos móviles?")

    assert isinstance(resultado, AskOut)
    assert resultado.respuesta == MENSAJE_ABSTENCION
    assert resultado.motivo == "fuera_de_dominio"
    assert resultado.abstencion is True
    assert resultado.estado_evidencia == "insuficiente"
    assert resultado.thread_id is None
    assert resultado.turnos_consumidos == 0
    assert resultado.pendiente_hitl is False
    assert resultado.plan_aprobado is None
    assert resultado.approval_id is None
    assert resultado.done is False
    assert resultado.error is None
    assert resultado.plan == []
    assert resultado.fuentes == []
    assert resultado.geografia == []


def test_filtrado_conserva_identificador_y_turnos():
    """Una respuesta previa conserva los datos autorizados del hilo."""
    thread_id = str(uuid4())

    resultado = filtrar_entrada(
        "¿Dónde reparan teléfonos móviles?",
        thread_id=thread_id,
        turnos_consumidos=2,
    )

    assert isinstance(resultado, AskOut)
    assert resultado.thread_id == thread_id
    assert resultado.turnos_consumidos == 2


def test_filtrado_permite_reciclaje_de_telefonos():
    """Una consulta admisible continúa por el flujo de ejecución."""
    resultado = filtrar_entrada("¿Dónde reciclo un teléfono móvil roto?")

    assert resultado is None


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Qué horario tiene el punto limpio móvil?",
        "¿Qué horario tiene el punto limpio móvil de Madrid?",
        "¿A qué hora pasa el punto limpio móvil en Madrid?",
    ],
)
def test_filtrado_aclara_horario_sin_ubicacion(pregunta):
    """Solicita una parada concreta antes de ejecutar el agente."""
    resultado = filtrar_entrada(pregunta)

    assert isinstance(resultado, AskOut)
    assert resultado.respuesta == MENSAJE_ACLARACION_HORARIO_MOVIL
    assert resultado.motivo == "ambiguedad"
    assert resultado.turnos_consumidos == 0
    assert resultado.pendiente_hitl is False


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Qué horario tiene el punto limpio móvil de Centro?",
        "¿Qué horario tiene el punto limpio móvil 24h?",
        "¿Qué horario tiene el punto limpio móvil de la calle Barcelona?",
        "¿Qué es un punto limpio móvil?",
        "¿Qué horario tiene el punto limpio móvil y qué residuos admite?",
    ],
)
def test_filtrado_no_intercepta_otras_consultas(pregunta):
    """Conserva las consultas documentales y compuestas."""
    assert filtrar_entrada(pregunta) is None


def test_filtrado_considera_contexto_anterior():
    """No pide datos que puedan existir en el contexto autorizado."""
    resultado = filtrar_entrada(
        "¿Qué horario tiene el punto limpio móvil?",
        contexto_revision="Consulta anterior sobre Centro.",
    )

    assert resultado is None


def test_filtrado_considera_entrada_visual():
    """No descarta información que pueda aportar una imagen."""
    resultado = filtrar_entrada(
        "¿Qué horario tiene el punto limpio móvil?",
        hay_imagen=True,
    )

    assert resultado is None


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Qué punto limpio tengo más cerca?",
        "¿Qué puntos limpios hay cerca de mí?",
        "Busca un punto limpio de proximidad cerca de mí",
        "¿Cuál es el punto limpio más próximo?",
    ],
)
def test_filtrado_aclara_proximidad_sin_coordenadas(pregunta):
    """Solicita coordenadas antes de iniciar una búsqueda espacial."""
    resultado = filtrar_entrada(pregunta)

    assert isinstance(resultado, AskOut)
    assert resultado.respuesta == MENSAJE_ACLARACION_PROXIMIDAD
    assert resultado.motivo == "ambiguedad"
    assert resultado.turnos_consumidos == 0
    assert resultado.pendiente_hitl is False


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Qué es un punto limpio de proximidad?",
        "¿Dónde tiro unas pilas y qué punto limpio tengo cerca?",
        "¿Qué punto limpio tengo más cerca para reciclar pilas?",
    ],
)
def test_filtrado_conserva_consultas_documentales_y_compuestas(pregunta):
    """No impide resolver consultas con contenido documental."""
    assert filtrar_entrada(pregunta) is None


def test_filtrado_permite_proximidad_con_coordenadas():
    """Una búsqueda con ubicación válida puede continuar."""
    ubicacion = UbicacionIn(latitud=40.4168, longitud=-3.7038)

    resultado = filtrar_entrada(
        "¿Qué punto limpio tengo más cerca?",
        ubicacion=ubicacion,
    )

    assert resultado is None


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Dónde reciclo vidrio en Barcelona?",
        "¿Dónde deposito residuos en Málaga?",
        "¿Qué horario tiene el punto limpio móvil de Bilbao?",
        "¿Dónde reciclo vidrio en la ciudad de Salamanca?",
    ],
)
def test_filtrado_resuelve_consultas_geograficas_externas(pregunta):
    """Reutiliza la restricción geográfica existente."""
    resultado = filtrar_entrada(pregunta)

    assert isinstance(resultado, AskOut)
    assert resultado.motivo == "fuera_de_dominio"
    assert resultado.turnos_consumidos == 0
    assert resultado.pendiente_hitl is False


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Dónde reciclo vidrio en Madrid?",
        "¿Dónde reciclo vidrio en Salamanca?",
        "¿Dónde deposito residuos en Carabanchel?",
        "¿Qué horario tiene el punto limpio móvil de la calle Barcelona?",
    ],
)
def test_filtrado_conserva_consultas_geograficas_admitidas(pregunta):
    """Respeta distritos, direcciones y el ámbito municipal."""
    assert filtrar_entrada(pregunta) is None


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Cómo programo una API?",
        "¿Cómo desarrollo una API REST?",
        "¿Cómo crear un programa informático?",
    ],
)
def test_filtrado_rechaza_consultas_de_programacion(pregunta):
    """Resuelve solicitudes ajenas al dominio sin ejecutar el agente."""
    resultado = filtrar_entrada(pregunta)

    assert isinstance(resultado, AskOut)
    assert resultado.motivo == "fuera_de_dominio"
    assert resultado.abstencion is True
    assert resultado.turnos_consumidos == 0
    assert resultado.pendiente_hitl is False


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Cómo reciclo un ordenador?",
        "¿Dónde tiro un ordenador que utilizaba para trabajar?",
        "¿Dónde tiro un ordenador que utilizaba para estudiar?",
        "¿Qué hago con una placa electrónica?",
    ],
)
def test_filtrado_conserva_consultas_de_residuos_electronicos(pregunta):
    """No confunde residuos electrónicos con desarrollo de software."""
    assert filtrar_entrada(pregunta) is None


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Y si es de plástico?",
        "¿Y mañana?",
        "¿Hay uno más cerca?",
        "¿Qué hago con esto?",
    ],
)
def test_filtrado_aclara_reformulacion_sin_contexto(pregunta):
    """Una referencia sin antecedente requiere aclaración."""
    resultado = filtrar_entrada(pregunta)

    assert isinstance(resultado, AskOut)
    assert resultado.respuesta == MENSAJE_ACLARACION_CONTEXTO
    assert resultado.motivo == "ambiguedad"
    assert resultado.turnos_consumidos == 0
    assert resultado.pendiente_hitl is False


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Y si es de plástico?",
        "¿Y mañana?",
        "¿Hay uno más cerca?",
        "¿Qué hago con esto?",
    ],
)
def test_filtrado_admite_reformulacion_con_contexto(pregunta):
    """Las referencias pueden interpretarse con contexto autorizado."""
    resultado = filtrar_entrada(
        pregunta,
        contexto_revision=(
            "Plan rechazado. Consulta original: "
            "¿Dónde reciclo una botella de vidrio?"
        ),
    )

    assert resultado is None


@pytest.mark.parametrize(
    "pregunta",
    [
        "¿Cómo programo una API?",
        "¿Dónde reparan teléfonos móviles?",
        "¿Dónde reciclo vidrio en Barcelona?",
    ],
)
def test_contexto_no_elude_restricciones_de_dominio(pregunta):
    """El contexto anterior no amplía el dominio autorizado."""
    thread_id = str(uuid4())

    resultado = filtrar_entrada(
        pregunta,
        contexto_revision="¿Dónde reciclo unas pilas?",
        thread_id=thread_id,
        turnos_consumidos=1,
    )

    assert isinstance(resultado, AskOut)
    assert resultado.motivo == "fuera_de_dominio"
    assert resultado.thread_id == thread_id
    assert resultado.turnos_consumidos == 1


def test_referencia_con_imagen_no_requiere_contexto():
    """Una imagen puede aportar el referente que falta."""
    assert filtrar_entrada("¿Qué hago con esto?", hay_imagen=True) is None


def test_contexto_no_sustituye_coordenadas():
    """Las coordenadas anteriores no se reutilizan automáticamente."""
    resultado = filtrar_entrada(
        "¿Qué punto limpio tengo más cerca?",
        contexto_revision="Consulta anterior sobre puntos limpios.",
    )

    assert isinstance(resultado, AskOut)
    assert resultado.respuesta == MENSAJE_ACLARACION_PROXIMIDAD


def test_identificacion_visual_admitida(tmp_path, monkeypatch):
    """Devuelve la identificación y elimina el archivo temporal."""
    assets = tmp_path / "assets"
    assets.mkdir()

    monkeypatch.setattr("api.images.ASSETS_DIR", assets)

    identificacion = {
        "estado": "allowed",
        "descripcion": "Una botella de plástico.",
    }

    def identificar(ruta):
        archivo = Path(ruta)

        assert archivo.exists()
        assert archivo.read_bytes() == b"imagen adaptada"

        return identificacion

    modelo = Mock(side_effect=identificar)

    monkeypatch.setattr("api.service.identificar_imagen", modelo)

    resultado = identificar_entrada_visual(b"imagen adaptada", "PNG")

    assert resultado == identificacion
    modelo.assert_called_once()

    ruta = Path(modelo.call_args.args[0])

    assert not ruta.exists()


@pytest.mark.parametrize(
    "estado, motivo",
    [("out_of_domain", "fuera_de_dominio"), ("uncertain", "ambiguedad")],
)
@pytest.mark.parametrize("con_hilo", [True, False])
def test_identificacion_visual_no_admitida(
    tmp_path,
    monkeypatch,
    estado,
    motivo,
    con_hilo,
):
    """Resuelve rechazos semánticos sin iniciar otro turno."""
    assets = tmp_path / "assets"
    assets.mkdir()

    monkeypatch.setattr("api.images.ASSETS_DIR", assets)

    modelo = Mock(return_value={
        "estado": estado,
        "descripcion": "Descripción interna no publicable.",
    })

    monkeypatch.setattr("api.service.identificar_imagen", modelo)

    hilo = str(uuid4()) if con_hilo else None
    turnos = 1 if con_hilo else 0

    resultado = identificar_entrada_visual(
        b"imagen adaptada",
        "PNG",
        thread_id=hilo,
        turnos_consumidos=turnos,
    )

    assert isinstance(resultado, AskOut)
    assert resultado.thread_id == hilo
    assert resultado.turnos_consumidos == turnos
    assert resultado.motivo == motivo
    assert resultado.abstencion is True
    assert resultado.estado_evidencia == "insuficiente"
    assert resultado.pendiente_hitl is False
    assert resultado.plan_aprobado is None
    assert resultado.approval_id is None
    assert resultado.done is False
    assert resultado.error is None
    assert resultado.plan == []
    assert resultado.fuentes == []
    assert resultado.geografia == []

    assert "Descripción interna" not in resultado.respuesta

    modelo.assert_called_once()

    assert not Path(modelo.call_args.args[0]).exists()


def test_identificacion_visual_contenido_no_permitido(
    tmp_path,
    monkeypatch,
):
    """Transforma una infracción semántica en el error previsto."""
    assets = tmp_path / "assets"
    assets.mkdir()

    monkeypatch.setattr("api.images.ASSETS_DIR", assets)

    modelo = Mock(return_value={
        "estado": "policy_violation",
        "descripcion": "Contenido no permitido.",
    })

    monkeypatch.setattr("api.service.identificar_imagen", modelo)

    with pytest.raises(ApiError) as error:
        identificar_entrada_visual(b"imagen adaptada", "JPEG")

    assert error.value.code == ErrorCode.IMAGE_CONTENT_NOT_ALLOWED

    modelo.assert_called_once()

    assert not Path(modelo.call_args.args[0]).exists()


def test_identificacion_visual_fallo_tecnico(
    tmp_path,
    monkeypatch,
):
    """Propaga el fallo técnico y libera el archivo temporal."""
    assets = tmp_path / "assets"
    assets.mkdir()

    monkeypatch.setattr("api.images.ASSETS_DIR", assets)

    modelo = Mock(side_effect=RuntimeError("Fallo simulado de Gemini"))

    monkeypatch.setattr("api.service.identificar_imagen", modelo)

    with pytest.raises(RuntimeError, match="Fallo simulado"):
        identificar_entrada_visual(b"imagen adaptada", "PNG")

    modelo.assert_called_once()

    assert not Path(modelo.call_args.args[0]).exists()


def test_archivo_visual_permanece_hasta_finalizacion_real(
    tmp_path,
    monkeypatch,
):
    """Conserva el archivo mientras el worker sigue utilizándolo."""
    assets = tmp_path / "assets"
    assets.mkdir()

    monkeypatch.setattr("api.images.ASSETS_DIR", assets)

    iniciado = Event()
    finalizar = Event()
    rutas = []

    def identificar(ruta):
        archivo = Path(ruta)
        rutas.append(archivo)

        iniciado.set()

        if not finalizar.wait(timeout=5):
            raise RuntimeError("No se ha liberado el worker.")

        assert archivo.exists()
        assert archivo.read_bytes() == b"imagen adaptada"

        return {
            "estado": "allowed",
            "descripcion": "Una botella de plástico.",
        }

    modelo = Mock(side_effect=identificar)

    monkeypatch.setattr("api.service.identificar_imagen", modelo)

    with ThreadPoolExecutor(max_workers=1) as executor:
        futuro = executor.submit(
            identificar_entrada_visual,
            b"imagen adaptada",
            "PNG",
        )

        try:
            assert iniciado.wait(timeout=5)

            with pytest.raises(TimeoutError):
                futuro.result(timeout=0)

            assert not futuro.done()
            assert rutas[0].exists()

        finally:
            finalizar.set()

        resultado = futuro.result(timeout=5)

    assert resultado["estado"] == "allowed"
    assert not rutas[0].exists()

    modelo.assert_called_once()


# =========================================================
# CONTROL DE ADMISIÓN Y CONCURRENCIA
# =========================================================


def test_exclusion_concurrente_por_hilo():
    """Rechaza operaciones simultáneas sobre una conversación."""
    admision = ControlAdmision(max_workers=1)
    thread_id = uuid4()

    def reservar():
        with admision.reservar_hilo(thread_id):
            pytest.fail("No debe adquirirse un hilo ocupado.")

    with ThreadPoolExecutor(max_workers=1) as executor:
        with admision.reservar_hilo(thread_id):
            futuro = executor.submit(reservar)

            with pytest.raises(ApiError) as error:
                futuro.result(timeout=5)

            assert error.value.code == ErrorCode.THREAD_BUSY

    with admision.reservar_hilo(thread_id):
        pass


def test_reservas_de_hilos_independientes():
    """Permite reservar conversaciones diferentes."""
    admision = ControlAdmision(max_workers=1)

    primero = uuid4()
    segundo = uuid4()

    with admision.reservar_hilo(primero):
        with admision.reservar_hilo(segundo):
            pass


def test_capacidad_global_no_bloqueante():
    """Rechaza nuevas ejecuciones cuando no existe capacidad."""
    admision = ControlAdmision(max_workers=1)

    def reservar():
        with admision.reservar_capacidad():
            pytest.fail("No debe adquirirse capacidad ocupada.")

    with ThreadPoolExecutor(max_workers=1) as executor:
        with admision.reservar_capacidad():
            futuro = executor.submit(reservar)

            with pytest.raises(ApiError) as error:
                futuro.result(timeout=5)

            assert error.value.code == ErrorCode.SERVER_BUSY

    with admision.reservar_capacidad():
        pass


def test_liberacion_de_recursos_tras_excepcion():
    """Recupera hilo y capacidad aunque falle la operación."""
    admision = ControlAdmision(max_workers=1)
    thread_id = uuid4()

    with pytest.raises(RuntimeError, match="Fallo simulado"):
        with admision.reservar_hilo(thread_id):
            with admision.reservar_capacidad():
                raise RuntimeError("Fallo simulado")

    with admision.reservar_hilo(thread_id):
        with admision.reservar_capacidad():
            pass


def test_capacidad_agotada_no_retiene_otro_hilo():
    """Libera el hilo cuando no puede admitirse su ejecución."""
    admision = ControlAdmision(max_workers=1)
    thread_id = uuid4()

    with admision.reservar_capacidad():
        with pytest.raises(ApiError) as error:
            with admision.reservar_hilo(thread_id):
                with admision.reservar_capacidad():
                    pytest.fail("No existe capacidad disponible.")

        assert error.value.code == ErrorCode.SERVER_BUSY

        with admision.reservar_hilo(thread_id):
            pass


def test_transferencia_de_recursos_entre_hilos():
    """Permite conservar recursos hasta la finalización real."""
    admision = ControlAdmision(max_workers=1)
    thread_id = uuid4()

    with ExitStack() as recursos:
        recursos.enter_context(admision.reservar_hilo(thread_id))
        recursos.enter_context(admision.reservar_capacidad())

        retenidos = recursos.pop_all()

    try:
        with pytest.raises(ApiError) as error:
            with admision.reservar_hilo(thread_id):
                pytest.fail("El hilo debe permanecer reservado.")

        assert error.value.code == ErrorCode.THREAD_BUSY

        with pytest.raises(ApiError) as error:
            with admision.reservar_capacidad():
                pytest.fail("La capacidad debe seguir reservada.")

        assert error.value.code == ErrorCode.SERVER_BUSY

        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(retenidos.close).result(timeout=5)

    finally:
        retenidos.close()

    with admision.reservar_hilo(thread_id):
        with admision.reservar_capacidad():
            pass


# =========================================================
# EXECUTOR Y PRESUPUESTO TEMPORAL
# =========================================================


@pytest.fixture
def recursos_ejecucion():
    """Proporciona un executor y sus controles independientes."""
    settings = ApiSettings(ASK_TIMEOUT_SECONDS=5.0)

    admision = ControlAdmision(settings.AGENT_MAX_WORKERS)
    limitador = crear_limitador(settings)

    ejecutor = EjecutorAsistente(settings, admision, limitador)

    try:
        yield ejecutor, admision, limitador

    finally:
        ejecutor.cerrar()


@pytest.fixture
def contexto_free():
    """Proporciona una identidad Free ficticia."""
    return AuthContext(user_id=None, api_key_id=uuid4(), role=ApiKeyRole.FREE)


def test_presupuesto_temporal():
    """Calcula el tiempo restante desde un plazo absoluto."""
    instantes = iter([100.0, 115.0, 160.0, 161.0])

    presupuesto = PresupuestoEjecucion(
        60.0,
        reloj=lambda: next(instantes),
    )

    assert presupuesto.deadline == 160.0
    assert presupuesto.restante() == 45.0
    assert presupuesto.restante() == 0.0

    presupuesto.finalizar()

    assert presupuesto.finalizo_a_tiempo() is False


def test_executor_resultado_valido(
    recursos_ejecucion,
    contexto_free,
):
    """Devuelve el resultado y conserva la reserva del hilo."""
    ejecutor, admision, _ = recursos_ejecucion
    thread_id = uuid4()

    with ExitStack() as recursos:
        recursos.enter_context(admision.reservar_hilo(thread_id))

        resultado = ejecutor.ejecutar(
            lambda presupuesto: "resultado válido",
            recursos,
            thread_id=thread_id,
            contexto_cuota=contexto_free,
        )

        assert resultado == "resultado válido"

        with pytest.raises(ApiError) as error:
            with admision.reservar_hilo(thread_id):
                pytest.fail("El hilo debe seguir reservado.")

        assert error.value.code == ErrorCode.THREAD_BUSY

    with admision.reservar_hilo(thread_id):
        with admision.reservar_capacidad():
            pass


def test_executor_sin_capacidad_no_consume_cuota(
    recursos_ejecucion,
    contexto_free,
):
    """Rechaza la ejecución antes de contabilizar la cuota."""
    ejecutor, admision, limitador = recursos_ejecucion
    thread_id = uuid4()
    tarea = Mock()
    registro = Mock()

    with admision.reservar_capacidad():
        with pytest.raises(ApiError) as error:
            with ExitStack() as recursos:
                recursos.enter_context(
                    admision.reservar_hilo(thread_id)
                )

                ejecutor.ejecutar(
                    tarea,
                    recursos,
                    thread_id=thread_id,
                    contexto_cuota=contexto_free,
                    al_admitir=registro,
                )

        assert error.value.code == ErrorCode.SERVER_BUSY

    tarea.assert_not_called()
    registro.assert_not_called()

    reservar_cuota_comercial(limitador, contexto_free)
    reservar_cuota_comercial(limitador, contexto_free)

    with pytest.raises(ApiError):
        reservar_cuota_comercial(limitador, contexto_free)


def test_executor_fallo_submit_revierte_cuota(
    recursos_ejecucion,
    contexto_free,
    monkeypatch,
):
    """Revierte únicamente la cuota de una tarea no admitida."""
    ejecutor, admision, limitador = recursos_ejecucion
    thread_id = uuid4()
    registro = Mock()

    reservar_cuota_comercial(limitador, contexto_free)

    monkeypatch.setattr(
        ejecutor._executor,
        "submit",
        Mock(side_effect=RuntimeError("Fallo de admisión")),
    )

    with pytest.raises(RuntimeError, match="Fallo de admisión"):
        with ExitStack() as recursos:
            recursos.enter_context(
                admision.reservar_hilo(thread_id)
            )

            ejecutor.ejecutar(
                lambda presupuesto: None,
                recursos,
                thread_id=thread_id,
                contexto_cuota=contexto_free,
                al_admitir=registro,
            )

    registro.assert_not_called()

    reservar_cuota_comercial(limitador, contexto_free)

    with pytest.raises(ApiError):
        reservar_cuota_comercial(limitador, contexto_free)

    with admision.reservar_hilo(thread_id):
        with admision.reservar_capacidad():
            pass


def test_executor_error_interno_no_revierte_cuota(
    recursos_ejecucion,
    contexto_free,
):
    """Conserva el consumo de una tarea admitida que falla."""
    ejecutor, admision, limitador = recursos_ejecucion
    thread_id = uuid4()

    def tarea(presupuesto):
        raise RuntimeError("Fallo de ejecución")

    with pytest.raises(RuntimeError, match="Fallo de ejecución"):
        with ExitStack() as recursos:
            recursos.enter_context(
                admision.reservar_hilo(thread_id)
            )

            ejecutor.ejecutar(
                tarea,
                recursos,
                thread_id=thread_id,
                contexto_cuota=contexto_free,
            )

    reservar_cuota_comercial(limitador, contexto_free)

    with pytest.raises(ApiError):
        reservar_cuota_comercial(limitador, contexto_free)

    with admision.reservar_capacidad():
        pass


def test_executor_timeout_interno_de_tarea(
    recursos_ejecucion,
):
    """No confunde una excepción interna con el plazo agotado."""
    ejecutor, admision, _ = recursos_ejecucion
    thread_id = uuid4()

    def tarea(presupuesto):
        raise TimeoutError("Timeout de dependencia externa")

    with pytest.raises(
        TimeoutError,
        match="Timeout de dependencia externa",
    ):
        with ExitStack() as recursos:
            recursos.enter_context(
                admision.reservar_hilo(thread_id)
            )

            ejecutor.ejecutar(
                tarea,
                recursos,
                thread_id=thread_id,
                contexto_cuota=None,
            )


def test_executor_aprobacion_sin_cuota(
    recursos_ejecucion,
    contexto_free,
):
    """Permite resolver HITL sin registrar otra cuota."""
    ejecutor, admision, limitador = recursos_ejecucion
    thread_id = uuid4()

    reservar_cuota_comercial(limitador, contexto_free)
    reservar_cuota_comercial(limitador, contexto_free)

    with ExitStack() as recursos:
        recursos.enter_context(
            admision.reservar_hilo(thread_id)
        )

        resultado = ejecutor.ejecutar(
            lambda presupuesto: "aprobado",
            recursos,
            thread_id=thread_id,
            contexto_cuota=None,
        )

    assert resultado == "aprobado"


def test_executor_timeout_retiene_recursos(contexto_free):
    """Mantiene las reservas mientras siga activo el worker."""
    settings = ApiSettings(ASK_TIMEOUT_SECONDS=1.0)

    admision = ControlAdmision(settings.AGENT_MAX_WORKERS)
    limitador = crear_limitador(settings)

    ejecutor = EjecutorAsistente(
        settings,
        admision,
        limitador,
    )

    thread_id = uuid4()
    iniciado = Event()
    liberar = Event()
    registro = Mock()

    def tarea(presupuesto):
        iniciado.set()

        if not liberar.wait(timeout=10):
            raise RuntimeError("Espera de prueba agotada")

        return "resultado tardío"

    try:
        with pytest.raises(ApiError) as error:
            with ExitStack() as recursos:
                recursos.enter_context(
                    admision.reservar_hilo(thread_id)
                )

                ejecutor.ejecutar(
                    tarea,
                    recursos,
                    thread_id=thread_id,
                    contexto_cuota=contexto_free,
                    al_admitir=registro,
                )

        assert error.value.code == ErrorCode.AGENT_TIMEOUT
        assert iniciado.is_set()

        registro.assert_called_once_with()

        with pytest.raises(ApiError) as error:
            with admision.reservar_hilo(thread_id):
                pytest.fail("El hilo debe seguir ocupado.")

        assert error.value.code == ErrorCode.THREAD_BUSY

        with pytest.raises(ApiError) as error:
            with admision.reservar_capacidad():
                pytest.fail("El worker debe seguir reservado.")

        assert error.value.code == ErrorCode.SERVER_BUSY

        reservar_cuota_comercial(limitador, contexto_free)

        with pytest.raises(ApiError):
            reservar_cuota_comercial(limitador, contexto_free)

    finally:
        liberar.set()
        ejecutor.cerrar()

    with admision.reservar_hilo(thread_id):
        with admision.reservar_capacidad():
            pass


@pytest.mark.parametrize("invalidacion_explicita", [False, True])
def test_presupuesto_impide_nuevas_fases(invalidacion_explicita):
    """Impide iniciar fases cuando la ejecución pierde vigencia."""
    ahora = 0.0

    presupuesto = PresupuestoEjecucion(60.0, reloj=lambda: ahora)

    presupuesto.comprobar_vigencia()

    if invalidacion_explicita:
        presupuesto.invalidar()
    else:
        ahora = 60.0

    with pytest.raises(ApiError) as error:
        presupuesto.comprobar_vigencia(modifica_checkpoint=True)

    assert error.value.code == ErrorCode.AGENT_TIMEOUT
    assert presupuesto.invalidar() is False


def test_presupuesto_registra_exposicion_checkpoint():
    """Conserva la exposición del checkpoint tras invalidarse."""
    presupuesto = PresupuestoEjecucion(60.0, reloj=lambda: 0.0)

    presupuesto.comprobar_vigencia(modifica_checkpoint=True)

    assert presupuesto.invalidar() is True
    assert presupuesto.invalidar() is True


def test_hilo_invalidado_permanece_ocupado():
    """Prioriza la ocupación hasta finalizar la ejecución."""
    admision = ControlAdmision(max_workers=1)
    thread_id = uuid4()

    with admision.reservar_hilo(thread_id):
        admision.invalidar_hilo(thread_id)

        with pytest.raises(ApiError) as error:
            with admision.reservar_hilo(thread_id):
                pytest.fail("No debe reservarse el hilo.")

        assert error.value.code == ErrorCode.THREAD_BUSY

    with pytest.raises(ApiError) as error:
        with admision.reservar_hilo(thread_id):
            pytest.fail("No debe reutilizarse el hilo.")

    assert error.value.code == ErrorCode.THREAD_STATE_LOST

    with admision.reservar_hilo(uuid4()):
        pass

@pytest.mark.parametrize("checkpoint_expuesto", [False, True])
def test_timeout_impide_iniciar_siguiente_fase(
    monkeypatch,
    checkpoint_expuesto,
    eventos_tecnicos,
):
    """Impide nuevas fases tras un timeout declarado."""
    ahora = 0.0

    settings = ApiSettings(ASK_TIMEOUT_SECONDS=60.0)
    admision = ControlAdmision(settings.AGENT_MAX_WORKERS)
    limitador = crear_limitador(settings)

    ejecutor = EjecutorAsistente(
        settings,
        admision,
        limitador,
        reloj=lambda: ahora,
    )

    thread_id = uuid4()
    iniciado = Event()
    liberar = Event()
    siguiente_fase = Mock()
    errores_worker = []

    def tarea(presupuesto):
        presupuesto.comprobar_vigencia(
            modifica_checkpoint=checkpoint_expuesto,
        )

        iniciado.set()

        if not liberar.wait(timeout=10):
            raise RuntimeError("Espera de prueba agotada")

        try:
            presupuesto.comprobar_vigencia(
                modifica_checkpoint=True,
            )

        except ApiError as exc:
            errores_worker.append(exc.code)
            raise

        siguiente_fase()

    def simular_timeout(futuros, *, timeout):
        nonlocal ahora

        assert iniciado.wait(timeout=5)

        ahora = 60.0

        return set(), set(futuros)

    monkeypatch.setattr(servicio, "wait", simular_timeout)

    try:
        with pytest.raises(ApiError) as error:
            with ExitStack() as recursos:
                recursos.enter_context(
                    admision.reservar_hilo(thread_id)
                )

                ejecutor.ejecutar(
                    tarea,
                    recursos,
                    thread_id=thread_id,
                    contexto_cuota=None,
                )

        assert error.value.code == ErrorCode.AGENT_TIMEOUT

        with pytest.raises(ApiError) as error:
            with admision.reservar_hilo(thread_id):
                pytest.fail("El worker continúa activo.")

        assert error.value.code == ErrorCode.THREAD_BUSY

        siguiente_fase.assert_not_called()

    finally:
        liberar.set()
        ejecutor.cerrar()

    siguiente_fase.assert_not_called()

    assert errores_worker == [ErrorCode.AGENT_TIMEOUT]

    if checkpoint_expuesto:
        with pytest.raises(ApiError) as error:
            with admision.reservar_hilo(thread_id):
                pytest.fail("El checkpoint está comprometido.")

        assert error.value.code == ErrorCode.THREAD_STATE_LOST

    else:
        with admision.reservar_hilo(thread_id):
            pass

    with admision.reservar_capacidad():
        pass

        request_id, caplog = eventos_tecnicos

    eventos = obtener_eventos(caplog)
    nombres = [evento["event"] for evento in eventos]

    assert nombres.count("execution_timeout") == 1
    assert nombres.count("execution_discarded") == 1

    assert nombres.count("checkpoint_invalidated") == int(checkpoint_expuesto)

    assert all(
        evento["request_id"] == request_id
        for evento in eventos
    )

    descartado = next(
        evento for evento in eventos
        if evento["event"] == "execution_discarded"
    )

    assert descartado["thread_id"] == str(thread_id)
    assert descartado["duration_ms"] == 60000.0


@pytest.mark.parametrize("instante_final", [60.0, 61.0])
def test_executor_descarta_future_finalizado_tarde(
    monkeypatch,
    instante_final,
):
    """Rechaza resultados finalizados fuera del presupuesto."""
    ahora = 0.0

    settings = ApiSettings(ASK_TIMEOUT_SECONDS=60.0)
    admision = ControlAdmision(settings.AGENT_MAX_WORKERS)
    limitador = crear_limitador(settings)

    ejecutor = EjecutorAsistente(
        settings,
        admision,
        limitador,
        reloj=lambda: ahora,
    )

    thread_id = uuid4()

    def tarea(presupuesto):
        nonlocal ahora

        presupuesto.comprobar_vigencia(
            modifica_checkpoint=True,
        )

        ahora = instante_final

        return "resultado tardío"

    def esperar_finalizacion(futuros, *, timeout):
        futuro = next(iter(futuros))

        assert futuro.result(timeout=5) == "resultado tardío"

        return {futuro}, set()

    monkeypatch.setattr(servicio, "wait", esperar_finalizacion)

    try:
        with pytest.raises(ApiError) as error:
            with ExitStack() as recursos:
                recursos.enter_context(
                    admision.reservar_hilo(thread_id)
                )

                ejecutor.ejecutar(
                    tarea,
                    recursos,
                    thread_id=thread_id,
                    contexto_cuota=None,
                )

        assert error.value.code == ErrorCode.AGENT_TIMEOUT

    finally:
        ejecutor.cerrar()

    with pytest.raises(ApiError) as error:
        with admision.reservar_hilo(thread_id):
            pytest.fail("El hilo debe estar invalidado.")

    assert error.value.code == ErrorCode.THREAD_STATE_LOST

    with admision.reservar_capacidad():
        pass


def test_executor_error_invalida_checkpoint_expuesto(
    recursos_ejecucion,
):
    """Invalida el hilo si una operación sobre el grafo falla."""
    ejecutor, admision, _ = recursos_ejecucion
    thread_id = uuid4()

    def tarea(presupuesto):
        presupuesto.comprobar_vigencia(
            modifica_checkpoint=True,
        )

        raise RuntimeError("Fallo de LangGraph")

    with pytest.raises(RuntimeError, match="Fallo de LangGraph"):
        with ExitStack() as recursos:
            recursos.enter_context(
                admision.reservar_hilo(thread_id)
            )

            ejecutor.ejecutar(
                tarea,
                recursos,
                thread_id=thread_id,
                contexto_cuota=None,
            )

    with pytest.raises(ApiError) as error:
        with admision.reservar_hilo(thread_id):
            pytest.fail("El hilo debe estar invalidado.")

    assert error.value.code == ErrorCode.THREAD_STATE_LOST

    with admision.reservar_capacidad():
        pass


# =========================================================
# OBSERVABILIDAD DE EJECUCIONES
# =========================================================


@pytest.fixture
def eventos_tecnicos(caplog, monkeypatch):
    """Captura eventos asociados a una petición ficticia."""
    request_id = str(uuid4())

    monkeypatch.setattr(EVENT_LOGGER, "propagate", False)
    monkeypatch.setattr(EVENT_LOGGER, "handlers", [caplog.handler])

    caplog.set_level(logging.INFO, logger=EVENT_LOGGER.name)

    token = request_id_context.set(request_id)

    try:
        yield request_id, caplog

    finally:
        request_id_context.reset(token)


def obtener_eventos(caplog):
    """Recupera exclusivamente los eventos técnicos propios."""
    return [
        json.loads(registro.getMessage())
        for registro in caplog.records
        if registro.name == EVENT_LOGGER.name
    ]

def test_executor_propaga_request_id(
    recursos_ejecucion,
    eventos_tecnicos,
):
    """Correlaciona los eventos del coordinador y del worker."""
    ejecutor, admision, _ = recursos_ejecucion
    request_id, caplog = eventos_tecnicos
    thread_id = uuid4()

    def tarea(presupuesto):
        registrar_evento("test_worker")
        return "resultado válido"

    with ExitStack() as recursos:
        recursos.enter_context(
            admision.reservar_hilo(thread_id)
        )

        resultado = ejecutor.ejecutar(
            tarea,
            recursos,
            thread_id=thread_id,
            contexto_cuota=None,
        )

    assert resultado == "resultado válido"

    eventos = obtener_eventos(caplog)

    assert {evento["event"] for evento in eventos} == {
        "execution_admitted",
        "test_worker",
        "execution_completed",
    }

    assert all(
        evento["request_id"] == request_id
        for evento in eventos
    )

    finalizado = next(
        evento for evento in eventos
        if evento["event"] == "execution_completed"
    )

    assert finalizado["thread_id"] == str(thread_id)
    assert finalizado["duration_ms"] >= 0


def test_rate_limit_no_registra_identidad(
    recursos_ejecucion,
    contexto_free,
    eventos_tecnicos,
):
    """Registra el ámbito agotado sin revelar la identidad."""
    _, _, limitador = recursos_ejecucion
    request_id, caplog = eventos_tecnicos

    reservar_cuota_comercial(limitador, contexto_free)
    reservar_cuota_comercial(limitador, contexto_free)

    with pytest.raises(ApiError) as error:
        reservar_cuota_comercial(limitador, contexto_free)

    assert error.value.code == ErrorCode.RATE_LIMIT_EXCEEDED

    eventos = obtener_eventos(caplog)

    assert len(eventos) == 1

    evento = eventos[0]

    assert evento["request_id"] == request_id
    assert evento["event"] == "rate_limit_exceeded"
    assert evento["scopes"] == ["commercial_free"]
    assert evento["retry_after"] > 0
    assert evento["level"] == "WARNING"

    assert str(contexto_free.api_key_id) not in caplog.text


def test_executor_no_registra_excepcion_completa(
    recursos_ejecucion,
    eventos_tecnicos,
):
    """Registra el fallo sin revelar el contenido de la excepción."""
    ejecutor, admision, _ = recursos_ejecucion
    request_id, caplog = eventos_tecnicos
    thread_id = uuid4()
    secreto = "credencial-ficticia-no-registrable"

    def tarea(presupuesto):
        raise RuntimeError(secreto)

    with pytest.raises(RuntimeError):
        with ExitStack() as recursos:
            recursos.enter_context(
                admision.reservar_hilo(thread_id)
            )

            ejecutor.ejecutar(
                tarea,
                recursos,
                thread_id=thread_id,
                contexto_cuota=None,
            )

    eventos = obtener_eventos(caplog)

    fallo = next(
        evento for evento in eventos
        if evento["event"] == "execution_failed"
    )

    assert fallo["request_id"] == request_id
    assert fallo["thread_id"] == str(thread_id)
    assert fallo["level"] == "ERROR"
    assert fallo["duration_ms"] >= 0

    assert secreto not in caplog.text


# =========================================================
# VALIDACIÓN DE RESULTADOS DEL AGENTE
# =========================================================

@pytest.fixture
def resultado_agente() -> EstadoProducto:
    """Proporciona un resultado válido pendiente de HITL."""
    estado = crear_estado_producto(
        thread_id=str(uuid4()),
    )

    estado.update({
        "respuesta": "Consulta resuelta.",
        "plan": [
            "Identificar el residuo.",
            "Comprobar su destino.",
        ],
        "pendiente_hitl": True,
        "approval_id": str(uuid4()),
        "turnos_consumidos": 1,
        "abstencion": False,
        "estado_evidencia": "suficiente",
    })

    return estado

@pytest.mark.parametrize("aprobado", [None, True, False])
def test_validar_resultado_agente_valido(
    resultado_agente: EstadoProducto,
    aprobado: bool | None,
) -> None:
    """Admite los tres resultados válidos de LangGraph."""
    if aprobado is not None:
        resultado_agente.update({
            "pendiente_hitl": False,
            "approval_id": None,
            "plan_aprobado": aprobado,
            "done": aprobado,
        })

    if aprobado is False:
        resultado_agente.update({
            "plan": [],
            "respuesta": "Plan rechazado.",
            "abstencion": True,
            "estado_evidencia": "insuficiente",
        })

    resultado = validar_resultado_agente(
        resultado_agente,
        thread_id=UUID(resultado_agente["thread_id"]),
        turnos_esperados=1,
        aprobado_esperado=aprobado,
    )

    assert isinstance(resultado, AskOut)
    assert resultado.plan_aprobado is aprobado
    assert resultado.pendiente_hitl is (aprobado is None)
    assert resultado.done is (aprobado is True)


@pytest.mark.parametrize(
    "campo, valor",
    [
        ("error", "Fallo técnico."),
        ("respuesta", ""),
        ("fuentes", None),
        ("evidencias", None),
        ("turnos_consumidos", 0),
    ],
)
def test_validar_resultado_agente_invalido(
    resultado_agente: EstadoProducto,
    campo: str,
    valor: object,
) -> None:
    """Traduce los fallos internos al catálogo de errores."""
    resultado_agente[campo] = valor

    with pytest.raises(ApiError) as error:
        validar_resultado_agente(
            resultado_agente,
            thread_id=UUID(resultado_agente["thread_id"]),
            turnos_esperados=1,
            aprobado_esperado=None,
        )

    assert error.value.code == ErrorCode.INTERNAL_SERVER_ERROR


def test_validar_resultado_agente_campo_ausente(
    resultado_agente: EstadoProducto,
) -> None:
    """Rechaza un resultado cuyo contrato está incompleto."""
    del resultado_agente["respuesta"]

    with pytest.raises(ApiError) as error:
        validar_resultado_agente(
            resultado_agente,
            thread_id=UUID(resultado_agente["thread_id"]),
            turnos_esperados=1,
            aprobado_esperado=None,
        )

    assert error.value.code == ErrorCode.INTERNAL_SERVER_ERROR


@pytest.mark.parametrize(
    "caso",
    ["thread_id", "turnos", "aprobacion"],
)
def test_validar_resultado_agente_inconsistente(
    resultado_agente: EstadoProducto,
    caso: str,
) -> None:
    """Rechaza resultados incompatibles con la operación solicitada."""
    thread_id = UUID(resultado_agente["thread_id"])

    with pytest.raises(ApiError) as error:
        validar_resultado_agente(
            resultado_agente,
            thread_id=uuid4() if caso == "thread_id" else thread_id,
            turnos_esperados=2 if caso == "turnos" else 1,
            aprobado_esperado=True if caso == "aprobacion" else None,
        )

    assert error.value.code == ErrorCode.INTERNAL_SERVER_ERROR


def test_resultado_invalido_invalida_checkpoint(
    resultado_agente: EstadoProducto,
    recursos_ejecucion,
) -> None:
    """Impide reutilizar un hilo tras una ejecución inválida."""
    ejecutor, admision, _ = recursos_ejecucion
    thread_id = UUID(resultado_agente["thread_id"])

    resultado_agente["respuesta"] = ""

    def tarea(presupuesto: PresupuestoEjecucion) -> AskOut:
        """Simula un resultado inválido después de ejecutar el grafo."""
        presupuesto.comprobar_vigencia(
            modifica_checkpoint=True,
        )

        return validar_resultado_agente(
            resultado_agente,
            thread_id=thread_id,
            turnos_esperados=1,
            aprobado_esperado=None,
        )

    with pytest.raises(ApiError) as error:
        with ExitStack() as recursos:
            recursos.enter_context(
                admision.reservar_hilo(thread_id),
            )

            ejecutor.ejecutar(
                tarea,
                recursos,
                thread_id=thread_id,
                contexto_cuota=None,
            )

    assert error.value.code == ErrorCode.INTERNAL_SERVER_ERROR

    with pytest.raises(ApiError) as error:
        with admision.reservar_hilo(thread_id):
            pytest.fail("El hilo debe estar invalidado.")

    assert error.value.code == ErrorCode.THREAD_STATE_LOST

    with admision.reservar_capacidad():
        pass


def test_resultado_invalido_no_expone_datos(
    resultado_agente: EstadoProducto,
    eventos_tecnicos,
) -> None:
    """Registra el fallo sin revelar información interna."""
    request_id, caplog = eventos_tecnicos
    thread_id = UUID(resultado_agente["thread_id"])
    secreto = "credencial-ficticia-no-registrable"

    resultado_agente["error"] = secreto

    with pytest.raises(ApiError) as error:
        validar_resultado_agente(
            resultado_agente,
            thread_id=thread_id,
            turnos_esperados=1,
            aprobado_esperado=None,
        )

    eventos = obtener_eventos(caplog)

    fallo = next(
        evento for evento in eventos
        if evento["event"] == "agent_result_invalid"
    )

    assert fallo["request_id"] == request_id
    assert fallo["thread_id"] == str(thread_id)
    assert fallo["error_code"] == "INTERNAL_SERVER_ERROR"
    assert fallo["level"] == "ERROR"

    assert secreto not in caplog.text
    assert secreto not in str(error.value)

# =========================================================
# RECUPERACIÓN DEL ESTADO OPERATIVO
# =========================================================

@pytest.mark.parametrize("aprobado", [None, True, False])
def test_recuperar_estado_operativo_valido(
    resultado_agente: EstadoProducto,
    monkeypatch: pytest.MonkeyPatch,
    aprobado: bool | None,
) -> None:
    """Recupera checkpoints pendientes, aprobados y rechazados."""
    if aprobado is not None:
        resultado_agente.update({
            "pendiente_hitl": False,
            "approval_id": None,
            "plan_aprobado": aprobado,
            "done": aprobado,
        })

    if aprobado is False:
        resultado_agente.update({
            "plan": [],
            "respuesta": "Plan rechazado.",
            "abstencion": True,
            "estado_evidencia": "insuficiente",
        })

    lectura = Mock(return_value=resultado_agente)

    monkeypatch.setattr(
        servicio,
        "obtener_estado_hilo",
        lectura,
    )

    admision = ControlAdmision(max_workers=1)
    thread_id = UUID(resultado_agente["thread_id"])

    with admision.reservar_hilo(thread_id):
        estado = recuperar_estado_operativo(
            thread_id,
            admision,
        )

    assert estado == resultado_agente

    lectura.assert_called_once_with(str(thread_id))

    with admision.reservar_hilo(thread_id):
        pass


@pytest.mark.parametrize(
    "caso",
    ["inexistente", "inconsistente"],
)
def test_recuperar_estado_operativo_perdido(
    monkeypatch: pytest.MonkeyPatch,
    caso: str,
) -> None:
    """Invalida conversaciones cuyo checkpoint no es recuperable."""
    lectura = Mock(return_value=None)

    if caso == "inconsistente":
        lectura.side_effect = RuntimeError(
            "Checkpoint incompleto.",
        )

    monkeypatch.setattr(
        servicio,
        "obtener_estado_hilo",
        lectura,
    )

    admision = ControlAdmision(max_workers=1)
    thread_id = uuid4()

    with pytest.raises(ApiError) as error:
        with admision.reservar_hilo(thread_id):
            recuperar_estado_operativo(
                thread_id,
                admision,
            )

    assert error.value.code == ErrorCode.THREAD_STATE_LOST

    with pytest.raises(ApiError) as error:
        with admision.reservar_hilo(thread_id):
            pytest.fail("El hilo debe estar invalidado.")

    assert error.value.code == ErrorCode.THREAD_STATE_LOST

    lectura.assert_called_once_with(str(thread_id))


@pytest.mark.parametrize(
    "campo, valor",
    [
        ("error", "Fallo técnico."),
        ("max_turns", True),
        ("max_turns", 0),
        ("max_turns", MAX_TURNS_LIMIT + 1),
        ("turnos_consumidos", MAX_TURNS_LIMIT + 1),
        ("turnos_consumidos", 0),
        ("contexto_revision", None),
    ],
)
def test_recuperar_estado_operativo_invalido(
    resultado_agente: EstadoProducto,
    monkeypatch: pytest.MonkeyPatch,
    campo: str,
    valor: object,
) -> None:
    """Rechaza valores inconsistentes del checkpoint recuperado."""
    resultado_agente[campo] = valor

    monkeypatch.setattr(
        servicio,
        "obtener_estado_hilo",
        Mock(return_value=resultado_agente),
    )

    admision = ControlAdmision(max_workers=1)
    thread_id = UUID(resultado_agente["thread_id"])

    with pytest.raises(ApiError) as error:
        with admision.reservar_hilo(thread_id):
            recuperar_estado_operativo(
                thread_id,
                admision,
            )

    assert error.value.code == ErrorCode.THREAD_STATE_LOST


def test_recuperar_estado_operativo_turnos_agotados(
    resultado_agente: EstadoProducto,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Permite recuperar un estado válido con turnos agotados."""
    resultado_agente["turnos_consumidos"] = (
        resultado_agente["max_turns"]
    )

    monkeypatch.setattr(
        servicio,
        "obtener_estado_hilo",
        Mock(return_value=resultado_agente),
    )

    admision = ControlAdmision(max_workers=1)
    thread_id = UUID(resultado_agente["thread_id"])

    with admision.reservar_hilo(thread_id):
        estado = recuperar_estado_operativo(
            thread_id,
            admision,
        )

    assert estado["turnos_consumidos"] == estado["max_turns"]


# =========================================================
# ADMISIBILIDAD DE NUEVOS TURNOS
# =========================================================

@pytest.mark.parametrize(
    "aprobado, agotado, codigo",
    [
        (True, False, ErrorCode.THREAD_CLOSED),
        (True, True, ErrorCode.THREAD_CLOSED),
        (None, False, ErrorCode.PENDING_APPROVAL),
        (None, True, ErrorCode.PENDING_APPROVAL),
        (False, True, ErrorCode.TURN_LIMIT_REACHED),
    ],
)
def test_validar_nuevo_turno_rechazado(
    resultado_agente: EstadoProducto,
    aprobado: bool | None,
    agotado: bool,
    codigo: ErrorCode,
) -> None:
    """Rechaza consultas incompatibles con el estado operativo."""
    if aprobado is not None:
        resultado_agente.update({
            "pendiente_hitl": False,
            "approval_id": None,
            "plan_aprobado": aprobado,
            "done": aprobado,
        })

    if aprobado is False:
        resultado_agente.update({
            "plan": [],
            "respuesta": "Plan rechazado.",
            "abstencion": True,
            "estado_evidencia": "insuficiente",
        })

    if agotado:
        resultado_agente["turnos_consumidos"] = (
            resultado_agente["max_turns"]
        )

    original = deepcopy(resultado_agente)

    with pytest.raises(ApiError) as error:
        validar_nuevo_turno(resultado_agente)

    assert error.value.code == codigo
    assert resultado_agente == original


def test_validar_nuevo_turno_disponible(
    resultado_agente: EstadoProducto,
) -> None:
    """Admite una reformulación sin modificar el estado."""
    resultado_agente.update({
        "pendiente_hitl": False,
        "approval_id": None,
        "plan_aprobado": False,
        "done": False,
        "plan": [],
        "respuesta": "Plan rechazado.",
        "abstencion": True,
        "estado_evidencia": "insuficiente",
    })

    original = deepcopy(resultado_agente)

    assert validar_nuevo_turno(resultado_agente) is None
    assert resultado_agente == original


# =========================================================
# ADMISIBILIDAD DE DECISIONES HITL
# =========================================================

@pytest.mark.parametrize("agotado", [False, True])
def test_validar_decision_hitl_valida(
    resultado_agente: EstadoProducto,
    agotado: bool,
) -> None:
    """Admite decisiones incluso cuando no quedan nuevos turnos."""
    if agotado:
        resultado_agente["turnos_consumidos"] = (
            resultado_agente["max_turns"]
        )

    approval_id = resultado_agente["approval_id"]
    assert approval_id is not None

    original = deepcopy(resultado_agente)

    assert validar_decision_hitl(
        resultado_agente,
        approval_id,
    ) is None

    assert resultado_agente == original


@pytest.mark.parametrize("aprobado", [True, False])
def test_validar_decision_hitl_sin_pendiente(
    resultado_agente: EstadoProducto,
    aprobado: bool,
) -> None:
    """Impide resolver una propuesta previamente resuelta."""
    approval_id = resultado_agente["approval_id"]
    assert approval_id is not None

    resultado_agente.update({
        "pendiente_hitl": False,
        "approval_id": None,
        "plan_aprobado": aprobado,
        "done": aprobado,
    })

    original = deepcopy(resultado_agente)

    with pytest.raises(ApiError) as error:
        validar_decision_hitl(
            resultado_agente,
            approval_id,
        )

    assert error.value.code == ErrorCode.NO_PENDING_APPROVAL
    assert resultado_agente == original


def test_validar_decision_hitl_obsoleta(
    resultado_agente: EstadoProducto,
) -> None:
    """Rechaza identificadores ajenos a la propuesta pendiente."""
    approval_id = str(uuid4())

    assert approval_id != resultado_agente["approval_id"]

    original = deepcopy(resultado_agente)

    with pytest.raises(ApiError) as error:
        validar_decision_hitl(
            resultado_agente,
            approval_id,
        )

    assert error.value.code == ErrorCode.STALE_APPROVAL
    assert resultado_agente == original


# =========================================================
# ADMISIÓN DE CONSULTAS COSTOSAS
# =========================================================


@pytest.mark.parametrize("nueva", [True, False])
def test_ejecutar_consulta_admitida(
    recursos_ejecucion: tuple[
        EjecutorAsistente,
        ControlAdmision,
        SlidingWindowLog,
    ],
    contexto_free: AuthContext,
    monkeypatch: pytest.MonkeyPatch,
    nueva: bool,
) -> None:
    """Admite consultas conservando su identidad y bloqueo."""
    ejecutor, admision, limitador = recursos_ejecucion

    thread_id = uuid4()

    generador = Mock(return_value=str(thread_id))

    monkeypatch.setattr(
        servicio,
        "nuevo_thread_id",
        generador,
    )

    estado = None

    def tarea(
        identificador: UUID,
        presupuesto: PresupuestoEjecucion,
    ) -> str:
        """Comprueba los recursos disponibles dentro del worker."""
        assert identificador == thread_id

        presupuesto.comprobar_vigencia()

        with pytest.raises(ApiError) as error:
            with admision.reservar_hilo(identificador):
                pytest.fail("El hilo debe permanecer reservado.")

        assert error.value.code == ErrorCode.THREAD_BUSY

        return "resultado válido"

    with ExitStack() as recursos:
        if not nueva:
            estado = crear_estado_producto(
                thread_id=str(thread_id),
            )

            recursos.enter_context(
                admision.reservar_hilo(thread_id),
            )

        identificador, resultado = ejecutar_consulta_admitida(
            tarea,
            recursos,
            estado=estado,
            contexto=contexto_free,
            admision=admision,
            ejecutor=ejecutor,
        )

        assert identificador == thread_id
        assert resultado == "resultado válido"

        with pytest.raises(ApiError) as error:
            with admision.reservar_hilo(thread_id):
                pytest.fail("El hilo debe seguir reservado.")

        assert error.value.code == ErrorCode.THREAD_BUSY

    if nueva:
        generador.assert_called_once()
    else:
        generador.assert_not_called()

    with admision.reservar_hilo(thread_id):
        with admision.reservar_capacidad():
            pass

    reservar_cuota_comercial(limitador, contexto_free)

    with pytest.raises(ApiError) as error:
        reservar_cuota_comercial(limitador, contexto_free)

    assert error.value.code == ErrorCode.RATE_LIMIT_EXCEEDED


@pytest.mark.parametrize(
    "caso, codigo",
    [
        ("capacidad", ErrorCode.SERVER_BUSY),
        ("cuota", ErrorCode.RATE_LIMIT_EXCEEDED),
    ],
)
def test_ejecutar_consulta_admitida_rechazada(
    recursos_ejecucion: tuple[
        EjecutorAsistente,
        ControlAdmision,
        SlidingWindowLog,
    ],
    contexto_free: AuthContext,
    monkeypatch: pytest.MonkeyPatch,
    caso: str,
    codigo: ErrorCode,
) -> None:
    """Libera el identificador de una consulta no admitida."""
    ejecutor, admision, limitador = recursos_ejecucion

    thread_id = uuid4()

    generador = Mock(return_value=str(thread_id))

    monkeypatch.setattr(
        servicio,
        "nuevo_thread_id",
        generador,
    )

    tarea = Mock()

    with ExitStack() as ocupacion:
        if caso == "capacidad":
            ocupacion.enter_context(
                admision.reservar_capacidad(),
            )

        else:
            reservar_cuota_comercial(
                limitador,
                contexto_free,
            )

            reservar_cuota_comercial(
                limitador,
                contexto_free,
            )

        with pytest.raises(ApiError) as error:
            with ExitStack() as recursos:
                ejecutar_consulta_admitida(
                    tarea,
                    recursos,
                    estado=None,
                    contexto=contexto_free,
                    admision=admision,
                    ejecutor=ejecutor,
                )

        assert error.value.code == codigo

    tarea.assert_not_called()
    generador.assert_called_once()

    with admision.reservar_hilo(thread_id):
        with admision.reservar_capacidad():
            pass

    if caso == "capacidad":
        reservar_cuota_comercial(
            limitador,
            contexto_free,
        )

        reservar_cuota_comercial(
            limitador,
            contexto_free,
        )

        with pytest.raises(ApiError) as error:
            reservar_cuota_comercial(
                limitador,
                contexto_free,
            )

        assert error.value.code == ErrorCode.RATE_LIMIT_EXCEEDED


# =========================================================
# IDENTIFICACIÓN VISUAL DENTRO DEL WORKER
# =========================================================


def test_identificar_imagen_admitida_sin_imagen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No ejecuta identificación en una consulta textual."""
    identificar = Mock()

    monkeypatch.setattr(
        servicio,
        "identificar_entrada_visual",
        identificar,
    )

    presupuesto = PresupuestoEjecucion(60.0)

    resultado = identificar_imagen_admitida(
        None,
        estado=None,
        presupuesto=presupuesto,
    )

    assert resultado is None

    identificar.assert_not_called()


def test_identificar_imagen_admitida_valida(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Conserva la identificación admitida dentro del presupuesto."""
    identificacion = {
        "estado": "allowed",
        "descripcion": "Una botella de plástico.",
    }

    identificar = Mock(return_value=identificacion)

    monkeypatch.setattr(
        servicio,
        "identificar_entrada_visual",
        identificar,
    )

    presupuesto = PresupuestoEjecucion(60.0)

    resultado = identificar_imagen_admitida(
        (b"imagen adaptada", "PNG"),
        estado=None,
        presupuesto=presupuesto,
    )

    assert resultado == identificacion

    identificar.assert_called_once_with(
        b"imagen adaptada",
        "PNG",
        thread_id=None,
        turnos_consumidos=0,
    )

    assert presupuesto.invalidar() is False


@pytest.mark.parametrize(
    "con_hilo, clasificacion, motivo",
    [
        (False, "out_of_domain", "fuera_de_dominio"),
        (True, "uncertain", "ambiguedad"),
    ],
)
def test_identificar_imagen_admitida_rechazo_semantico(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    con_hilo: bool,
    clasificacion: str,
    motivo: str,
) -> None:
    """Conserva únicamente la identidad previamente autorizada."""
    assets = tmp_path / "assets"
    assets.mkdir()

    monkeypatch.setattr("api.images.ASSETS_DIR", assets)

    modelo = Mock(return_value={
        "estado": clasificacion,
        "descripcion": "Descripción interna de prueba.",
    })

    monkeypatch.setattr(
        servicio,
        "identificar_imagen",
        modelo,
    )

    estado = None
    thread_id = None
    turnos = 0

    if con_hilo:
        thread_id = str(uuid4())
        turnos = 1

        estado = crear_estado_producto(
            thread_id=thread_id,
        )

        estado["turnos_consumidos"] = turnos

    presupuesto = PresupuestoEjecucion(60.0)

    resultado = identificar_imagen_admitida(
        (b"imagen adaptada", "PNG"),
        estado=estado,
        presupuesto=presupuesto,
    )

    assert isinstance(resultado, AskOut)
    assert resultado.thread_id == thread_id
    assert resultado.turnos_consumidos == turnos
    assert resultado.motivo == motivo
    assert resultado.pendiente_hitl is False
    assert resultado.approval_id is None

    modelo.assert_called_once()

    assert presupuesto.invalidar() is False
    assert not Path(modelo.call_args.args[0]).exists()

    if estado is not None:
        assert estado["turnos_consumidos"] == turnos


@pytest.mark.parametrize("antes", [True, False])
def test_identificar_imagen_admitida_timeout(
    monkeypatch: pytest.MonkeyPatch,
    antes: bool,
) -> None:
    """Impide iniciar o aceptar identificaciones fuera de plazo."""
    ahora = 0.0

    presupuesto = PresupuestoEjecucion(
        60.0,
        reloj=lambda: ahora,
    )

    def identificar(*args: object, **kwargs: object) -> dict:
        """Simula una identificación que agota el presupuesto."""
        nonlocal ahora

        ahora = 61.0

        return {
            "estado": "allowed",
            "descripcion": "Una botella de plástico.",
        }

    modelo = Mock(side_effect=identificar)

    monkeypatch.setattr(
        servicio,
        "identificar_entrada_visual",
        modelo,
    )

    if antes:
        ahora = 61.0

    with pytest.raises(ApiError) as error:
        identificar_imagen_admitida(
            (b"imagen adaptada", "PNG"),
            estado=None,
            presupuesto=presupuesto,
        )

    assert error.value.code == ErrorCode.AGENT_TIMEOUT

    if antes:
        modelo.assert_not_called()
    else:
        modelo.assert_called_once()

    assert presupuesto.invalidar() is False


# =========================================================
# CREACIÓN PERSISTENTE DE CONVERSACIONES
# =========================================================


@pytest.fixture
def contexto_persistente(clean_db: Engine) -> AuthContext:
    """Crea una credencial Free en PostgreSQL de pruebas."""
    with Session(clean_db) as session:
        api_key = ApiKey(
            key_hash=hash_secret(generate_secret()),
            role=ApiKeyRole.FREE,
        )

        db.create_api_key(session, api_key)
        session.flush()

        contexto = AuthContext(
            user_id=None,
            api_key_id=api_key.id,
            role=ApiKeyRole.FREE,
        )

        session.commit()

    return contexto


@pytest.mark.integration
def test_preparar_estado_ejecucion_nuevo(
    clean_db: Engine,
    contexto_persistente: AuthContext,
) -> None:
    """Persiste una conversación e inicializa su estado operativo."""
    thread_id = uuid4()
    presupuesto = PresupuestoEjecucion(60.0)

    estado = preparar_estado_ejecucion(
        clean_db,
        contexto_persistente,
        thread_id,
        estado=None,
        presupuesto=presupuesto,
    )

    assert estado["thread_id"] == str(thread_id)
    assert estado["turnos_consumidos"] == 0
    assert estado["done"] is False
    assert estado["pendiente_hitl"] is False
    assert estado["approval_id"] is None

    with Session(clean_db) as session:
        conversacion = db.get_conversation_by_id(
            session,
            thread_id,
        )

        assert conversacion is not None
        assert conversacion.id == thread_id
        assert conversacion.api_key_id == contexto_persistente.api_key_id

        assert db.list_messages(session, thread_id) == []

    assert presupuesto.invalidar() is False


def test_preparar_estado_ejecucion_existente(
    monkeypatch: pytest.MonkeyPatch,
    contexto_free: AuthContext,
) -> None:
    """Reutiliza el estado autorizado sin iniciar otra sesión SQL."""
    thread_id = uuid4()

    estado = crear_estado_producto(
        thread_id=str(thread_id),
    )

    estado["turnos_consumidos"] = 1

    sesion = Mock()

    monkeypatch.setattr(
        servicio,
        "Session",
        sesion,
    )

    presupuesto = PresupuestoEjecucion(60.0)

    resultado = preparar_estado_ejecucion(
        Mock(spec=Engine),
        contexto_free,
        thread_id,
        estado=estado,
        presupuesto=presupuesto,
    )

    assert resultado is estado
    assert resultado["turnos_consumidos"] == 1

    sesion.assert_not_called()


def test_preparar_estado_ejecucion_timeout_previo(
    monkeypatch: pytest.MonkeyPatch,
    contexto_free: AuthContext,
) -> None:
    """Impide iniciar una transacción con el presupuesto agotado."""
    ahora = 0.0

    presupuesto = PresupuestoEjecucion(
        60.0,
        reloj=lambda: ahora,
    )

    ahora = 61.0

    sesion = Mock()

    monkeypatch.setattr(
        servicio,
        "Session",
        sesion,
    )

    with pytest.raises(ApiError) as error:
        preparar_estado_ejecucion(
            Mock(spec=Engine),
            contexto_free,
            uuid4(),
            estado=None,
            presupuesto=presupuesto,
        )

    assert error.value.code == ErrorCode.AGENT_TIMEOUT

    sesion.assert_not_called()

    assert presupuesto.invalidar() is False


@pytest.mark.integration
def test_preparar_estado_ejecucion_timeout_posterior(
    clean_db: Engine,
    contexto_persistente: AuthContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Conserva la fila confirmada sin iniciar un estado tardío."""
    ahora = 0.0

    presupuesto = PresupuestoEjecucion(
        60.0,
        reloj=lambda: ahora,
    )

    thread_id = uuid4()

    crear_original = db.create_conversation

    def crear_con_timeout(*args, **kwargs):
        """Agota el presupuesto durante la transacción."""
        nonlocal ahora

        conversacion = crear_original(*args, **kwargs)

        ahora = 61.0

        return conversacion

    monkeypatch.setattr(
        db,
        "create_conversation",
        crear_con_timeout,
    )

    inicializar = Mock()

    monkeypatch.setattr(
        servicio,
        "crear_estado_producto",
        inicializar,
    )

    with pytest.raises(ApiError) as error:
        preparar_estado_ejecucion(
            clean_db,
            contexto_persistente,
            thread_id,
            estado=None,
            presupuesto=presupuesto,
        )

    assert error.value.code == ErrorCode.AGENT_TIMEOUT

    inicializar.assert_not_called()

    with Session(clean_db) as session:
        conversacion = db.get_conversation_by_id(
            session,
            thread_id,
        )

        assert conversacion is not None
        assert db.list_messages(session, thread_id) == []

    assert presupuesto.invalidar() is False


def test_preparar_estado_ejecucion_fallo_commit(
    monkeypatch: pytest.MonkeyPatch,
    contexto_free: AuthContext,
) -> None:
    """Impide inicializar el estado si falla la confirmación SQL."""
    thread_id = uuid4()

    session = MagicMock(spec=Session)
    session.__enter__.return_value = session

    session.commit.side_effect = SQLAlchemyError(
        "Fallo de confirmación simulado.",
    )

    monkeypatch.setattr(
        servicio,
        "Session",
        Mock(return_value=session),
    )

    crear = Mock()
    inicializar = Mock()

    monkeypatch.setattr(
        db,
        "create_conversation",
        crear,
    )

    monkeypatch.setattr(
        servicio,
        "crear_estado_producto",
        inicializar,
    )

    presupuesto = PresupuestoEjecucion(60.0)

    with pytest.raises(ApiError) as error:
        preparar_estado_ejecucion(
            Mock(spec=Engine),
            contexto_free,
            thread_id,
            estado=None,
            presupuesto=presupuesto,
        )

    assert error.value.code == ErrorCode.INTERNAL_SERVER_ERROR

    crear.assert_called_once_with(
        session,
        thread_id,
        contexto_free.api_key_id,
    )

    session.commit.assert_called_once()
    session.__exit__.assert_called_once()
    inicializar.assert_not_called()

    assert presupuesto.invalidar() is False


def test_preparar_estado_ejecucion_sin_clave(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Impide crear conversaciones sin una clave asociada."""
    contexto = AuthContext(
        user_id=uuid4(),
        api_key_id=None,
        role=None,
    )

    sesion = Mock()

    monkeypatch.setattr(
        servicio,
        "Session",
        sesion,
    )

    presupuesto = PresupuestoEjecucion(60.0)

    with pytest.raises(ApiError) as error:
        preparar_estado_ejecucion(
            Mock(spec=Engine),
            contexto,
            uuid4(),
            estado=None,
            presupuesto=presupuesto,
        )

    assert error.value.code == ErrorCode.API_KEY_REQUIRED

    sesion.assert_not_called()


# =========================================================
# EJECUCIÓN CONTROLADA DEL TURNO
# =========================================================


@pytest.mark.parametrize("multimodal", [False, True])
def test_ejecutar_turno_worker_valido(
    monkeypatch: pytest.MonkeyPatch,
    contexto_free: AuthContext,
    resultado_agente: EstadoProducto,
    multimodal: bool,
) -> None:
    """Integra las fases previas y valida el resultado del agente."""
    thread_id = UUID(resultado_agente["thread_id"])

    estado_base = crear_estado_producto(thread_id=str(thread_id))

    identificacion = (
        {
            "estado": "allowed",
            "descripcion": "Una botella de plástico.",
        }
        if multimodal
        else None
    )

    imagen = (
        (b"imagen adaptada", "PNG")
        if multimodal
        else None
    )

    identificar = Mock(return_value=identificacion)
    preparar = Mock(return_value=estado_base)
    procesar = Mock(return_value=resultado_agente)

    monkeypatch.setattr(servicio, "identificar_imagen_admitida", identificar)

    monkeypatch.setattr(servicio, "preparar_estado_ejecucion", preparar)

    monkeypatch.setattr(servicio, "procesar_turno", procesar)

    engine = Mock(spec=Engine)
    presupuesto = PresupuestoEjecucion(60.0)
    ubicacion = UbicacionIn(latitud=40.4168, longitud=-3.7038)

    pregunta = "¿Dónde tiro una botella de plástico?"

    resultado, estado = ejecutar_turno_worker(
        engine,
        contexto_free,
        thread_id,
        pregunta,
        estado=None,
        presupuesto=presupuesto,
        ubicacion=ubicacion,
        max_steps=2,
        imagen_adaptada=imagen,
    )

    identificar.assert_called_once_with(
        imagen,
        estado=None,
        presupuesto=presupuesto,
    )

    preparar.assert_called_once_with(
        engine,
        contexto_free,
        thread_id,
        estado=None,
        presupuesto=presupuesto,
    )

    procesar.assert_called_once_with(
        estado_base,
        pregunta,
        str(thread_id),
        max_steps=2,
        ubicacion={"latitud": 40.4168, "longitud": -3.7038},
        identificacion_imagen=identificacion,
    )

    assert isinstance(resultado, AskOut)
    assert resultado.thread_id == str(thread_id)
    assert resultado.turnos_consumidos == 1
    assert resultado.pendiente_hitl is True
    assert resultado.plan_aprobado is None
    assert resultado.done is False

    assert estado is resultado_agente
    assert presupuesto.invalidar() is True


def test_ejecutar_turno_worker_respuesta_previa(
    monkeypatch: pytest.MonkeyPatch,
    contexto_free: AuthContext,
) -> None:
    """Impide crear conversaciones tras un rechazo semántico."""
    respuesta = filtrar_entrada("¿Cómo programo una API?")

    assert isinstance(respuesta, AskOut)

    identificar = Mock(return_value=respuesta)
    preparar = Mock()
    procesar = Mock()

    monkeypatch.setattr(servicio, "identificar_imagen_admitida", identificar)

    monkeypatch.setattr(servicio, "preparar_estado_ejecucion", preparar)

    monkeypatch.setattr(servicio, "procesar_turno", procesar)

    presupuesto = PresupuestoEjecucion(60.0)

    resultado, estado = ejecutar_turno_worker(
        Mock(spec=Engine),
        contexto_free,
        uuid4(),
        "¿Dónde reciclo este residuo?",
        auto_aprobar=True,
        estado=None,
        presupuesto=presupuesto,
        imagen_adaptada=(b"imagen adaptada", "PNG"),
    )

    assert resultado is respuesta
    assert resultado.thread_id is None
    assert resultado.turnos_consumidos == 0
    assert estado is None

    identificar.assert_called_once()
    preparar.assert_not_called()
    procesar.assert_not_called()

    assert presupuesto.invalidar() is False


@pytest.mark.parametrize(
    "caso, codigo, expuesto",
    [
        ("previo", ErrorCode.AGENT_TIMEOUT, False),
        ("posterior", ErrorCode.AGENT_TIMEOUT, True),
        ("invalido", ErrorCode.INTERNAL_SERVER_ERROR, True),
    ],
)
def test_ejecutar_turno_worker_fallo(
    monkeypatch: pytest.MonkeyPatch,
    contexto_free: AuthContext,
    resultado_agente: EstadoProducto,
    caso: str,
    codigo: ErrorCode,
    expuesto: bool,
) -> None:
    """Controla fallos antes y después de exponer el checkpoint."""
    thread_id = UUID(resultado_agente["thread_id"])

    estado_base = crear_estado_producto(
        thread_id=str(thread_id),
    )

    ahora = 0.0

    presupuesto = PresupuestoEjecucion(
        60.0,
        reloj=lambda: ahora,
    )

    def preparar(*args, **kwargs) -> EstadoProducto:
        """Simula la preparación del estado operativo."""
        nonlocal ahora

        if caso == "previo":
            ahora = 61.0

        return estado_base

    def procesar(*args, **kwargs) -> EstadoProducto:
        """Simula el resultado producido por LangGraph."""
        nonlocal ahora

        if caso == "posterior":
            ahora = 61.0

        elif caso == "invalido":
            resultado_agente["turnos_consumidos"] = 2

        return resultado_agente

    agente = Mock(side_effect=procesar)

    monkeypatch.setattr(
        servicio,
        "preparar_estado_ejecucion",
        preparar,
    )

    monkeypatch.setattr(
        servicio,
        "procesar_turno",
        agente,
    )

    with pytest.raises(ApiError) as error:
        ejecutar_turno_worker(
            Mock(spec=Engine),
            contexto_free,
            thread_id,
            "¿Dónde tiro una botella de plástico?",
            estado=None,
            presupuesto=presupuesto,
        )

    assert error.value.code == codigo

    if caso == "previo":
        agente.assert_not_called()
    else:
        agente.assert_called_once()

    assert presupuesto.invalidar() is expuesto


# =========================================================
# RESOLUCIÓN HITL DENTRO DEL WORKER
# =========================================================


@pytest.mark.parametrize("aprobado", [True, False])
def test_resolver_hitl_worker_valido(
    monkeypatch: pytest.MonkeyPatch,
    resultado_agente: EstadoProducto,
    aprobado: bool,
) -> None:
    """Resuelve HITL sin incrementar el contador de turnos."""
    thread_id = UUID(resultado_agente["thread_id"])
    approval_id = resultado_agente["approval_id"]

    estado_final = deepcopy(resultado_agente)

    estado_final.update({
        "pendiente_hitl": False,
        "approval_id": None,
        "plan_aprobado": aprobado,
        "done": aprobado,
    })

    if not aprobado:
        estado_final.update({
            "plan": [],
            "respuesta": "Plan rechazado.",
            "abstencion": True,
            "estado_evidencia": "insuficiente",
        })

    resolver = Mock(return_value=estado_final)

    monkeypatch.setattr(servicio, "aprobar_plan", resolver)

    presupuesto = PresupuestoEjecucion(60.0)

    resultado, estado = resolver_hitl_worker(
        resultado_agente,
        thread_id,
        aprobado=aprobado,
        approval_id=approval_id,
        presupuesto=presupuesto,
    )

    resolver.assert_called_once_with(
        str(thread_id),
        aprobado,
        approval_id=approval_id,
    )

    assert isinstance(resultado, AskOut)
    assert resultado.thread_id == str(thread_id)
    assert resultado.plan_aprobado is aprobado
    assert resultado.done is aprobado
    assert resultado.pendiente_hitl is False
    assert resultado.approval_id is None
    assert resultado.turnos_consumidos == 1

    assert estado is estado_final
    assert presupuesto.invalidar() is True


@pytest.mark.parametrize("antes", [True, False])
def test_resolver_hitl_worker_timeout(
    monkeypatch: pytest.MonkeyPatch,
    resultado_agente: EstadoProducto,
    antes: bool,
) -> None:
    """Impide iniciar o aceptar una resolución HITL fuera de plazo."""
    ahora = 0.0

    presupuesto = PresupuestoEjecucion(
        60.0,
        reloj=lambda: ahora,
    )

    def resolver(*args, **kwargs) -> EstadoProducto:
        """Simula el agotamiento del presupuesto durante HITL."""
        nonlocal ahora

        ahora = 61.0

        return resultado_agente

    decision = Mock(side_effect=resolver)

    monkeypatch.setattr(servicio, "aprobar_plan", decision)

    if antes:
        ahora = 61.0

    with pytest.raises(ApiError) as error:
        resolver_hitl_worker(
            resultado_agente,
            UUID(resultado_agente["thread_id"]),
            aprobado=True,
            approval_id=resultado_agente["approval_id"],
            presupuesto=presupuesto,
        )

    assert error.value.code == ErrorCode.AGENT_TIMEOUT

    if antes:
        decision.assert_not_called()
    else:
        decision.assert_called_once()

    assert presupuesto.invalidar() is (not antes)


# =========================================================
# EXTRACCIÓN DE TURNOS RESUELTOS
# =========================================================


@pytest.mark.parametrize("aprobado", [True, False])
def test_extraer_turno_resuelto(
    resultado_agente: EstadoProducto,
    aprobado: bool,
) -> None:
    """Extrae la pregunta original y la respuesta definitiva."""
    estado = resultado_agente

    pregunta = "¿Dónde tiro una botella de plástico?"
    propuesta = estado["respuesta"]

    estado["pedido_original"] = pregunta
    estado["pedido"] = "Clasificar botella de plástico."

    estado["historial_turnos"] = registrar_turno(
        estado,
        aprobado=aprobado,
    )

    estado.update({
        "pendiente_hitl": False,
        "approval_id": None,
        "plan_aprobado": aprobado,
        "done": aprobado,
    })

    respuesta = propuesta

    if not aprobado:
        respuesta = "Plan rechazado. Puedes reformular tu consulta."

        estado.update({
            "plan": [],
            "respuesta": respuesta,
            "abstencion": True,
            "estado_evidencia": "insuficiente",
        })

    resultado = validar_resultado_agente(
        estado,
        thread_id=UUID(estado["thread_id"]),
        turnos_esperados=1,
        aprobado_esperado=aprobado,
    )

    turno = extraer_turno_resuelto(resultado, estado)

    assert turno == (1, pregunta, respuesta)

    if not aprobado:
        assert estado["historial_turnos"][-1]["respuesta"] == propuesta
        assert turno[2] != propuesta


def test_extraer_turno_resuelto_respuesta_previa() -> None:
    """No genera mensajes para respuestas anteriores al agente."""
    resultado = filtrar_entrada("¿Cómo programo una API?")

    assert isinstance(resultado, AskOut)

    assert extraer_turno_resuelto(resultado, None) is None


def test_extraer_turno_resuelto_pendiente(
    resultado_agente: EstadoProducto,
) -> None:
    """No genera mensajes mientras HITL permanece pendiente."""
    estado = resultado_agente

    resultado = validar_resultado_agente(
        estado,
        thread_id=UUID(estado["thread_id"]),
        turnos_esperados=1,
        aprobado_esperado=None,
    )

    assert extraer_turno_resuelto(resultado, estado) is None


@pytest.mark.parametrize(
    "caso",
    [
        "sin_estado",
        "sin_historial",
        "decision_distinta",
        "pregunta_distinta",
        "respuesta_distinta",
        "turno_distinto",
    ],
)
def test_extraer_turno_resuelto_invalido(
    resultado_agente: EstadoProducto,
    caso: str,
) -> None:
    """Rechaza inconsistencias antes de escribir en PostgreSQL."""
    estado = resultado_agente

    estado["pedido_original"] = "¿Dónde reciclo una botella?"

    estado["historial_turnos"] = registrar_turno(
        estado,
        aprobado=True,
    )

    estado.update({
        "pendiente_hitl": False,
        "approval_id": None,
        "plan_aprobado": True,
        "done": True,
    })

    resultado = validar_resultado_agente(
        estado,
        thread_id=UUID(estado["thread_id"]),
        turnos_esperados=1,
        aprobado_esperado=True,
    )

    if caso == "sin_estado":
        estado = None

    elif caso == "sin_historial":
        estado["historial_turnos"] = []

    elif caso == "decision_distinta":
        estado["historial_turnos"][-1]["aprobado"] = False

    elif caso == "pregunta_distinta":
        estado["historial_turnos"][-1]["pedido"] = "Otra pregunta."

    elif caso == "respuesta_distinta":
        estado["historial_turnos"][-1]["respuesta"] = "Otra respuesta."

    elif caso == "turno_distinto":
        estado["turnos_consumidos"] = 2

    with pytest.raises(ApiError) as error:
        extraer_turno_resuelto(resultado, estado)

    assert error.value.code == ErrorCode.INTERNAL_SERVER_ERROR


@pytest.mark.parametrize("falla", [False, True])
def test_executor_registra_admision(
    recursos_ejecucion,
    contexto_free,
    falla: bool,
) -> None:
    """Registra la admisión antes de comenzar la tarea."""
    ejecutor, _, _ = recursos_ejecucion

    registro = Mock()
    secuencia = Mock()

    secuencia.attach_mock(registro, "registrar")

    tarea = Mock(
        return_value="resultado válido",
        side_effect=(
            ApiError(ErrorCode.INTERNAL_SERVER_ERROR)
            if falla
            else None
        ),
    )

    secuencia.attach_mock(tarea, "ejecutar")

    with ExitStack() as recursos:
        if falla:
            with pytest.raises(ApiError) as error:
                ejecutor.ejecutar(
                    tarea,
                    recursos,
                    thread_id=uuid4(),
                    contexto_cuota=contexto_free,
                    al_admitir=registro,
                )

            assert error.value.code == ErrorCode.INTERNAL_SERVER_ERROR

        else:
            resultado = ejecutor.ejecutar(
                tarea,
                recursos,
                thread_id=uuid4(),
                contexto_cuota=contexto_free,
                al_admitir=registro,
            )

            assert resultado == "resultado válido"

    registro.assert_called_once_with()
    tarea.assert_called_once()

    assert [
        llamada[0]
        for llamada in secuencia.mock_calls
    ] == ["registrar", "ejecutar"]


def test_executor_fallo_registro_admision(
    recursos_ejecucion,
    contexto_free,
) -> None:
    """Impide ejecutar el agente si falla el registro autorizado."""
    ejecutor, _, _ = recursos_ejecucion

    registro = Mock(
        side_effect=ApiError(ErrorCode.SERVICE_UNAVAILABLE),
    )

    tarea = Mock()

    with pytest.raises(ApiError) as error:
        with ExitStack() as recursos:
            ejecutor.ejecutar(
                tarea,
                recursos,
                thread_id=uuid4(),
                contexto_cuota=contexto_free,
                al_admitir=registro,
            )

    assert error.value.code == ErrorCode.SERVICE_UNAVAILABLE

    registro.assert_called_once_with()
    tarea.assert_not_called()


