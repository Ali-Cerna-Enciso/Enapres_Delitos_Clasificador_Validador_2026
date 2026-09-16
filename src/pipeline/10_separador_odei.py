#!/usr/bin/env python3
# © Ali Cerna Enciso
"""Separa el validado por analista (NOMBRE_ODEI/UBIGEO) en carpeta de entrega."""

import sys
import shutil
from datetime import datetime
from numbers import Integral, Real
from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import PatternFill

project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

try:
    from src.config.config_manager import config
except Exception:
    config = None

from src.utils.final_output_schema import (
    print_variant_schema_report,
    resolve_variant_schema,
)
from src.utils.analyst_assignments import (
    ANALYST_ODEIS,
    NOMBRE_ODEI_COLUMN,
    SOBREMUESTRA_UBIGEOS,
    UBIGEO_COLUMN,
    is_all_analysts,
    validate_analyst_name,
    validate_analyst_name_sobremuestra,
)

try:
    from src.utils import get_project_logger
    logger = get_project_logger(__name__)
except Exception:
    logger = None


def log_msg(msg, level="info"):
    if logger:
        getattr(logger, level)(msg)
    else:
        print(msg)


OUTPUT_EXCEL_NAME = "Obs_400A_001.xlsx"
NOMBRE_ODEI_COL = NOMBRE_ODEI_COLUMN


def _is_excel_precision_sensitive(value) -> bool:
    if pd.isna(value):
        return False

    if isinstance(value, str):
        stripped = value.strip()
        return stripped.isdigit() and len(stripped.lstrip("0") or "0") > 15

    if isinstance(value, Integral):
        return len(str(abs(int(value)))) > 15

    if isinstance(value, Real):
        numeric_value = float(value)
        if numeric_value.is_integer():
            return len(str(abs(int(numeric_value)))) > 15

    return False


def _normalize_text_excel_value(value):
    if pd.isna(value):
        return None
    if isinstance(value, Integral):
        return str(int(value))
    if isinstance(value, Real):
        numeric_value = float(value)
        if numeric_value.is_integer():
            return str(int(numeric_value))
        return format(numeric_value, '.15g')
    return str(value)


def _normalize_excel_scalar(value):
    if pd.isna(value):
        return None
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        return float(value)
    return value


def _write_excel_preserving_selected_text(df: pd.DataFrame, output_path: Path) -> None:
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(title='Sheet1')

    text_columns = set()
    for column_name in df.columns:
        series = df[column_name]
        if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
            text_columns.add(column_name)
            continue

        if any(_is_excel_precision_sensitive(value) for value in series):
            text_columns.add(column_name)

    header_row = []
    for column_name in df.columns:
        cell = WriteOnlyCell(sheet, value=column_name)
        cell.number_format = '@'
        header_row.append(cell)
    sheet.append(header_row)

    for row_values in df.itertuples(index=False, name=None):
        excel_row = []
        for column_name, value in zip(df.columns, row_values):
            if column_name in text_columns:
                cell_value = _normalize_text_excel_value(value)
            else:
                cell_value = _normalize_excel_scalar(value)

            cell = WriteOnlyCell(sheet, value=cell_value)
            if column_name in text_columns:
                cell.number_format = '@'
            excel_row.append(cell)
        sheet.append(excel_row)

    workbook.save(output_path)


def _read_excel_header(excel_path: Path) -> list[str]:
    workbook = load_workbook(str(excel_path), read_only=True)
    worksheet = workbook.active
    header_row = next(worksheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
    workbook.close()
    return [str(value) for value in header_row if value is not None]


def _print_separation_output_report(
    report: dict,
    scope_label: str,
    show_missing_details: bool = True,
) -> None:
    status_icon = "✅" if report['is_output_complete'] else "⚠️ "
    print(
        f"{status_icon} {scope_label}: "
        f"{report['present_required_column_count']}/{report['required_column_count']} "
        f"columnas requeridas presentes"
    )

    if show_missing_details and report['missing_required_columns']:
        print(
            "      - Columnas lógicas faltantes: "
            + ", ".join(report['missing_required_columns'])
        )

    if show_missing_details and report['missing_ai_columns']:
        print(
            "      - Columnas IA faltantes: "
            + ", ".join(report['missing_ai_columns'])
        )

    if show_missing_details and report['missing_standard_only']:
        print(
            "      - Columnas opcionales ausentes para sobremuestra: "
            + ", ".join(report['missing_standard_only'])
        )


def _validate_written_header(output_path: Path, source_columns: list[str]) -> dict:
    written_header = _read_excel_header(output_path)
    written_report = resolve_variant_schema(written_header)

    return {
        'written_header': written_header,
        'header_matches_source': written_header == source_columns,
        'missing_from_written_header': [column for column in source_columns if column not in written_header],
        'extra_in_written_header': [column for column in written_header if column not in source_columns],
        'report': written_report,
    }


def _find_validado_excel(results_dir: Path, dataset_name: str) -> Path:
    """
    Encuentra el Excel validado más reciente en el directorio de resultados.
    Prioriza validado_{dataset_name}.xlsx; si hay varios con sufijo numérico
    elige el de mayor número.
    """
    # Buscar todos los archivos validado_* en el directorio
    candidates = sorted(results_dir.glob(f"validado_{dataset_name}*.xlsx"))
    if not candidates:
        # Buscar con cualquier nombre que empiece por "validado_"
        candidates = sorted(results_dir.glob("validado_*.xlsx"))
    if not candidates:
        raise FileNotFoundError(
            f"No se encontró ningún archivo 'validado_' en: {results_dir}"
        )
    # El último en orden alfabético tiene el sufijo más alto (_1, _2…) o es el único
    return candidates[-1]


def _build_output_folder(base_results: Path, dataset_name: str) -> Path:
    """
    Construye la ruta de la carpeta de entrega con timestamp.
    Formato: {dataset}_{d}{mm}{yyyy}_{HH}{MM}
    Si ya existe, agrega _1, _2 ... hasta encontrar disponible.
    """
    now = datetime.now()
    timestamp = f"{now.day}{now.month:02d}{now.year}_{now.hour:02d}{now.minute:02d}"
    folder_name = f"{dataset_name}_{timestamp}"
    base_path = base_results / folder_name

    if not base_path.exists():
        return base_path

    # Evitar colisión si se ejecuta dos veces en el mismo minuto
    counter = 1
    while True:
        candidate = base_results / f"{folder_name}_{counter}"
        if not candidate.exists():
            return candidate
        counter += 1


def separate_by_odei(validado_path: Path, output_folder: Path, filtered_analyst: str | None = None) -> dict:
    """
    Lee el Excel validado y genera un archivo por analista dentro de output_folder.

    Args:
        validado_path: Ruta al validado_{dataset}.xlsx
        output_folder: Carpeta de entrega (con timestamp)
        filtered_analyst: Si se especifica, solo se genera archivo para ese analista.
                          Si es None o ALL/TODOS, se generan archivos para todos.

    Returns:
        dict con estadísticas por analista
    """
    print(f"\n{'='*60}")
    print(f"📊 SEPARACIÓN POR ODEI — Analistas")
    print(f"{'='*60}")
    print(f"📂 Entrada: {validado_path.name}")
    print(f"📂 Salida:  {output_folder.name}/")
    print(f"{'='*60}\n")

    # Leer todo el Excel validado
    df = pd.read_excel(validado_path)
    total_rows = len(df)
    log_msg(f"Registros totales en validado: {total_rows:,}")

    if NOMBRE_ODEI_COL not in df.columns:
        raise ValueError(
            f"Columna '{NOMBRE_ODEI_COL}' no encontrada en {validado_path.name}.\n"
            f"Columnas disponibles: {list(df.columns)}"
        )

    input_schema_report = resolve_variant_schema(df.columns)
    print_variant_schema_report(input_schema_report)
    _print_separation_output_report(
        input_schema_report,
        "Encabezado esperado del validado para separación",
    )

    # Normalizar NOMBRE_ODEI para comparación robusta (mayúsculas, sin espacios extra)
    df["_odei_norm"] = df[NOMBRE_ODEI_COL].fillna("").astype(str).str.strip().str.upper()

    # Crear carpeta Separacion
    sep_dir = output_folder / "Separacion"
    sep_dir.mkdir(parents=True, exist_ok=True)

    stats = {}
    odeis_en_datos = set(df["_odei_norm"].unique())

    # Determinar qué analistas procesar
    if filtered_analyst and not is_all_analysts(filtered_analyst):
        analysts_to_process = [validate_analyst_name(filtered_analyst)]
    else:
        analysts_to_process = list(ANALYST_ODEIS.keys())

    for analista in analysts_to_process:
        odeis = ANALYST_ODEIS[analista]
        odeis_norm = [o.strip().upper() for o in odeis]

        # Filtrar: mantener encabezado + rows donde NOMBRE_ODEI coincide
        mask = df["_odei_norm"].isin(odeis_norm)
        df_analista = df[mask].drop(columns=["_odei_norm"]).copy()

        n_rows = len(df_analista)
        odeis_encontradas = [o for o in odeis_norm if o in odeis_en_datos]
        odeis_faltantes = [o for o in odeis_norm if o not in odeis_en_datos]

        # Crear subcarpeta del analista
        analista_dir = sep_dir / analista
        analista_dir.mkdir(parents=True, exist_ok=True)
        out_path = analista_dir / OUTPUT_EXCEL_NAME

        # Guardar Excel (siempre con encabezados, aunque no haya filas)
        _write_excel_preserving_selected_text(df_analista, out_path)

        # Aplicar colores por COINCIDENCIA (igual que en el validado)
        if "COINCIDENCIA" in df_analista.columns and len(df_analista) > 0:
            from openpyxl import load_workbook
            from openpyxl.styles import PatternFill, Font
            fill_green  = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
            fill_orange = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
            fill_gray   = PatternFill(start_color='D3D3D3', end_color='D3D3D3', fill_type='solid')
            font_gray   = Font(color='808080')

            wb = load_workbook(str(out_path))
            ws = wb.active
            col_idx = df_analista.columns.get_loc("COINCIDENCIA") + 1  # 1-based
            for row in range(2, ws.max_row + 1):
                cell = ws.cell(row=row, column=col_idx)
                val = str(cell.value).strip().upper() if cell.value is not None else ""
                if val == "VERDADERO":
                    cell.fill = fill_green
                elif val == "FALSO":
                    cell.fill = fill_orange
                else:
                    cell.fill = fill_gray
                    cell.font = font_gray
            wb.save(str(out_path))

        output_header_check = _validate_written_header(out_path, list(df_analista.columns))
        output_report = output_header_check['report']

        stats[analista] = {
            "rows": n_rows,
            "odeis_asignadas": odeis,
            "odeis_encontradas": odeis_encontradas,
            "odeis_faltantes": odeis_faltantes,
            "columnas_ok": output_report['is_output_complete'] and output_header_check['header_matches_source'],
            "columnas_requeridas_presentes": output_report['present_required_column_count'],
            "columnas_requeridas_total": output_report['required_column_count'],
            "columnas_logicas_faltantes": output_report['missing_required_columns'],
            "columnas_ia_faltantes": output_report['missing_ai_columns'],
            "columnas_fuente_no_escritas": output_header_check['missing_from_written_header'],
            "columnas_extra_escritas": output_header_check['extra_in_written_header'],
        }

        # Reporte por analista
        status = "✅" if n_rows > 0 else "⚠️ "
        print(f"  {status} {analista:<10} → {n_rows:>5} filas | "
              f"ODEIs: {', '.join(odeis_encontradas) or '(ninguna)'}"
              + (f" | ⚠️  faltantes: {', '.join(odeis_faltantes)}" if odeis_faltantes else ""))
        _print_separation_output_report(
            output_report,
            f"Archivo de separación {analista}",
            show_missing_details=False,
        )
        if not output_header_check['header_matches_source']:
            print(
                "      - Diferencia entre encabezado fuente y archivo escrito"
                + (
                    f" | faltan en archivo: {', '.join(output_header_check['missing_from_written_header'])}"
                    if output_header_check['missing_from_written_header'] else ""
                )
                + (
                    f" | extras en archivo: {', '.join(output_header_check['extra_in_written_header'])}"
                    if output_header_check['extra_in_written_header'] else ""
                )
            )

    # Quitar columna auxiliar del df original antes de copiar
    df_clean = df.drop(columns=["_odei_norm"])

    print(f"\n{'='*60}")
    print(f"✅ Separación completada")
    print(f"   Total filas distribuidas: "
          f"{sum(s['rows'] for s in stats.values()):,} / {total_rows:,}")
    files_with_column_issues = [name for name, data in stats.items() if not data['columnas_ok']]
    if files_with_column_issues:
        print(
            "   ⚠️  Archivos de separación con columnas faltantes o encabezado incompleto: "
            + ", ".join(files_with_column_issues)
        )
    else:
        print("   ✅ Todos los archivos de separación conservaron el encabezado esperado")
    print(f"   Carpeta: {output_folder}")
    print(f"{'='*60}\n")

    return stats


def separate_by_ubigeo(validado_path: Path, output_folder: Path, filtered_analyst: str | None = None) -> dict:
    """
    Lee el Excel validado y genera archivos por analista en modo SOBREMUESTRA.
    La separación se hace por la columna UBIGEO en vez de NOMBRE_ODEI.
    Solo aplica para analistas designados para sobremuestra.

    Args:
        validado_path: Ruta al validado_{dataset}.xlsx
        output_folder: Carpeta de entrega (con timestamp)
        filtered_analyst: Si se especifica, solo se genera archivo para ese analista.
                          Si es None o ALL/TODOS, se generan archivos para todos.

    Returns:
        dict con estadísticas por analista
    """
    # Obtener nombre dinámico de la columna UBIGEO
    analyst_cfg = config.get_analyst_filter_config() if config else {}
    ubigeo_column = analyst_cfg.get('ubigeo_column', UBIGEO_COLUMN)

    print(f"\n{'='*60}")
    print(f"📊 SEPARACIÓN POR UBIGEO ({ubigeo_column}) — Analistas (SOBREMUESTRA)")
    print(f"{'='*60}")
    print(f"📂 Entrada: {validado_path.name}")
    print(f"📂 Salida:  {output_folder.name}/")
    print(f"{'='*60}\n")

    # Leer todo el Excel validado
    df = pd.read_excel(validado_path)
    total_rows = len(df)
    log_msg(f"Registros totales en validado: {total_rows:,}")

    if ubigeo_column not in df.columns:
        raise ValueError(
            f"Columna '{ubigeo_column}' no encontrada en {validado_path.name}.\n"
            f"Columnas disponibles: {list(df.columns)}"
        )

    input_schema_report = resolve_variant_schema(df.columns)
    print_variant_schema_report(input_schema_report)
    _print_separation_output_report(
        input_schema_report,
        "Encabezado esperado del validado para separación (sobremuestra)",
    )

    # Normalizar UBIGEO para comparación robusta
    df["_ubigeo_norm"] = df[ubigeo_column].fillna("").astype(str).str.strip()

    # Crear carpeta Separacion
    sep_dir = output_folder / "Separacion"
    sep_dir.mkdir(parents=True, exist_ok=True)

    stats = {}
    ubigeos_en_datos = set(df["_ubigeo_norm"].unique())

    # Determinar qué analistas procesar
    if filtered_analyst and not is_all_analysts(filtered_analyst):
        analysts_to_process = [validate_analyst_name_sobremuestra(filtered_analyst)]
    else:
        analysts_to_process = list(SOBREMUESTRA_UBIGEOS.keys())

    for analista in analysts_to_process:
        ubigeos = SOBREMUESTRA_UBIGEOS[analista]
        ubigeos_norm = [u.strip() for u in ubigeos]

        # Filtrar filas donde UBIGEO coincide con los asignados al analista
        mask = df["_ubigeo_norm"].isin(ubigeos_norm)
        df_analista = df[mask].drop(columns=["_ubigeo_norm"]).copy()

        n_rows = len(df_analista)
        ubigeos_encontrados = [u for u in ubigeos_norm if u in ubigeos_en_datos]
        ubigeos_faltantes = [u for u in ubigeos_norm if u not in ubigeos_en_datos]

        # Crear subcarpeta del analista
        analista_dir = sep_dir / analista
        analista_dir.mkdir(parents=True, exist_ok=True)
        out_path = analista_dir / OUTPUT_EXCEL_NAME

        # Guardar Excel
        _write_excel_preserving_selected_text(df_analista, out_path)

        # Aplicar colores por COINCIDENCIA
        if "COINCIDENCIA" in df_analista.columns and len(df_analista) > 0:
            from openpyxl import load_workbook
            from openpyxl.styles import PatternFill, Font
            fill_green  = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
            fill_orange = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
            fill_gray   = PatternFill(start_color='D3D3D3', end_color='D3D3D3', fill_type='solid')
            font_gray   = Font(color='808080')

            wb = load_workbook(str(out_path))
            ws = wb.active
            col_idx = df_analista.columns.get_loc("COINCIDENCIA") + 1
            for row in range(2, ws.max_row + 1):
                cell = ws.cell(row=row, column=col_idx)
                val = str(cell.value).strip().upper() if cell.value is not None else ""
                if val == "VERDADERO":
                    cell.fill = fill_green
                elif val == "FALSO":
                    cell.fill = fill_orange
                else:
                    cell.fill = fill_gray
                    cell.font = font_gray
            wb.save(str(out_path))

        output_header_check = _validate_written_header(out_path, list(df_analista.columns))
        output_report = output_header_check['report']

        stats[analista] = {
            "rows": n_rows,
            "ubigeos_asignados": ubigeos,
            "ubigeos_encontrados": ubigeos_encontrados,
            "ubigeos_faltantes": ubigeos_faltantes,
            "columnas_ok": output_report['is_output_complete'] and output_header_check['header_matches_source'],
            "columnas_requeridas_presentes": output_report['present_required_column_count'],
            "columnas_requeridas_total": output_report['required_column_count'],
        }

        # Reporte por analista
        status = "✅" if n_rows > 0 else "⚠️ "
        print(f"  {status} {analista:<10} → {n_rows:>5} filas | "
              f"UBIGEOS: {len(ubigeos_encontrados)}/{len(ubigeos)} encontrados"
              + (f" | ⚠️  faltantes: {', '.join(ubigeos_faltantes[:5])}" if ubigeos_faltantes else ""))

    # Quitar columna auxiliar del df original
    df_clean = df.drop(columns=["_ubigeo_norm"])

    print(f"\n{'='*60}")
    print(f"✅ Separación SOBREMUESTRA completada")
    print(f"   Total filas distribuidas: "
          f"{sum(s['rows'] for s in stats.values()):,} / {total_rows:,}")
    print(f"   Carpeta: {output_folder}")
    print(f"{'='*60}\n")

    return stats


def run_separation(dataset_name: str, output_folder: Path = None) -> Path:
    """
    Punto de entrada principal para el proceso de separación.

    Si se proporciona ``output_folder``, ese directorio se reutiliza (fue creado
    por el merge con timestamp). De lo contrario se busca el validado en
    data/results/{dataset}/ y se crea una nueva carpeta con timestamp.

    Returns:
        Path a la carpeta de entrega creada/usada
    """
    results_base = project_root / "data" / "results"

    if output_folder is not None:
        # La carpeta ya existe y contiene el validado — usarla directamente
        output_folder = Path(output_folder)
        validado_path = _find_validado_excel(output_folder, dataset_name)
        log_msg(f"Usando carpeta de entrega existente: {output_folder.name}")
        log_msg(f"Validado encontrado: {validado_path.name}")
    else:
        dataset_paths = config.get_dataset_paths(dataset_name) if config else None
        active_results_dir = Path(dataset_paths['results_dir']) if dataset_paths else None

        if active_results_dir is not None and active_results_dir.exists():
            candidates = [active_results_dir]
        else:
        # Modo standalone: buscar la carpeta timestamped más reciente
        # (formato: CAP400A_ddmmyyyy_HHmm o CAP400A_ddmmyyyy_HHmm_N)
            candidates = sorted(results_base.glob(f"{dataset_name}_*"))
            candidates = [p for p in candidates if p.is_dir()]
        if not candidates:
            # Fallback: buscar en carpeta plana del dataset (legado)
            legacy_dir = results_base / dataset_name
            if not legacy_dir.exists():
                raise FileNotFoundError(
                    f"No se encontró ninguna carpeta de resultados para: {dataset_name}"
                )
            candidates = [legacy_dir]

        # Usar la más reciente (orden alfabético = cronológico con el formato ddmmyyyy_HHmm)
        output_folder = candidates[-1]
        log_msg(f"Carpeta de entrega más reciente: {output_folder.name}")

        try:
            validado_path = _find_validado_excel(output_folder, dataset_name)
        except FileNotFoundError:
            # Si la carpeta más reciente no tiene validado, buscar en el resto
            validado_path = None
            for folder in reversed(candidates[:-1]):
                try:
                    validado_path = _find_validado_excel(folder, dataset_name)
                    output_folder = folder
                    break
                except FileNotFoundError:
                    continue
            if validado_path is None:
                raise FileNotFoundError(
                    f"No se encontró ningún validado en carpetas de {dataset_name}"
                )
        log_msg(f"Validado encontrado: {validado_path.name}")

    # Determinar si hay un analista filtrado activo
    analyst_filter_cfg = config.get_analyst_filter_config() if config else {}
    analyst_filter_enabled = analyst_filter_cfg.get('enabled', False)
    selected_analyst = analyst_filter_cfg.get('analyst', 'ALL')
    filtered_analyst = None
    if analyst_filter_enabled and not is_all_analysts(selected_analyst):
        filtered_analyst = selected_analyst

    # Separar por ODEI (modo normal) o UBIGEO (modo sobremuestra)
    is_sobremuestra = config.is_sobremuestra() if config else False
    if is_sobremuestra:
        log_msg("Modo SOBREMUESTRA detectado: separando por UBIGEO")
        separate_by_ubigeo(validado_path, output_folder, filtered_analyst)
    else:
        separate_by_odei(validado_path, output_folder, filtered_analyst)

    return output_folder


def main():
    """Ejecución standalone."""
    if config is None:
        print("❌ ERROR: No se pudo cargar configuración")
        sys.exit(1)

    dataset_name = config.default_dataset_name
    if not dataset_name:
        print("❌ ERROR: dataset_name no configurado en config.yaml")
        sys.exit(1)

    print("=" * 60)
    print("SEPARADOR DE EXCEL POR ODEI")
    print("=" * 60)

    output_folder = run_separation(dataset_name)
    print(f"\n✅ Proceso completado")
    print(f"   Entrega en: {output_folder}")


if __name__ == "__main__":
    main()
