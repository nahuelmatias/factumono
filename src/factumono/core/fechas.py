"""Fechas: ARCA las manda como AAAAMMDD; en pantalla siempre se muestran como DD/MM/AAAA."""

from datetime import date, datetime, timedelta


def de_arca(texto: str) -> date:
    """'20261020' -> date(2026, 10, 20)."""
    return datetime.strptime(texto.strip(), "%Y%m%d").date()


def a_arca(d: date) -> str:
    return d.strftime("%Y%m%d")


def mostrar(d: date | str | None) -> str:
    """DD/MM/AAAA. Acepta un `date` o un texto AAAAMMDD / AAAA-MM-DD (devuelve '' si no hay)."""
    if d is None or d == "":
        return ""
    if isinstance(d, str):
        d = date.fromisoformat(d) if "-" in d else de_arca(d)
    return d.strftime("%d/%m/%Y")


# --- fecha del comprobante (CbteFch) -----------------------------------------------------------
# Manual WSFEv1 v4.8 (RG 4291), campo CbteFch y validaciones 10016, 10036 y 10152: ARCA acepta una
# fecha de hasta 5 días corridos antes o después de la de envío para productos (concepto 1; hacia
# adelante, sin pasarse del mes de la presentación) y de hasta 10 para servicios y productos y
# servicios (conceptos 2 y 3). Tiene que ser igual o posterior a la del último comprobante
# autorizado del mismo punto de venta y tipo, y el vencimiento de pago no puede ser anterior a ella.

DIAS_PRODUCTOS = 5
DIAS_SERVICIOS = 10


def dias_permitidos(concepto: int) -> int:
    return DIAS_PRODUCTOS if int(concepto) == 1 else DIAS_SERVICIOS


def distancia_a_hoy(fecha: date, hoy: date) -> str:
    """'hoy', '3 días antes de hoy', '1 día después de hoy' (para el preview)."""
    n = (fecha - hoy).days
    if n == 0:
        return "hoy"
    unidad = "día" if abs(n) == 1 else "días"
    return f"{abs(n)} {unidad} {'antes' if n < 0 else 'después'} de hoy"


def validar_rango(fecha: date, hoy: date, concepto: int, ultima: date | None = None) -> None:
    """Rechaza una fecha fuera de lo que ARCA admite, con un mensaje que dice qué sí se puede."""
    n = dias_permitidos(concepto)
    tipo = "productos" if n == DIAS_PRODUCTOS else "servicios"
    minimo, maximo = hoy - timedelta(days=n), hoy + timedelta(days=n)
    if not minimo <= fecha <= maximo:
        raise ValueError(
            f"La fecha {mostrar(fecha)} está a {abs((fecha - hoy).days)} días de hoy "
            f"({mostrar(hoy)}). Para {tipo} ARCA permite hasta {n} días antes o después: "
            f"entre el {mostrar(minimo)} y el {mostrar(maximo)}."
        )
    if n == DIAS_PRODUCTOS and fecha > hoy and (fecha.year, fecha.month) != (hoy.year, hoy.month):
        raise ValueError(
            f"Para productos, una fecha posterior a hoy ({mostrar(hoy)}) tiene que ser del mismo "
            f"mes: ARCA no admite {mostrar(fecha)}. Elegí una fecha hasta el "
            f"{mostrar(min(maximo, _fin_de_mes(hoy)))}."
        )
    if ultima is not None and fecha < ultima:
        desde = max(ultima, minimo)
        raise ValueError(
            f"La fecha {mostrar(fecha)} es anterior a la del último comprobante autorizado en "
            f"este punto de venta ({mostrar(ultima)}), y ARCA no lo admite. "
            f"Elegí una fecha entre el {mostrar(desde)} y el {mostrar(maximo)}."
        )


def _fin_de_mes(d: date) -> date:
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def validar_vencimiento(fecha: date, vto_pago: date | None) -> None:
    if vto_pago is not None and vto_pago < fecha:
        raise ValueError(
            f"El vencimiento de pago ({mostrar(vto_pago)}) no puede ser anterior a la fecha del "
            f"comprobante ({mostrar(fecha)})."
        )
