#!/usr/bin/env python3
# © Ali Cerna Enciso
"""Fusiona Excel original con analisis (usa R si disponible, `--python` para forzar Python)."""

import sys
import subprocess
import re
from numbers import Integral, Real
from pathlib import Path

# Agregar el directorio raíz del proyecto al path de Python
project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

from src.utils.r_finder import find_rscript


def run_r_script():
    """Ejecuta el script R de merge.
    
    Returns:
        Path de la carpeta de entrega creada (con timestamp), o False si falló.
    """
    r_script = project_root / "src" / "pipeline" / "8_excel_merge.R"
    
    if not r_script.exists():
        print(f"❌ ERROR: No se encontró script R: {r_script}")
        return False
    
    rscript_path = find_rscript()
    if not rscript_path:
        print("⚠️  R no encontrado. Usando Python (más lento)...")
        return False
    
    print("🚀 Usando R para merge (mucho más rápido)...")
    print(f"   Rscript: {rscript_path}")
    print()
    
    # Pasar dataset_name y raw_subfolder al proceso R via variables de entorno
    import os as _os
    from src.config.config_manager import config as _cfg
    _env = _os.environ.copy()
    _env["DATASET_NAME"] = _cfg.default_dataset_name or ""
    # También pasar raw_subfolder para que R construya RAW_DIR correctamente
    try:
        import yaml as _yaml
        _cfg_yaml = _cfg.paths.project_root / "config.yaml"
        _raw_yaml = _yaml.safe_load(_cfg_yaml.read_text(encoding='utf-8')) or {}
        _env["RAW_SUBFOLDER"] = str(_raw_yaml.get("raw_subfolder", ""))
    except Exception:
        _env["RAW_SUBFOLDER"] = ""

    try:
        result = subprocess.run(
            [rscript_path, str(r_script)],
            cwd=str(project_root),
            check=True,
            text=True,
            encoding='utf-8',
            capture_output=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=_env,
        )
        # Imprimir output para que el usuario lo vea
        if result.stdout:
            print(result.stdout, end="")
        # Extraer la carpeta de entrega del output
        output_folder = None
        for line in (result.stdout or "").splitlines():
            if line.startswith("OUTPUT_FOLDER:"):
                output_folder = Path(line.split("OUTPUT_FOLDER:", 1)[1].strip())
                break
        return output_folder if output_folder else True
    except subprocess.CalledProcessError as e:
        if e.stdout:
            print(e.stdout, end="")
        print(f"❌ Error ejecutando R: {e}")
        return False
    except Exception as e:
        print(f"❌ Error inesperado con R: {e}")
        return False


# ============================================================================
# IMPLEMENTACIÓN PYTHON (FALLBACK)
# ============================================================================

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import PatternFill
import os

from src.utils.final_output_schema import (
    AI_COLUMNS,
    FINAL_COLUMN_ORDER,
    print_variant_schema_report as _print_variant_schema_report,
    resolve_variant_schema as _resolve_variant_schema,
)

try:
    from src.config.config_manager import config
except Exception as e:
    print(f"⚠️  Advertencia: No se pudo cargar config: {e}")
    config = None

# Obtener modo de procesamiento desde config
PROCESSING_MODE = config.get_processing_mode() if config else "complex"

# ============================================================================
# ORDEN DE COLUMNAS PARA EL EXCEL FINAL (modo complex)
# Basado en Obs_400A_001.xlsx — 107 columnas SAV/nuevas + 2 columnas IA al final
# ============================================================================


def _collect_dynamic_consistency_columns(available_columns: list[str]) -> list[str]:
    available_set = set(available_columns)
    suffixes: set[int] = set()

    for column_name in available_columns:
        obs_match = re.fullmatch(r'OBSERVACION_CONSISTENCIA\.(\d+)', str(column_name))
        if obs_match:
            suffixes.add(int(obs_match.group(1)))
            continue

        response_match = re.fullmatch(r'(?:RESPUESTA_CAMPO|JUSTIFICACION_CAMPO)\.(\d+)', str(column_name))
        if response_match:
            suffixes.add(int(response_match.group(1)))

    ordered_dynamic_columns: list[str] = []
    for suffix in sorted(suffixes):
        observation_column = f'OBSERVACION_CONSISTENCIA.{suffix}'
        if observation_column in available_set:
            ordered_dynamic_columns.append(observation_column)

        for prefix in ('RESPUESTA_CAMPO', 'JUSTIFICACION_CAMPO'):
            response_column = f'{prefix}.{suffix}'
            if response_column in available_set:
                ordered_dynamic_columns.append(response_column)

    return ordered_dynamic_columns


def _extend_final_order_with_dynamic_consistency_columns(
    ordered_columns: list[str],
    available_columns: list[str],
) -> tuple[list[str], list[str]]:
    dynamic_columns = [
        column_name
        for column_name in _collect_dynamic_consistency_columns(available_columns)
        if column_name not in ordered_columns
    ]

    if not dynamic_columns:
        return ordered_columns, []

    insert_at = len(ordered_columns)
    if 'JUSTIFICACION_CAMPO' in ordered_columns:
        insert_at = ordered_columns.index('JUSTIFICACION_CAMPO') + 1
    elif 'OBSERVACION_CONSISTENCIA' in ordered_columns:
        insert_at = ordered_columns.index('OBSERVACION_CONSISTENCIA') + 1

    final_order = ordered_columns[:insert_at] + dynamic_columns + ordered_columns[insert_at:]
    return final_order, dynamic_columns



def _normalize_excel_text_value(value):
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
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(title='Datos')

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


class ExcelMerger:
    
    # Columnas a copiar desde el Excel de análisis (nombres originales antes del rename)
    columns_to_copy = ['MATCH_DELITO', 'JUSTIFICACION_ACIERTO', 'RAZONAMIENTO_GENERAL']
    
    def __init__(self, dataset_name):
        self.dataset_name = dataset_name
        self.processing_mode = PROCESSING_MODE
        
        # Rutas de archivos
        dataset_paths = config.get_dataset_paths(dataset_name)
        self.results_dir = Path(dataset_paths['results_dir'])
        # En complex: usar el Excel preparado (con filtros y columnas nuevas) si existe
        prepared_path = dataset_paths.get('prepared')
        if self.processing_mode == "complex" and prepared_path and Path(prepared_path).exists():
            self.original_excel = Path(prepared_path)
        else:
            self.original_excel = dataset_paths['raw']
        self.analysis_excel = self.results_dir / f"analisis_{dataset_name}.xlsx"
        self.results_dir.mkdir(parents=True, exist_ok=True)
        self.output_folder = self.results_dir
        self.output_excel = self.output_folder / f"validado_{dataset_name}.xlsx"
        
        # Cargar configuración de procesamiento desde config
        proc_cfg = config.get_processing_config()
        
        # En COMPLEX: usar componentes de ID + solo 2 columnas IA
        if self.processing_mode == "complex":
            self.id_components = proc_cfg.get('id_components', ['HOGAR', 'P201', 'ID', 'P424_ID'])
            self.row_order_column = 'ORDEN_FILA_IA'
            self.id_column = 'ID_DELITO_IA'
            self.analysis_id_column = 'ID_DELITO_IA'
            # self.columns_to_copy = _ANALYSIS_COLUMNS_TO_COPY # Ya no se redefine la constante estática
        else:  # SIMPLE: usar ID directo
            self.id_components = None
            self.row_order_column = None
            self.id_column = proc_cfg.get('id_column', 'ID')
            self.analysis_id_column = 'ID_DELITO_IA'
            self.columns_to_copy = ['RAZONAMIENTO_GENERAL']
    
    def _get_available_filename(self, base_path: Path) -> Path:
        """
        Encuentra un nombre de archivo disponible.
        Si el archivo base está abierto/bloqueado, retorna versión numerada (_1, _2, etc.)
        
        Args:
            base_path: Ruta del archivo deseado (ej: validado_Test_Nuevo.xlsx)
        
        Returns:
            Path del archivo disponible para escritura
        """
        # Intentar con el nombre original primero
        if self._can_write_file(base_path):
            return base_path
        
        # Si está bloqueado, buscar versión numerada disponible
        stem = base_path.stem  # nombre sin extensión
        suffix = base_path.suffix  # extensión
        parent = base_path.parent
        
        version = 1
        while True:
            versioned_path = parent / f"{stem}_{version}{suffix}"
            if self._can_write_file(versioned_path):
                print(f"⚠️  Archivo '{base_path.name}' está abierto o bloqueado")
                print(f"   Guardando como: '{versioned_path.name}'")
                return versioned_path
            version += 1
            
            # Límite de seguridad para evitar bucle infinito
            if version > 100:
                raise RuntimeError(f"No se pudo encontrar nombre disponible después de 100 intentos")
    
    def _can_write_file(self, file_path: Path) -> bool:
        """
        Verifica si un archivo puede ser escrito (no está abierto/bloqueado).
        
        Args:
            file_path: Ruta del archivo a verificar
        
        Returns:
            True si el archivo puede ser escrito, False si está bloqueado
        """
        # Si el archivo no existe, está disponible
        if not file_path.exists():
            return True
        
        # Intentar abrir el archivo en modo escritura exclusivo
        try:
            # En Windows, intentar renombrar el archivo a sí mismo
            # Falla si está abierto en otra aplicación
            if os.name == 'nt':  # Windows
                os.rename(file_path, file_path)
            else:  # Linux/Mac
                # Intentar abrir en modo append
                with open(file_path, 'a'):
                    pass
            return True
        except (OSError, PermissionError):
            return False
    
    def load_original_data(self):
        if not self.original_excel.exists():
            raise FileNotFoundError(f"No se encuentra archivo original: {self.original_excel}")
        
        df = pd.read_excel(self.original_excel, dtype=str)
        
        # En modo COMPLEX: crear ID_DELITO_IA usando componentes
        if self.processing_mode == "complex":
            for col in self.id_components:
                # Tratar como string puro para preservar ceros a la izquierda y letras (NO usar to_numeric)
                df[col] = df[col].fillna('NA').astype(str).str.strip()
                df[col] = df[col].replace({'nan': 'NA', '<NA>': 'NA', 'None': 'NA', '': 'NA'})

            if self.row_order_column in df.columns:
                df[self.row_order_column] = df[self.row_order_column].fillna('NA').astype(str).str.strip()
                df[self.row_order_column] = df[self.row_order_column].replace({'nan': 'NA', '<NA>': 'NA', 'None': 'NA', '': 'NA'})
            else:
                df[self.row_order_column] = pd.RangeIndex(start=1, stop=len(df) + 1, step=1).astype(str)
            
            df[self.id_column] = df[self.id_components + [self.row_order_column]].apply(
                lambda row: '-'.join(row.astype(str)), axis=1
            )
        # En modo SIMPLE: el ID ya existe en la columna ID
        
        return df
    
    def load_analysis_data(self):
        if not self.analysis_excel.exists():
            raise FileNotFoundError(f"No se encuentra archivo de análisis: {self.analysis_excel}")
        
        df = pd.read_excel(self.analysis_excel, dtype=str)
        
        # Seleccionar solo las columnas necesarias
        columns_needed = [self.analysis_id_column] + self.columns_to_copy
        return df[columns_needed].copy()
    
    def merge_data(self, df_original, df_analysis):
        # Asegurar que las claves tengan el mismo tipo
        df_original[self.id_column] = df_original[self.id_column].astype(str)
        df_analysis[self.analysis_id_column] = df_analysis[self.analysis_id_column].astype(str)

        duplicated_original = df_original[df_original[self.id_column].duplicated()][self.id_column].unique()
        if len(duplicated_original) > 0:
            examples = ', '.join(str(value) for value in duplicated_original[:5])
            raise ValueError(
                f"El Excel original/preparado tiene {len(duplicated_original)} ID_DELITO_IA duplicados. "
                f"Ejemplos: {examples}"
            )

        duplicated_analysis = df_analysis[df_analysis[self.analysis_id_column].duplicated()][self.analysis_id_column].unique()
        if len(duplicated_analysis) > 0:
            examples = ', '.join(str(value) for value in duplicated_analysis[:5])
            raise ValueError(
                f"El Excel de análisis tiene {len(duplicated_analysis)} ID_DELITO_IA duplicados. "
                f"Ejemplos: {examples}"
            )

        original_row_count = len(df_original)

        # Verificar qué columnas del análisis ya existen en el original
        original_columns = set(df_original.columns)
        existing_columns = []
        new_columns = []

        for col in self.columns_to_copy:
            if col in original_columns:
                existing_columns.append(col)
                print(f"✓ Columna '{col}' ya existe, se actualizarán los datos")
            else:
                new_columns.append(col)
                print(f"+ Columna '{col}' será agregada")

        # Realizar merge con sufijos para detectar columnas duplicadas
        df_merged = pd.merge(
            df_original,
            df_analysis,
            left_on=self.id_column,
            right_on=self.analysis_id_column,
            how='left',
            sort=False,
            suffixes=('', '_new')
        )

        if len(df_merged) != original_row_count:
            raise ValueError(
                f"El merge alteró la cardinalidad del Excel original ({original_row_count} → {len(df_merged)} filas)."
            )

        # Para las columnas que ya existían, actualizar con los nuevos valores
        for col in existing_columns:
            new_col_name = f"{col}_new"
            if new_col_name in df_merged.columns:
                # Actualizar valores donde hay datos del análisis (sobrescribir con nuevos datos)
                # Usar fillna() en lugar de combine_first() para evitar FutureWarning
                # IMPORTANTE: new_col_name primero (datos del análisis) sobrescribe col (datos originales)
                df_merged[col] = df_merged[new_col_name].fillna(df_merged[col])
                # Eliminar la columna temporal con sufijo _new
                df_merged = df_merged.drop(columns=[new_col_name])

        # Renombrar MATCH_DELITO → COINCIDENCIA y rellenar no-procesados
        if 'MATCH_DELITO' in df_merged.columns:
            df_merged = df_merged.rename(columns={'MATCH_DELITO': 'COINCIDENCIA'})
        if 'COINCIDENCIA' in df_merged.columns:
            df_merged['COINCIDENCIA'] = df_merged['COINCIDENCIA'].fillna('FALTA OBSERVACIÓN')

        # Eliminar columna ID duplicada del análisis
        if self.analysis_id_column != self.id_column:
            df_merged = df_merged.drop(columns=[self.analysis_id_column])

        # Eliminar la columna ID_DELITO_IA temporal creada para el merge
        #df_merged = df_merged.drop(columns=[self.id_column])

        return df_merged

    def validate_obs400a_integrity(self, df_original, df_merged):
        """Verifica que OBS_400A del Excel final siga siendo exactamente la de la base."""
        if self.processing_mode != "complex":
            return

        if 'OBS_400A' not in df_original.columns or 'OBS_400A' not in df_merged.columns:
            return

        original_obs = df_original['OBS_400A'].fillna('').reset_index(drop=True)
        merged_obs = df_merged['OBS_400A'].fillna('').reset_index(drop=True)

        if not original_obs.equals(merged_obs):
            mismatch_mask = original_obs != merged_obs
            mismatch_indices = mismatch_mask[mismatch_mask].index.tolist()[:5]
            examples = []
            for idx in mismatch_indices:
                examples.append(
                    f"fila={idx + 2} | original={original_obs.iloc[idx][:120]!r} | final={merged_obs.iloc[idx][:120]!r}"
                )
            raise ValueError(
                "OBS_400A cambió de contenido o de orden durante el merge. "
                f"Ejemplos: {' ; '.join(examples)}"
            )

        original_by_id = df_original[[self.id_column, 'OBS_400A']].copy()
        merged_by_id = df_merged[[self.id_column, 'OBS_400A']].copy()

        comparison = pd.merge(
            merged_by_id,
            original_by_id,
            on=self.id_column,
            how='outer',
            suffixes=('_final', '_original'),
            indicator=True,
            sort=False,
        )

        if not (comparison['_merge'] == 'both').all():
            problem_rows = comparison.loc[comparison['_merge'] != 'both', [self.id_column, '_merge']].head(5)
            raise ValueError(
                "OBS_400A perdió alineación por ID_DELITO_IA durante el merge. "
                f"Ejemplos: {problem_rows.to_dict(orient='records')}"
            )

        obs_equal = comparison['OBS_400A_final'].fillna('') == comparison['OBS_400A_original'].fillna('')
        if not obs_equal.all():
            problem_rows = comparison.loc[
                ~obs_equal,
                [self.id_column, 'OBS_400A_final', 'OBS_400A_original']
            ].head(5)
            raise ValueError(
                "OBS_400A no coincide con la base al comparar por ID_DELITO_IA. "
                f"Ejemplos: {problem_rows.to_dict(orient='records')}"
            )
    
    def apply_conditional_formatting(self, excel_path):
        # Colores por valor de COINCIDENCIA
        fill_green  = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')  # VERDADERO
        fill_orange = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')  # FALSO
        fill_gray   = PatternFill(start_color='D3D3D3', end_color='D3D3D3', fill_type='solid')  # FALTA OBSERVACIÓN

        workbook = load_workbook(excel_path)
        sheet = workbook.active
        df_temp = pd.read_excel(excel_path)

        try:
            col_index = df_temp.columns.get_loc('COINCIDENCIA') + 1
        except KeyError:
            print("No se encontró columna COINCIDENCIA para formato condicional")
            return

        for row in range(2, sheet.max_row + 1):
            cell = sheet.cell(row=row, column=col_index)
            val = str(cell.value).strip().upper() if cell.value is not None else ''
            if val == 'VERDADERO':
                cell.fill = fill_green
            elif val == 'FALSO':
                cell.fill = fill_orange
            else:  # FALTA OBSERVACIÓN u otro
                cell.fill = fill_gray

        workbook.save(excel_path)
    
    def generate_statistics(self, df_merged, df_analysis, original_ids):
        total_rows = len(df_merged)
        analysis_total = len(df_analysis)
        
        # Estadísticas basadas en COINCIDENCIA
        if 'COINCIDENCIA' in df_merged.columns:
            records_with_analysis = (df_merged['COINCIDENCIA'] != 'FALTA OBSERVACIÓN').sum()
            correct = (df_merged['COINCIDENCIA'] == 'VERDADERO').sum()
            match_rate = (correct / records_with_analysis * 100) if records_with_analysis > 0 else 0
        else:
            records_with_analysis = 0
            correct = 0
            match_rate = 0
        
        # Verificar qué registros del análisis no se encontraron en el original
        analysis_ids = set(df_analysis[self.analysis_id_column].astype(str))
        missing_in_original = analysis_ids - original_ids
        
        return {
            'total_rows': total_rows,
            'analysis_total': analysis_total,
            'records_with_analysis': records_with_analysis,
            'successful_matches': correct,
            'match_rate': match_rate,
            'coverage': (records_with_analysis / total_rows * 100) if total_rows > 0 else 0,
            'missing_in_original': len(missing_in_original),
            'missing_ids': list(missing_in_original)[:10],
            'analysis_coverage': ((analysis_total - len(missing_in_original)) / analysis_total * 100) if analysis_total > 0 else 0
        }
    
    def process(self):
        """Ejecuta la fusión de datos originales con análisis (complex) o agrega
        razonamiento (simple), preservando formato original del Excel.

        Modo COMPLEX: cruza ID_DELITO_IA entre el Excel preparado y el análisis
        de la IA, valida integridad de OBS_400A, aplica orden de columnas y
        formato condicional.
        Modo SIMPLE: agrega columna RAZONAMIENTO_GENERAL mediante openpyxl
        para no alterar el formato existente del Excel original.

        Returns:
            dict con estadísticas del proceso (total_rows, match_rate, etc.).
        """
        # En modo SIMPLE, agregar columna RAZONAMIENTO_GENERAL al Excel original preservando formato
        if self.processing_mode == "simple":
            print(f"MODE: SIMPLE - Agregando RAZONAMIENTO_GENERAL al original (preservando formato)")
            
            # Cargar análisis con pandas para obtener mapeo ID -> Razonamiento
            df_analysis = self.load_analysis_data()
            razonamiento_map = dict(zip(df_analysis['ID_DELITO_IA'], df_analysis['RAZONAMIENTO_GENERAL']))
            
            # Cargar Excel original con openpyxl para preservar formato
            workbook = load_workbook(self.original_excel)
            sheet = workbook.active
            
            # Encontrar o crear columna RAZONAMIENTO_GENERAL
            # Buscar la columna ID para mapear
            id_col_index = None
            for col_idx, cell in enumerate(sheet[1], 1):
                if cell.value == self.id_column:
                    id_col_index = col_idx
                    break
            
            if id_col_index is None:
                print(f"ERROR: No se encontró columna '{self.id_column}' en el Excel original")
                return {'error': 'ID column not found'}
            
            # Agregar columna RAZONAMIENTO_GENERAL al final
            last_col_idx = sheet.max_column + 1
            sheet.cell(row=1, column=last_col_idx, value='RAZONAMIENTO_GENERAL')
            
            # Llenar datos de razonamiento
            for row_idx in range(2, sheet.max_row + 1):
                id_value = sheet.cell(row=row_idx, column=id_col_index).value
                if id_value is not None:
                    # Intentar buscar con el tipo original (int o string según lo que tenga el Excel)
                    razonamiento = razonamiento_map.get(id_value, '')
                    # Si no encontró, intentar con string convertido
                    if not razonamiento:
                        id_value_str = str(id_value).strip()
                        razonamiento = razonamiento_map.get(id_value_str, '')
                    # Si aún no encontró, intentar con int
                    if not razonamiento:
                        try:
                            id_value_int = int(id_value)
                            razonamiento = razonamiento_map.get(id_value_int, '')
                        except (ValueError, TypeError):
                            pass
                    sheet.cell(row=row_idx, column=last_col_idx, value=razonamiento)
            
            # Guardar preservando formato
            output_file = self._get_available_filename(self.output_excel)
            workbook.save(output_file)
            
            stats = {
                'total_records': sheet.max_row - 1,
                'output_file': output_file,
                'output_folder': self.output_folder,
                'mode': 'simple'
            }
            return stats
        
        # MODO COMPLEX: fusión completa
        df_original = self.load_original_data()
        df_analysis = self.load_analysis_data()
        original_ids = set(df_original[self.id_column].astype(str))
        
        df_merged = self.merge_data(df_original, df_analysis)
        self.validate_obs400a_integrity(df_original, df_merged)
        
        # ── Aplicar orden de columnas específico (Obs_400A_001) ──────────
        available_cols = list(df_merged.columns)
        variant_report = _resolve_variant_schema(available_cols)
        ordered_cols, dynamic_consistency_cols = _extend_final_order_with_dynamic_consistency_columns(
            variant_report['resolved_order'],
            available_cols,
        )
        ai_cols = [c for c in AI_COLUMNS if c in available_cols]
        _print_variant_schema_report(variant_report)
        if dynamic_consistency_cols:
            print(
                "   ✓ Columnas dinámicas de consistencia incluidas: "
                + ", ".join(dynamic_consistency_cols)
            )
        
        # Columnas presentes en el merge pero no en el orden definido (excluir auxiliares)
        extra_cols = set(available_cols) - set(ordered_cols) - set(ai_cols) - {'ID_DELITO_IA', self.row_order_column}
        if extra_cols:
            print(f"   ℹ️  Columnas del original no incluidas en el orden final: {len(extra_cols)}")
        
        if variant_report['missing_plain']:
            print(
                "   ⚠️  Columnas del orden final no encontradas en datos: "
                f"{set(variant_report['missing_plain'])}"
            )
        
        df_merged = df_merged[ordered_cols + ai_cols]
        
        # Obtener nombre de archivo disponible (con versionado si está bloqueado)
        output_file = self._get_available_filename(self.output_excel)

        _write_excel_preserving_text(df_merged, output_file)
        self.apply_conditional_formatting(output_file)
        
        stats = self.generate_statistics(df_merged, df_analysis, original_ids)
        stats['output_file'] = output_file
        stats['variant_schema_status'] = variant_report['schema_status']
        stats['variant_schema_summary'] = variant_report['summary_line']
        return stats
    
    def print_report(self, stats):
        """Imprime reporte de estadísticas (diferente según modo)."""
        if stats.get('mode') == 'simple':
            # Modo SIMPLE: solo mostrar información básica
            print(f"✅ Archivo procesado (modo SIMPLE): {stats.get('total_records', 0)} registros")
            print(f"   Ubicación: {stats.get('output_file', 'desconocida')}")
        else:
            # Modo COMPLEX: mostrar concordancia completa
            if 'successful_matches' in stats:
                print(f"Concordancia: {stats['successful_matches']}/{stats['records_with_analysis']} ({stats['match_rate']:.1f}%)")

def main():
    """
    Punto de entrada principal.
    Por defecto usa R (mucho más rápido).
    Usa --python para forzar implementación Python.
    """
    # Verificar argumentos
    use_python = "--python" in sys.argv or "-p" in sys.argv
    
    if not use_python:
        # Intentar usar R primero
        if run_r_script():
            return 0
        print("\n⚠️  Fallback a implementación Python...\n")
    
    # Implementación Python
    dataset_name = config.default_dataset_name if config else None
    
    if not dataset_name:
        print("❌ ERROR: No se pudo obtener dataset desde config")
        sys.exit(1)
    
    dataset_paths = config.get_dataset_paths(dataset_name) if config else None
    results_dir = Path(dataset_paths['results_dir']) if dataset_paths else Path("data/results") / dataset_name
    if not results_dir.exists():
        print(f"❌ ERROR: Directorio de resultados no encontrado")
        print(f"   Buscando: {results_dir}")
        sys.exit(1)
    
    print("="*80)
    print("FUSIÓN CON EXCEL ORIGINAL (Python)")
    print("="*80)
    
    merger = ExcelMerger(dataset_name)
    
    # Mostrar registros originales
    df_original = merger.load_original_data()
    print(f"Registros originales: {len(df_original)}")
    
    # Procesar
    stats = merger.process()
    
    output_filename = stats['output_file'].name
    print(f"✅ Excel validado creado: {output_filename}")
    if stats.get('variant_schema_summary'):
        print(f"🧭 Columnas variantes: {stats['variant_schema_summary']}")
    
    return 0

if __name__ == "__main__":
    sys.exit(main())