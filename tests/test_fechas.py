"""Fecha del comprobante (CbteFch) distinta de hoy: reglas de ARCA, MCP, CLI y ventana.

ARCA acepta hasta 5 días corridos antes o después de hoy para productos y hasta 10 para servicios
y productos y servicios, y no una fecha anterior a la del último comprobante autorizado.
Todo contra un ARCA falso en memoria: nada toca producción.
"""

# ruff: noqa: F811
import re
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from typer.testing import CliRunner

from factumono.cli import app as cli
from factumono.core import fechas, service
from factumono.core.models import Comprobante
from factumono.storage.historial import Historial
from tests.test_app import Mundo, _preparar, mundo  # noqa: F401  (fixture)
from tests.test_cli import WsfeFalso, wsfe_falso  # noqa: F401  (fixture)
from tests.test_mcp import Entorno, _id, entorno  # noqa: F401  (fixture)
from tests.test_service import ArcaFalso

HOY = date(2026, 10, 10)
runner = CliRunner()


# --- reglas puras ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("concepto", "dias"), [(1, 5), (2, 10), (3, 10)], ids=["productos", "servicios", "ambos"]
)
def test_el_rango_permitido_depende_del_concepto(concepto: int, dias: int) -> None:
    fechas.validar_rango(HOY - timedelta(days=dias), HOY, concepto)  # el límite exacto pasa
    fechas.validar_rango(HOY + timedelta(days=dias), HOY, concepto)
    for fuera in (HOY - timedelta(days=dias + 1), HOY + timedelta(days=dias + 1)):
        with pytest.raises(ValueError, match=rf"hasta {dias} días antes o después"):
            fechas.validar_rango(fuera, HOY, concepto)


def test_el_mensaje_de_rango_dice_que_fechas_si_sirven() -> None:
    with pytest.raises(ValueError) as e:
        fechas.validar_rango(date(2026, 9, 1), HOY, 2)
    assert "entre el 30/09/2026 y el 20/10/2026" in str(e.value) and "servicios" in str(e.value)


def test_productos_hacia_adelante_solo_dentro_del_mes() -> None:
    fin_de_mes = date(2026, 10, 29)
    fechas.validar_rango(date(2026, 10, 31), fin_de_mes, 1)  # mismo mes: pasa
    with pytest.raises(ValueError, match="del mismo mes"):
        fechas.validar_rango(date(2026, 11, 2), fin_de_mes, 1)  # 3 días, pero cambia de mes
    fechas.validar_rango(date(2026, 11, 2), fin_de_mes, 2)  # servicios: sin esa restricción
    fechas.validar_rango(
        date(2026, 9, 30), date(2026, 10, 2), 1
    )  # hacia atrás sí puede ser otro mes


def test_no_puede_ser_anterior_al_ultimo_comprobante() -> None:
    fechas.validar_rango(date(2026, 10, 8), HOY, 2, ultima=date(2026, 10, 8))  # igual: pasa
    with pytest.raises(ValueError, match="anterior a la del último comprobante") as e:
        fechas.validar_rango(date(2026, 10, 7), HOY, 2, ultima=date(2026, 10, 8))
    assert "entre el 08/10/2026 y el 20/10/2026" in str(e.value)


def test_el_vencimiento_no_puede_ser_anterior_a_la_fecha() -> None:
    fechas.validar_vencimiento(HOY, HOY)
    fechas.validar_vencimiento(HOY, None)
    with pytest.raises(ValueError, match="vencimiento de pago"):
        fechas.validar_vencimiento(HOY, HOY - timedelta(days=1))


def test_distancia_a_hoy() -> None:
    assert fechas.distancia_a_hoy(HOY, HOY) == "hoy"
    assert fechas.distancia_a_hoy(HOY - timedelta(days=3), HOY) == "3 días antes de hoy"
    assert fechas.distancia_a_hoy(HOY + timedelta(days=1), HOY) == "1 día después de hoy"


# --- el servicio de emisión --------------------------------------------------------------------


def test_emitir_revalida_la_fecha_contra_el_ultimo_de_arca(comprobante: Comprobante) -> None:
    arca, h = ArcaFalso(), Historial()
    con_fecha = replace(comprobante, fecha=date(2026, 10, 8), vto_pago=date(2026, 10, 12))
    service.emitir(h, arca, perfil="p", ambiente="homo", c=comprobante, clave="a", hoy=HOY)
    with pytest.raises(ValueError, match="anterior a la del último"):
        service.emitir(h, arca, perfil="p", ambiente="homo", c=con_fecha, clave="b", hoy=HOY)
    assert len(arca.autorizados) == 1  # no se le mandó nada a ARCA
    assert len(h.autorizados(comprobante.perfil.cuit, "homo", 2, 11)) == 1
    assert h.sin_resolver(comprobante.perfil.cuit, "homo") == []  # ni quedó un registro colgado


def test_emitir_rechaza_la_fecha_fuera_de_rango_sin_tocar_arca(comprobante: Comprobante) -> None:
    arca = ArcaFalso(sin_conexion=True)  # si consultara a ARCA, fallaría por red
    vieja = replace(comprobante, fecha=date(2026, 9, 1))
    with pytest.raises(ValueError, match="hasta 10 días"):
        service.emitir(Historial(), arca, perfil="p", ambiente="homo", c=vieja, clave="a", hoy=HOY)


def test_sin_hoy_no_se_revisa_la_fecha(comprobante: Comprobante) -> None:
    vieja = replace(comprobante, fecha=date(2026, 9, 1), vto_pago=date(2026, 9, 5))
    arca = ArcaFalso()
    service.emitir(Historial(), arca, perfil="p", ambiente="homo", c=vieja, clave="a")
    assert len(arca.autorizados) == 1


# --- MCP ---------------------------------------------------------------------------------------


def test_sin_fecha_se_usa_hoy_y_no_hay_aclaracion(entorno: Entorno) -> None:
    r = entorno.h.preparar_comprobante(cliente="seba", importe=1000)
    assert "**Fecha de emisión:** 10/10/2026" in r and "distinta de hoy" not in r


def test_fecha_pasada_valida_se_usa_en_arca_pdf_e_historial(entorno: Entorno) -> None:
    r = entorno.h.preparar_comprobante(cliente="seba", importe=1000, fecha_comprobante="07/10/2026")
    assert "**Fecha de emisión:** 07/10/2026" in r
    assert "distinta de hoy (10/10/2026): 3 días antes de hoy" in r
    assert "Vto. de pago:** 11/10/2026" in r  # el vencimiento sale de la fecha elegida, no de hoy
    out = entorno.h.emitir_comprobante(_id(r), True)
    assert "✅" in out
    assert entorno.arca.autorizados[1].fecha == date(2026, 10, 7)  # lo que va en CbteFch
    reg = entorno.h._contexto(None).historial.por_numero("20000000001", "homo", 2, 11, 1)  # type: ignore[union-attr]
    assert reg is not None and reg.fecha == date(2026, 10, 7)
    pdf = Path(re.search(r"`([^`]+\.pdf)`", out).group(1))  # type: ignore[union-attr]
    texto = pdfium.PdfDocument(str(pdf))[0].get_textpage().get_text_range()
    assert "07/10/2026" in texto


def test_el_periodo_por_modo_sale_de_la_fecha_elegida(entorno: Entorno) -> None:
    ctx = entorno.h._contexto(None)
    ctx.clientes.guardar(
        "default",
        replace(ctx.clientes.obtener("default", "seba"), modo_periodo="dia_emision"),
        reemplazar=True,
    )
    r = entorno.h.preparar_comprobante(cliente="seba", importe=1000, fecha_comprobante="07/10/2026")
    assert "07/10/2026 al 07/10/2026" in r


@pytest.mark.parametrize(
    ("concepto", "fecha", "ok"),
    [
        ("servicios", "30/09/2026", True),  # 10 días atrás
        ("servicios", "29/09/2026", False),  # 11
        ("servicios", "20/10/2026", True),  # 10 días adelante
        ("servicios", "21/10/2026", False),
        ("productos", "05/10/2026", True),  # 5 días atrás
        ("productos", "04/10/2026", False),  # 6
        ("productos", "15/10/2026", True),
        ("productos", "16/10/2026", False),
        ("ambos", "29/09/2026", False),  # 3 se comporta como servicios
        ("ambos", "30/09/2026", True),
    ],
)
def test_limites_por_concepto(entorno: Entorno, concepto: str, fecha: str, ok: bool) -> None:
    r = entorno.h.preparar_comprobante(
        cliente="seba", importe=1000, concepto=concepto, fecha_comprobante=fecha
    )
    if ok:
        assert "Borrador B-" in r and "❌" not in r
    else:
        assert "❌" in r and "ARCA permite hasta" in r and "Borrador" not in r


def test_fecha_con_formato_invalido(entorno: Entorno) -> None:
    r = entorno.h.preparar_comprobante(cliente="seba", importe=1000, fecha_comprobante="mañana")
    assert "❌" in r and "DD/MM/AAAA" in r


def test_no_se_acepta_una_fecha_anterior_al_ultimo_comprobante(entorno: Entorno) -> None:
    primero = entorno.h.preparar_comprobante(cliente="seba", importe=1000)  # hoy: 10/10
    entorno.h.emitir_comprobante(_id(primero), True)
    r = entorno.h.preparar_comprobante(cliente="seba", importe=1000, fecha_comprobante="08/10/2026")
    assert "❌" in r and "anterior a la del último comprobante" in r and "10/10/2026" in r
    assert "Borrador" not in r


def test_el_vencimiento_anterior_a_la_fecha_se_rechaza(entorno: Entorno) -> None:
    r = entorno.h.preparar_comprobante(
        cliente="seba", importe=1000, fecha_comprobante="07/10/2026", vto_pago="05/10/2026"
    )
    assert "❌" in r and "vencimiento de pago" in r


def test_emitir_vuelve_a_validar_la_fecha(entorno: Entorno) -> None:
    viejo = _id(
        entorno.h.preparar_comprobante(cliente="seba", importe=1000, fecha_comprobante="07/10/2026")
    )
    nuevo = _id(
        entorno.h.preparar_comprobante(cliente="seba", importe=2000, fecha_comprobante="09/10/2026")
    )
    assert "✅" in entorno.h.emitir_comprobante(nuevo, True)  # sale otro comprobante en el medio
    r = entorno.h.emitir_comprobante(viejo, True)
    assert "❌" in r and "anterior a la del último comprobante" in r
    assert len(entorno.arca.autorizados) == 1


def test_la_de_siempre_con_fecha_corre_periodo_y_vencimiento_desde_ella(entorno: Entorno) -> None:
    primero = entorno.h.preparar_comprobante(
        cliente="seba", importe=1000, fecha_comprobante="01/10/2026"
    )
    entorno.h.emitir_comprobante(_id(primero), True)
    r = entorno.h.preparar_comprobante(
        cliente="seba", repetir_ultima=True, fecha_comprobante="07/10/2026"
    )
    assert "**Fecha de emisión:** 07/10/2026" in r and "Vto. de pago:** 11/10/2026" in r


# --- CLI ---------------------------------------------------------------------------------------

ARGS = ["emitir", "--descripcion", "Servicios de prueba", "--precio", "1500", "--yes"]


def _hace(dias: int) -> str:
    return (date.today() - timedelta(days=dias)).strftime("%d/%m/%Y")


def test_cli_emite_con_fecha_pasada(wsfe_falso: WsfeFalso) -> None:  # noqa: F811
    r = runner.invoke(cli.app, [*ARGS, "--fecha", _hace(3)])
    assert r.exit_code == 0, r.output
    assert "distinta de hoy" in r.output and "3 días antes de hoy" in r.output
    c = wsfe_falso.autorizados[1]
    assert c.fecha == date.today() - timedelta(days=3)
    assert c.vto_pago == c.fecha + timedelta(days=4)


def test_cli_rechaza_la_fecha_fuera_de_rango_y_no_emite(wsfe_falso: WsfeFalso) -> None:  # noqa: F811
    r = runner.invoke(cli.app, [*ARGS, "--fecha", _hace(30)])
    assert r.exit_code == 1 and "ARCA permite hasta 10 días" in r.output
    assert wsfe_falso.autorizados == {}


def test_cli_sin_fecha_es_hoy(wsfe_falso: WsfeFalso) -> None:  # noqa: F811
    r = runner.invoke(cli.app, ARGS)
    assert r.exit_code == 0 and "distinta de hoy" not in r.output
    assert wsfe_falso.autorizados[1].fecha == date.today()


# --- ventana -----------------------------------------------------------------------------------


def test_la_ventana_prepara_con_fecha_y_la_aclara(mundo: Mundo) -> None:  # noqa: F811
    r = _preparar(mundo, fecha="2026-10-09")  # la ventana trabaja con 12/10/2026 como hoy
    assert "09/10/2026" in r.text and "distinta de hoy (12/10/2026): 3 días antes de hoy" in r.text
    assert mundo.arca.autorizados == {}


def test_la_ventana_rechaza_la_fecha_fuera_de_rango(mundo: Mundo) -> None:  # noqa: F811
    r = _preparar(mundo, fecha="2026-09-01")
    assert "ARCA permite hasta 10 días" in r.text and "Borrador" not in r.text


def test_la_ventana_sin_fecha_no_aclara_nada(mundo: Mundo) -> None:  # noqa: F811
    r = _preparar(mundo)
    assert "12/10/2026" in r.text and "distinta de hoy" not in r.text


def test_la_ventana_emite_con_la_fecha_elegida(mundo: Mundo) -> None:  # noqa: F811
    from tests.test_app import _borrador

    b = _borrador(_preparar(mundo, fecha="2026-10-09").text)
    mundo.c.post("/nueva/emitir", data={"borrador_id": b})
    assert mundo.arca.autorizados[1].fecha == date(2026, 10, 9)
