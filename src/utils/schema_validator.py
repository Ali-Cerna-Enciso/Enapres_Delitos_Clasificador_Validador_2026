#!/usr/bin/env python3
# © Ali Cerna Enciso
"""Validacion de schema pre-API."""

from __future__ import annotations

import pandas as pd
from dataclasses import dataclass, field
from typing import Dict, List, Optional


# ---------------------------------------------------------------------------
# Tipos de resultado
# ---------------------------------------------------------------------------

@dataclass
class ValidationIssue:
    """Problema detectado en la validacion."""
    level: str          # 'error' | 'warning'
    rule: str           # nombre corto de la regla
    message: str        # descripción legible

    def __str__(self) -> str:
        icon = "❌" if self.level == "error" else "⚠️ "
        return f"  {icon} [{self.rule}] {self.message}"


@dataclass
class SchemaReport:
    """Resultado de la validacion."""
    issues: List[ValidationIssue] = field(default_factory=list)

    @property
    def errors(self) -> List[ValidationIssue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> List[ValidationIssue]:
        return [i for i in self.issues if i.level == "warning"]

    @property
    def is_valid(self) -> bool:
        """True si no hay errores."""
        return len(self.errors) == 0

    def __str__(self) -> str:
        lines = [
            f"Schema validation: {'✅ OK' if self.is_valid else '❌ FAILED'}",
            f"  Errores:   {len(self.errors)}",
            f"  Warnings:  {len(self.warnings)}",
        ]
        for issue in self.issues:
            lines.append(str(issue))
        return "\n".join(lines)


class SchemaValidationError(ValueError):
    """Se lanza cuando la validación de schema detecta errores bloqueantes."""

    def __init__(self, report: SchemaReport) -> None:
        self.report = report
        super().__init__(str(report))


# ---------------------------------------------------------------------------
# Reglas de validación
# ---------------------------------------------------------------------------

# Columnas base que DEBEN existir en el Excel preparado (output de 1a_excel_preparer)
BASE_REQUIRED_COLUMNS: List[str] = [
    "C15_1A",        # DNI del entrevistador
    "P400A_C",       # Código del módulo
    "P424_ID",       # ID del tipo de personal
    "P424",          # Indicador de actividad
    "PERSONAL_NUEVO",# Flag nuevo/veterano (creado por preparer)
    "REPORTE",       # Texto de reporte (creado por preparer)
    "REPORTE_NEW",   # Texto de reporte nuevo (creado por preparer)
    "ORDEN_FILA_IA", # ID de orden para trazabilidad (creado por preparer)
]

# Alias retrocompatible
REQUIRED_COLUMNS = BASE_REQUIRED_COLUMNS

_GEO_COMPONENT_COLUMNS = ("CCDD", "CCPP", "CCDI")

# Columnas numéricas que deben estar en rangos esperados
RANGE_RULES: dict[str, tuple[float, float]] = {
    "PERSONAL_NUEVO": (0, 1),   # solo 0 o 1
    "P424": (1, 2),             # 1=delito, 2=no delito (ENAPRES)
}


def _is_analyst_filter_active(analyst_filter_cfg: Optional[Dict]) -> bool:
    if not analyst_filter_cfg:
        return False
    if not analyst_filter_cfg.get("enabled", False):
        return False
    analyst = str(analyst_filter_cfg.get("analyst", "ALL")).strip().upper()
    return analyst not in {"ALL", "TODOS"}


def _build_required_columns(analyst_filter_cfg: Optional[Dict]) -> List[str]:
    """Arma la lista de columnas requeridas según filtro situacional."""
    columns = list(BASE_REQUIRED_COLUMNS)
    if not _is_analyst_filter_active(analyst_filter_cfg):
        return columns

    if analyst_filter_cfg.get("sobremuestra", False):
        ubigeo_col = str(analyst_filter_cfg.get("ubigeo_column", "UBIGEO"))
        if ubigeo_col not in columns:
            columns.append(ubigeo_col)
    else:
        if "NOMBRE_ODEI" not in columns:
            columns.append("NOMBRE_ODEI")

    return columns


def _resolve_missing_columns(df: pd.DataFrame, required_columns: List[str],
                             analyst_filter_cfg: Optional[Dict]) -> List[str]:
    """Detecta columnas faltantes; en sobremuestra acepta CCDD+CCPP+CCDI si falta UBIGEO."""
    missing = [col for col in required_columns if col not in df.columns]

    if (
        analyst_filter_cfg
        and analyst_filter_cfg.get("sobremuestra", False)
        and _is_analyst_filter_active(analyst_filter_cfg)
    ):
        ubigeo_col = str(analyst_filter_cfg.get("ubigeo_column", "UBIGEO"))
        if ubigeo_col in missing and all(col in df.columns for col in _GEO_COMPONENT_COLUMNS):
            missing = [col for col in missing if col != ubigeo_col]

    return missing

# Columnas que no deben tener valores nulos (post-preparer)
NOT_NULL_COLUMNS: List[str] = [
    "PERSONAL_NUEVO",
    "REPORTE",
    "REPORTE_NEW",
    "ORDEN_FILA_IA",
]


def validate_prepared_dataframe(
    df: pd.DataFrame,
    strict: bool = True,
    analyst_filter_cfg: Optional[Dict] = None,
) -> SchemaReport:
    """Valida el DataFrame preparado. Lanza SchemaValidationError si strict y hay errores."""
    report = SchemaReport()
    required_columns = _build_required_columns(analyst_filter_cfg)

    # --- Regla 1: Columnas requeridas ---
    missing_cols = _resolve_missing_columns(df, required_columns, analyst_filter_cfg)
    for col in missing_cols:
        report.issues.append(ValidationIssue(
            level="error",
            rule="required_column",
            message=f"Columna requerida '{col}' no encontrada en el DataFrame.",
        ))

    # --- Regla 2: DataFrame no vacío ---
    if len(df) == 0:
        report.issues.append(ValidationIssue(
            level="error",
            rule="non_empty",
            message="El DataFrame está vacío después del filtrado. "
                    "Revise los criterios de filtro (P400A_C, P424, P424_ID).",
        ))
        # Sin filas no tiene sentido continuar
        if strict and not report.is_valid:
            raise SchemaValidationError(report)
        return report

    # --- Regla 3: No nulos en columnas críticas ---
    for col in NOT_NULL_COLUMNS:
        if col not in df.columns:
            continue  # ya reportado en regla 1
        null_count = int(df[col].isna().sum())
        if null_count > 0:
            report.issues.append(ValidationIssue(
                level="error",
                rule="not_null",
                message=f"Columna '{col}' tiene {null_count:,} valores nulos "
                        f"({null_count / len(df) * 100:.1f}%).",
            ))

    # --- Regla 4: Rangos numéricos ---
    for col, (min_val, max_val) in RANGE_RULES.items():
        if col not in df.columns:
            continue
        try:
            numeric_series = pd.to_numeric(df[col], errors="coerce")
            out_of_range = int(
                ((numeric_series < min_val) | (numeric_series > max_val)).sum()
            )
            if out_of_range > 0:
                bad_vals = sorted(df.loc[
                    (numeric_series < min_val) | (numeric_series > max_val), col
                ].unique().tolist())[:5]
                report.issues.append(ValidationIssue(
                    level="error",
                    rule="value_range",
                    message=(
                        f"Columna '{col}' tiene {out_of_range:,} valores fuera de "
                        f"[{min_val}, {max_val}]. Ejemplos: {bad_vals}"
                    ),
                ))
        except Exception:
            report.issues.append(ValidationIssue(
                level="warning",
                rule="value_range",
                message=f"No se pudo validar el rango numérico de '{col}'.",
            ))

    # --- Regla 5: Unicidad de ORDEN_FILA_IA ---
    orden_col = "ORDEN_FILA_IA"
    if orden_col in df.columns:
        dup_count = int(df[orden_col].duplicated().sum())
        if dup_count > 0:
            report.issues.append(ValidationIssue(
                level="error",
                rule="unique_id",
                message=f"'{orden_col}' tiene {dup_count:,} valores duplicados. "
                        "Los IDs de trazabilidad deben ser únicos.",
            ))

    # --- Warning: filas muy pocas ---
    if len(df) < 10:
        report.issues.append(ValidationIssue(
            level="warning",
            rule="min_rows",
            message=f"Solo {len(df)} filas pasaron el filtrado. "
                    "¿Es correcto el archivo de entrada?",
        ))

    if strict and not report.is_valid:
        raise SchemaValidationError(report)

    return report


def print_schema_report(report: SchemaReport) -> None:
    """Imprime el reporte en consola."""
    print(f"\n{'='*60}")
    print("🔍 VALIDACIÓN DE SCHEMA PRE-PIPELINE")
    print(f"{'='*60}")
    print(str(report))
    print(f"{'='*60}\n")
