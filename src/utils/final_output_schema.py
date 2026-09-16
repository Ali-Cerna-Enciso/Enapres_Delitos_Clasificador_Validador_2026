"""Helpers compartidos para validar el esquema final de salida."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

try:
    import yaml
except ImportError:
    # Fallback si no está instalado (solo ocurre en modos aislados/verificación)
    yaml = None


SCHEMA_CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'final_output_schema.yaml'


def _load_schema_config() -> dict:
    """Lee final_output_schema.yaml y exige sus claves obligatorias."""
    if not SCHEMA_CONFIG_PATH.exists():
        raise FileNotFoundError(
            f'No se encontró configuración de esquema final: {SCHEMA_CONFIG_PATH}'
        )

    if yaml is None:
        raise ImportError("PyYAML no está instalado. Ejecute 'pip install pyyaml'.")

    with SCHEMA_CONFIG_PATH.open('r', encoding='utf-8') as config_file:
        config_data = yaml.safe_load(config_file) or {}

    required_keys = ['final_column_order', 'ai_columns', 'variant_aliases', 'standard_only_optional_columns']
    missing_keys = [key for key in required_keys if key not in config_data]
    if missing_keys:
        raise KeyError(
            'Configuración incompleta en final_output_schema.yaml. '
            f'Faltan claves: {missing_keys}'
        )

    config_data.setdefault('globally_optional_columns', [])

    return config_data


def get_schema_config_path() -> Path:
    """Ruta a final_output_schema.yaml."""
    return SCHEMA_CONFIG_PATH


_SCHEMA_CONFIG = _load_schema_config()
FINAL_COLUMN_ORDER = list(_SCHEMA_CONFIG['final_column_order'])
AI_COLUMNS = list(_SCHEMA_CONFIG['ai_columns'])

SCHEMA_STANDARD = 'estandar'
SCHEMA_OVERSAMPLE = 'sobremuestra'
SCHEMA_MIXED = 'mixto'
SCHEMA_UNKNOWN = 'indeterminado'

SCHEMA_COLUMN_ALIASES = {
    row['standard']: row['oversample']
    for row in _SCHEMA_CONFIG['variant_aliases']
}

STANDARD_ONLY_OPTIONAL_COLUMNS = set(_SCHEMA_CONFIG['standard_only_optional_columns'])
GLOBALLY_OPTIONAL_COLUMNS = set(_SCHEMA_CONFIG['globally_optional_columns'])

SCHEMA_STATUS_LABELS = {
    SCHEMA_STANDARD: 'estandar limpio',
    SCHEMA_OVERSAMPLE: 'sobremuestra limpio',
    SCHEMA_MIXED: 'cruce entre estandar y sobremuestra',
    SCHEMA_UNKNOWN: 'sin columnas variantes suficientes para inferir esquema',
}


def resolve_variant_schema(available_columns: Iterable[str]) -> dict:
    """Detecta variante estandar/sobremuestra y resuelve el orden final de columnas."""
    available_columns = list(available_columns)
    available_set = set(available_columns)

    standard_only = []
    oversample_only = []
    duplicated = []
    missing_pairs = []

    for standard_col, oversample_col in SCHEMA_COLUMN_ALIASES.items():
        has_standard = standard_col in available_set
        has_oversample = oversample_col in available_set

        if has_standard and has_oversample:
            duplicated.append((standard_col, oversample_col))
        elif has_standard:
            standard_only.append(standard_col)
        elif has_oversample:
            oversample_only.append(oversample_col)
        else:
            missing_pairs.append((standard_col, oversample_col))

    if standard_only and not oversample_only and not duplicated:
        schema_status = SCHEMA_STANDARD
    elif oversample_only and not standard_only and not duplicated:
        schema_status = SCHEMA_OVERSAMPLE
    elif standard_only or oversample_only or duplicated:
        if standard_only and not oversample_only:
            schema_status = SCHEMA_STANDARD
        elif oversample_only and not standard_only:
            schema_status = SCHEMA_OVERSAMPLE
        else:
            schema_status = SCHEMA_MIXED
    else:
        schema_status = SCHEMA_UNKNOWN

    if schema_status == SCHEMA_STANDARD:
        preferred_schema = SCHEMA_STANDARD
    elif schema_status == SCHEMA_OVERSAMPLE:
        preferred_schema = SCHEMA_OVERSAMPLE
    elif len(oversample_only) > len(standard_only):
        preferred_schema = SCHEMA_OVERSAMPLE
    else:
        preferred_schema = SCHEMA_STANDARD

    resolved_order = []
    selected_standard = []
    selected_oversample = []
    missing_plain = []
    missing_standard_only = []
    unresolved_aliases = []
    expected_required_columns = []
    expected_optional_columns = []
    missing_required_columns = []

    _resolved_seen: set[str] = set()

    for column_name in FINAL_COLUMN_ORDER:
        alias_column = SCHEMA_COLUMN_ALIASES.get(column_name)
        if alias_column is None:
            if column_name in available_set and column_name not in _resolved_seen:
                resolved_order.append(column_name)
                _resolved_seen.add(column_name)

            if column_name in GLOBALLY_OPTIONAL_COLUMNS:
                expected_optional_columns.append(column_name)
                continue

            if column_name in STANDARD_ONLY_OPTIONAL_COLUMNS and preferred_schema == SCHEMA_OVERSAMPLE:
                expected_optional_columns.append(column_name)
                if column_name not in available_set:
                    missing_standard_only.append(column_name)
                continue

            expected_required_columns.append(column_name)
            if column_name not in available_set:
                missing_plain.append(column_name)
                missing_required_columns.append(column_name)
            continue

        expected_column = alias_column if preferred_schema == SCHEMA_OVERSAMPLE else column_name
        expected_required_columns.append(expected_column)

        has_standard = column_name in available_set
        has_oversample = alias_column in available_set

        if has_standard and not has_oversample:
            if column_name not in _resolved_seen:
                resolved_order.append(column_name)
                _resolved_seen.add(column_name)
            selected_standard.append(column_name)
        elif has_oversample and not has_standard:
            if alias_column not in _resolved_seen:
                resolved_order.append(alias_column)
                _resolved_seen.add(alias_column)
            selected_oversample.append(alias_column)
        elif has_standard and has_oversample:
            chosen_column = alias_column if preferred_schema == SCHEMA_OVERSAMPLE else column_name
            if chosen_column not in _resolved_seen:
                resolved_order.append(chosen_column)
                _resolved_seen.add(chosen_column)
            if chosen_column == column_name:
                selected_standard.append(column_name)
            else:
                selected_oversample.append(alias_column)
        else:
            unresolved_aliases.append(f'{column_name} | {alias_column}')
            missing_required_columns.append(f'{column_name} | {alias_column}')

    missing_ai_columns = [column for column in AI_COLUMNS if column not in available_set]
    present_ai_columns = [column for column in AI_COLUMNS if column in available_set]
    expected_output_columns = expected_required_columns + AI_COLUMNS
    resolved_output_columns = resolved_order + present_ai_columns

    summary_line = SCHEMA_STATUS_LABELS[schema_status]
    if schema_status == SCHEMA_MIXED:
        summary_line = f'{summary_line} | prioridad de resolucion: {preferred_schema}'

    return {
        'schema_status': schema_status,
        'preferred_schema': preferred_schema,
        'summary_line': summary_line,
        'selected_standard': selected_standard,
        'selected_oversample': selected_oversample,
        'duplicated': duplicated,
        'missing_pairs': missing_pairs,
        'missing_plain': missing_plain,
        'missing_standard_only': missing_standard_only,
        'unresolved_aliases': unresolved_aliases,
        'resolved_order': resolved_order,
        'expected_required_columns': expected_required_columns,
        'expected_optional_columns': expected_optional_columns,
        'missing_required_columns': missing_required_columns,
        'missing_ai_columns': missing_ai_columns,
        'present_ai_columns': present_ai_columns,
        'expected_output_columns': expected_output_columns,
        'resolved_output_columns': resolved_output_columns,
        'required_column_count': len(expected_output_columns),
        'present_required_column_count': len(expected_output_columns) - len(missing_required_columns) - len(missing_ai_columns),
        'is_output_complete': not missing_required_columns and not missing_ai_columns,
    }


def print_variant_schema_report(report: dict, emit=print, indent: str = '   ') -> None:
    """Imprime el reporte de esquema variante."""
    emit(f"{indent}🧭 Esquema de columnas variantes: {report['summary_line']}")

    if report['selected_standard']:
        emit(
            f"{indent}   - Nombres estandar usados: "
            + ", ".join(report['selected_standard'])
        )

    if report['selected_oversample']:
        emit(
            f"{indent}   - Nombres sobremuestra usados: "
            + ", ".join(report['selected_oversample'])
        )

    if report['duplicated']:
        duplicated_labels = [f'{standard} | {oversample}' for standard, oversample in report['duplicated']]
        emit(
            f"{indent}   - Ambos formatos coexistieron en: "
            + ", ".join(duplicated_labels)
            + f" | prioridad aplicada: {report['preferred_schema']}"
        )

    if report['missing_standard_only']:
        emit(
            f"{indent}   - Columnas exclusivas del esquema estandar ausentes: "
            + ", ".join(report['missing_standard_only'])
        )

    if report['unresolved_aliases']:
        emit(
            f"{indent}   - Variantes no encontradas ni en estandar ni en sobremuestra: "
            + ", ".join(report['unresolved_aliases'])
        )