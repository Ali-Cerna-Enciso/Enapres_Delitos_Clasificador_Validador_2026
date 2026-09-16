#!/usr/bin/env python3
# © Ali Cerna Enciso
"""Prepara el Excel: filtra P400A_C=99, marca PERSONAL_NUEVO, filtra por personal/codigo y analista."""

import sys
import os
from numbers import Integral, Real
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell

project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

try:
    from src.utils import get_project_logger
    logger = get_project_logger(__name__)
except Exception:
    logger = None

from src.config.config_manager import config
from src.utils.analyst_assignments import (
    NOMBRE_ODEI_COLUMN,
    get_odeis_for_analyst,
    is_all_analysts,
    validate_analyst_name,
    validate_analyst_name_sobremuestra,
    get_supported_analysts_sobremuestra,
)

def log_msg(msg, level="info"):
    if logger:
        getattr(logger, level)(msg)
    else:
        print(msg)


def _normalize_excel_text_value(value):
    """Normaliza valores para escribirlos como texto sin perder precisión."""
    if pd.isna(value):
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, Integral):
        return str(int(value))
    if isinstance(value, Real):
        numeric_value = float(value)
        if numeric_value.is_integer():
            return str(int(numeric_value))
        return format(numeric_value, '.15g')
    return str(value)


def _write_excel_preserving_text(df: pd.DataFrame, output_path: Path) -> None:
    """Escribe el Excel forzando texto para evitar científica/pérdida de ceros."""
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(title="Sheet1")

    header_row = []
    for column_name in df.columns:
        cell = WriteOnlyCell(sheet, value=column_name)
        cell.number_format = '@'
        header_row.append(cell)
    sheet.append(header_row)

    for row_values in df.itertuples(index=False, name=None):
        excel_row = []
        for value in row_values:
            cell = WriteOnlyCell(sheet, value=_normalize_excel_text_value(value))
            cell.number_format = '@'
            excel_row.append(cell)
        sheet.append(excel_row)

    workbook.save(output_path)


# ============================================================================
# DICCIONARIO PERSONAL: DNI → 0 (veterano) o 1 (nuevo)
# ============================================================================
import json

from src.utils.schema_validator import (
    validate_prepared_dataframe,
    print_schema_report,
    SchemaValidationError,
)

def _load_reglas_personal():
    reglas_path = project_root / "docs" / "business_rules" / "reglas_personal.json"
    if not reglas_path.exists():
        raise FileNotFoundError(f"No se encontró el archivo de reglas de personal en: {reglas_path}")
    
    with open(reglas_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
        
    diccionario = {}
    for dni in data.get("veteranos_0", []):
        diccionario[str(dni)] = 0
    for dni in data.get("nuevos_1", []):
        diccionario[str(dni)] = 1
        
    p424_ids = set(data.get("veterano_p424_ids", []))
    
    return diccionario, p424_ids

DICCIONARIO_PERSONAL, VETERANO_P424_IDS = _load_reglas_personal()

# Texto estándar del reporte
REPORTE_TEXT = (
    "Obs_400A_001: Verificar ID=9,10,11,12,14,19,20,21,22,23,26,27 y 28, "
    "debe registrar observaciones [OBS_400A]"
)

ROW_ORDER_COLUMN = 'ORDEN_FILA_IA'


def prepare_excel(input_excel_path: str, output_prepared_path: str) -> dict:
    """
    Prepara el Excel aplicando los filtros y creando las columnas nuevas.

    Args:
        input_excel_path: Ruta al Excel original (data/raw/...)
        output_prepared_path: Ruta de salida del Excel preparado

    Returns:
        dict con estadísticas del proceso
    """
    input_path = Path(input_excel_path)
    output_path = Path(output_prepared_path)

    if not input_path.exists():
        raise FileNotFoundError(f"Excel de entrada no encontrado: {input_path}")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*60}")
    print(f"📋 PREPARACIÓN DE EXCEL — Filtros y columnas nuevas")
    print(f"{'='*60}")
    print(f"📂 Entrada: {input_path.name}")
    print(f"📂 Salida:  {output_path.name}")
    print(f"{'='*60}\n")

    unknown_dnis = []
    invalid_dni_count = 0

    proc_cfg = config.get_processing_config()
    code_col = proc_cfg.get('code_column', 'P424_ID')
    crime_ind_col = proc_cfg.get('crime_indicator_column', 'P424')
    crime_ind_val = proc_cfg.get('crime_indicator_value', 1)

    # Leer Excel original — dtype=str preserva ceros iniciales (ej. CONGLOMERADO "001234")
    df = pd.read_excel(input_path, dtype=str)
    total_original = len(df)
    log_msg(f"Registros originales: {total_original:,}")

    # ── Paso 1: Filtro P400A_C ≠ 99 ──────────────────────────────────────
    if 'P400A_C' in df.columns:
        df['P400A_C'] = pd.to_numeric(df['P400A_C'], errors='coerce')
        df = df[df['P400A_C'] != 99].copy()
        after_p400a = len(df)
        removed_p400a = total_original - after_p400a
        print(f"   Paso 1 — Filtro P400A_C ≠ 99:")
        print(f"      Eliminados: {removed_p400a:,}  |  Restantes: {after_p400a:,}")
    else:
        after_p400a = total_original
        print(f"   Paso 1 — Columna P400A_C no encontrada, omitido")

    # ── Paso 2: Crear columna PERSONAL_NUEVO ─────────────────────────────
    if 'C15_1A' in df.columns:
        # Normalizar DNI preservando faltantes para no inventar "00000000".
        dni_numeric = pd.to_numeric(df['C15_1A'], errors='coerce')
        df['_dni_str'] = dni_numeric.apply(
            lambda value: str(int(value)).zfill(8) if pd.notna(value) else ''
        )

        personal_lookup = df['_dni_str'].map(DICCIONARIO_PERSONAL)
        unknown_mask = personal_lookup.isna() & df['_dni_str'].ne('')
        invalid_dni_count = int(df['_dni_str'].eq('').sum())
        unknown_dnis = sorted(df.loc[unknown_mask, '_dni_str'].unique().tolist())

        # Regla operativa: DNI no mapeado se trata como personal nuevo.
        df['PERSONAL_NUEVO'] = personal_lookup.fillna(1).astype(int)
        df = df.drop(columns=['_dni_str'])

        n_veteranos = (df['PERSONAL_NUEVO'] == 0).sum()
        n_nuevos = (df['PERSONAL_NUEVO'] == 1).sum()
        print(f"   Paso 2 — PERSONAL_NUEVO creado:")
        print(f"      Veteranos (0): {n_veteranos:,}  |  Nuevos (1): {n_nuevos:,}")
        if unknown_dnis:
            print(f"      DNI no mapeados tratados como nuevos: {len(unknown_dnis):,}")
        if invalid_dni_count:
            print(f"      DNI vacíos/inválidos tratados como nuevos: {invalid_dni_count:,}")
    else:
        df['PERSONAL_NUEVO'] = 0
        print(f"   Paso 2 — Columna C15_1A no encontrada, PERSONAL_NUEVO = 0 para todos")

    # ── Paso 3: Filtro condicional por tipo de personal ──────────────────
    if code_col in df.columns and crime_ind_col in df.columns:
        df[code_col] = pd.to_numeric(df[code_col], errors='coerce')
        df[crime_ind_col] = pd.to_numeric(df[crime_ind_col], errors='coerce')

        cond_veterano = (
            df[code_col].isin(VETERANO_P424_IDS) &
            (df[crime_ind_col] == crime_ind_val) &
            (df['PERSONAL_NUEVO'] == 0)
        )
        cond_nuevo = (
            df[code_col].between(1, 28) &
            (df[crime_ind_col] == crime_ind_val) &
            (df['PERSONAL_NUEVO'] == 1)
        )
        filtro = cond_veterano | cond_nuevo
        before_filter = len(df)
        df = df[filtro].copy()
        after_filter = len(df)
        removed_filter = before_filter - after_filter

        print(f"   Paso 3 — Filtro condicional (veterano/nuevo + {code_col} + {crime_ind_col}={crime_ind_val}):")
        print(f"      Eliminados: {removed_filter:,}  |  Restantes: {after_filter:,}")
        print(f"      Veteranos que pasan: {cond_veterano.sum():,}")
        print(f"      Nuevos que pasan:    {cond_nuevo.sum():,}")
    else:
        print(f"   Paso 3 — Columnas {code_col}/{crime_ind_col} no encontradas, omitido")

    # ── Paso 3.5: Asegurar existencia de UBIGEO en modo sobremuestra ───────
    analyst_filter_cfg = config.get_analyst_filter_config()
    is_sobremuestra = analyst_filter_cfg.get('sobremuestra', False)
    ubigeo_column = analyst_filter_cfg.get('ubigeo_column', 'UBIGEO')

    if is_sobremuestra:
        if ubigeo_column not in df.columns:
            # Intentar crearlo a partir de CCDD, CCPP, CCDI
            if all(col in df.columns for col in ['CCDD', 'CCPP', 'CCDI']):
                print(f"   Paso 3.5 — Columna '{ubigeo_column}' no encontrada. Creando concatenación CCDD+CCPP+CCDI.")
                # Asegurar que sean strings de 2 caracteres llenos de ceros a la izquierda
                df[ubigeo_column] = (
                    df['CCDD'].fillna('').astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(2) +
                    df['CCPP'].fillna('').astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(2) +
                    df['CCDI'].fillna('').astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(2)
                )
            else:
                raise ValueError(
                    f"MODO SOBREMUESTRA CRÍTICO: La columna '{ubigeo_column}' no existe en la base, "
                    f"y tampoco existen las columnas 'CCDD', 'CCPP' y 'CCDI' para crearla.\n"
                    f"Abortando proceso antes de enviar a la IA para evitar costos innecesarios."
                )
        else:
            print(f"   Paso 3.5 — Columna '{ubigeo_column}' ya existe en la base.")

    # ── Paso 4: Filtro situacional por analista (opcional) ──────────────
    analyst_filter_enabled = analyst_filter_cfg.get('enabled', False)
    selected_analyst = analyst_filter_cfg.get('analyst', 'ALL')
    analyst_filter_applied = False

    if analyst_filter_enabled and not is_all_analysts(selected_analyst):
        # Validar analista según el modo (normal o sobremuestra)
        if is_sobremuestra:
            selected_analyst = validate_analyst_name_sobremuestra(selected_analyst)
            if selected_analyst in {"ALL", "TODOS"}:
                print("   Paso 4 — Modo SOBREMUESTRA: Filtro por analista inactivo (ALL/TODOS)")
            else:
                # En sobremuestra el filtro es por UBIGEO
                from src.utils.analyst_assignments import get_ubigeos_for_analyst
                before_analyst_filter = len(df)
                allowed_ubigeos = {u.strip() for u in get_ubigeos_for_analyst(selected_analyst)}
                df['_ubigeo_norm'] = df[ubigeo_column].fillna('').astype(str).str.strip()
                available_ubigeos = {u for u in df['_ubigeo_norm'].unique().tolist() if u}
                present_ubigeos = sorted(allowed_ubigeos & available_ubigeos)
                missing_ubigeos = sorted(allowed_ubigeos - available_ubigeos)

                filtered_df = df[df['_ubigeo_norm'].isin(allowed_ubigeos)].copy()
                after_analyst_filter = len(filtered_df)

                if after_analyst_filter == 0:
                    available_examples = sorted(list(available_ubigeos))[:15]
                    raise ValueError(
                        f"El filtro por analista '{selected_analyst}' (modo sobremuestra) dejó 0 registros. "
                        f"UBIGEOS esperados: {', '.join(sorted(allowed_ubigeos))}. "
                        f"UBIGEOS encontrados: {', '.join(available_examples) or '(sin valores válidos en UBIGEO)'}"
                    )

                df = filtered_df.drop(columns=['_ubigeo_norm'])
                removed_analyst_filter = before_analyst_filter - after_analyst_filter
                analyst_filter_applied = True

                print(f"   Paso 4 — Filtro situacional SOBREMUESTRA ({selected_analyst}):")
                print(f"      UBIGEOS permitidos: {', '.join(sorted(allowed_ubigeos))}")
                print(f"      UBIGEOS encontrados: {', '.join(present_ubigeos)}")
                if missing_ubigeos:
                    print(f"      UBIGEOS no presentes: {', '.join(missing_ubigeos)}")
                print(f"      Eliminados: {removed_analyst_filter:,}  |  Restantes: {after_analyst_filter:,}")
        else:
            selected_analyst = validate_analyst_name(selected_analyst)

            if NOMBRE_ODEI_COLUMN not in df.columns:
                raise ValueError(
                    f"No se puede aplicar analyst_filter porque falta la columna '{NOMBRE_ODEI_COLUMN}'"
                )

            before_analyst_filter = len(df)
            allowed_odeis = {odei.strip().upper() for odei in get_odeis_for_analyst(selected_analyst)}
            df['_odei_norm'] = df[NOMBRE_ODEI_COLUMN].fillna('').astype(str).str.strip().str.upper()
            available_odeis = {odei for odei in df['_odei_norm'].unique().tolist() if odei}
            present_odeis = sorted(allowed_odeis & available_odeis)
            missing_odeis = sorted(allowed_odeis - available_odeis)

            filtered_df = df[df['_odei_norm'].isin(allowed_odeis)].copy()
            after_analyst_filter = len(filtered_df)

            if after_analyst_filter == 0:
                available_examples = sorted(list(available_odeis))[:15]
                raise ValueError(
                    f"El filtro por analista '{selected_analyst}' dejó 0 registros. "
                    f"ODEIs esperadas: {', '.join(sorted(allowed_odeis))}. "
                    f"ODEIs encontradas en la base: {', '.join(available_examples) or '(sin valores válidos en NOMBRE_ODEI)'}"
                )

            df = filtered_df.drop(columns=['_odei_norm'])

            removed_analyst_filter = before_analyst_filter - after_analyst_filter
            analyst_filter_applied = True

            print(f"   Paso 4 — Filtro situacional por analista ({selected_analyst}):")
            print(f"      ODEIs permitidas: {', '.join(sorted(allowed_odeis))}")
            print(f"      ODEIs encontradas en esta base: {', '.join(present_odeis)}")
            if missing_odeis:
                print(f"      ODEIs no presentes en esta base: {', '.join(missing_odeis)}")
            print(f"      Eliminados: {removed_analyst_filter:,}  |  Restantes: {after_analyst_filter:,}")
    else:
        if is_sobremuestra:
            print("   Paso 4 — Modo SOBREMUESTRA: Filtro por analista inactivo (ALL/TODOS)")
        else:
            print("   Paso 4 — Filtro por analista inactivo (ALL/TODOS)")

    # ── Paso 5: Crear columnas REPORTE y REPORTE_NEW ─────────────────────
    df['REPORTE'] = REPORTE_TEXT
    df['REPORTE_NEW'] = REPORTE_TEXT
    print(f"   Paso 5 — Columnas REPORTE y REPORTE_NEW creadas")

    # ── Paso 6: Crear orden interno de fila para IDs estables ────────────
    df[ROW_ORDER_COLUMN] = pd.RangeIndex(start=1, stop=len(df) + 1, step=1).astype(str)
    print(f"   Paso 6 — {ROW_ORDER_COLUMN} creado para trazabilidad interna")

    # ── Validación de schema pre-guardado ────────────────────────────────
    try:
        schema_report = validate_prepared_dataframe(
            df,
            strict=True,
            analyst_filter_cfg=analyst_filter_cfg,
        )
        print_schema_report(schema_report)
        if schema_report.warnings:
            for w in schema_report.warnings:
                log_msg(str(w), level="warning")
    except SchemaValidationError as exc:
        print_schema_report(exc.report)
        log_msg("Validación de schema falló. Proceso abortado.", level="error")
        raise

    # ── Guardar ──────────────────────────────────────────────────────────
    _write_excel_preserving_text(df, output_path)

    stats = {
        'total_original': total_original,
        'after_p400a_filter': after_p400a,
        'after_all_filters': len(df),
        'removed_total': total_original - len(df),
        'analyst_filter_applied': analyst_filter_applied,
        'analyst_filter': selected_analyst if analyst_filter_applied else 'ALL',
        'unknown_dni_count': len(unknown_dnis),
        'unknown_dnis': unknown_dnis,
        'invalid_dni_count': invalid_dni_count,
    }

    if unknown_dnis:
        unknown_dni_msg = (
            f"DNI no mapeados detectados ({len(unknown_dnis):,}) y tratados como PERSONAL_NUEVO=1: "
            f"{', '.join(unknown_dnis)}"
        )
        print(f"\n   ⚠️  {unknown_dni_msg}")
        log_msg(unknown_dni_msg, level="warning")

    if invalid_dni_count:
        invalid_dni_msg = (
            f"Registros con DNI vacío/inválido tratados como PERSONAL_NUEVO=1: {invalid_dni_count:,}"
        )
        print(f"   ⚠️  {invalid_dni_msg}")
        log_msg(invalid_dni_msg, level="warning")

    print(f"\n   ✅ Excel preparado guardado: {output_path.name}")
    print(f"      {total_original:,} → {len(df):,} registros "
          f"({stats['removed_total']:,} eliminados, "
          f"{(stats['removed_total']/total_original*100):.1f}%)")
    print(f"{'='*60}\n")

    return stats


def main():
    """Ejecución standalone."""
    from src.config.config_manager import config

    dataset_name = config.default_dataset_name
    paths = config.get_dataset_paths(dataset_name)

    input_excel = paths['raw']
    output_prepared = paths['prepared']

    prepare_excel(str(input_excel), str(output_prepared))


if __name__ == "__main__":
    main()
