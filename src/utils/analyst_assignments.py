"""Asignación centralizada de analistas a ODEIs (modo normal) y UBIGEOS (modo sobremuestra)."""

from __future__ import annotations
import json
from pathlib import Path

project_root = Path(__file__).resolve().parents[2]

def _load_json_dict(filename: str) -> dict:
    filepath = project_root / "docs" / "business_rules" / filename
    if not filepath.exists():
        print(f"⚠️  Advertencia: No se encontró {filepath}")
        return {}
    with open(filepath, 'r', encoding='utf-8') as f:
        return json.load(f)

ANALYST_ODEIS: dict[str, list[str]] = _load_json_dict("asignacion_odei.json")

# Asignación de UBIGEOS para modo SOBREMUESTRA
SOBREMUESTRA_UBIGEOS: dict[str, list[str]] = _load_json_dict("asignacion_ubigeo_sobremuestra.json")

# Analistas válidos en modo sobremuestra
SOBREMUESTRA_ANALYSTS = list(SOBREMUESTRA_UBIGEOS.keys())

ALL_ANALYSTS_TOKENS = {"ALL", "TODOS"}
NOMBRE_ODEI_COLUMN = "NOMBRE_ODEI"
UBIGEO_COLUMN = "UBIGEO"


def normalize_analyst_name(analyst_name: str | None) -> str:
    normalized = (analyst_name or "ALL").strip().upper()
    return normalized or "ALL"


def is_all_analysts(analyst_name: str | None) -> bool:
    return normalize_analyst_name(analyst_name) in ALL_ANALYSTS_TOKENS


def get_supported_analysts() -> list[str]:
    return sorted(ANALYST_ODEIS)


def validate_analyst_name(analyst_name: str | None) -> str:
    normalized = normalize_analyst_name(analyst_name)
    if normalized in ALL_ANALYSTS_TOKENS:
        return "ALL"
    if normalized not in ANALYST_ODEIS:
        valid_analysts = ", ".join(get_supported_analysts())
        raise ValueError(
            f"analyst_filter.analyst='{normalized}' no es válido. "
            f"Opciones: ALL, TODOS, {valid_analysts}"
        )
    return normalized


def get_odeis_for_analyst(analyst_name: str | None) -> list[str]:
    normalized = validate_analyst_name(analyst_name)
    if normalized == "ALL":
        return []
    return list(ANALYST_ODEIS[normalized])


def validate_analyst_name_sobremuestra(analyst_name: str | None) -> str:
    """Valida el nombre del analista en modo sobremuestra."""
    normalized = (analyst_name or "ALL").strip().upper() or "ALL"
    if normalized in ALL_ANALYSTS_TOKENS:
        return normalized
    if normalized not in SOBREMUESTRA_UBIGEOS:
        valid = ", ".join(sorted(SOBREMUESTRA_UBIGEOS.keys()))
        raise ValueError(
            f"El analista '{analyst_name}' no es válido en MODO SOBREMUESTRA.\n"
            f"   Solo se permiten: ALL, TODOS, {valid}\n"
            f"   Por favor, cambia el campo 'analyst' en tu config.yaml o desactiva la sobremuestra."
        )
    return normalized


def get_supported_analysts_sobremuestra() -> list[str]:
    """Retorna los analistas soportados en modo sobremuestra."""
    return sorted(SOBREMUESTRA_UBIGEOS.keys())


def get_ubigeos_for_analyst(analyst_name: str | None) -> list[str]:
    """Retorna los UBIGEOS asignados a un analista en modo sobremuestra."""
    normalized = validate_analyst_name_sobremuestra(analyst_name)
    if normalized in ALL_ANALYSTS_TOKENS:
        return []
    return list(SOBREMUESTRA_UBIGEOS[normalized])