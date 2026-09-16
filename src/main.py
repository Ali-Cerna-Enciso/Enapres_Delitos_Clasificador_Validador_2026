#!/usr/bin/env python3
"""Pipeline orquestador para validación de delitos."""

import os
import sys
from pathlib import Path
import importlib.util

# Configurar encoding en Windows
if sys.platform == "win32":
    os.environ["PYTHONIOENCODING"] = "utf-8"
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

# Agregar directorio raíz al path
project_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(project_root))

from src.config.config_manager import config
from src.utils import get_project_logger

# Configurar logger
logger = get_project_logger(__name__)


def _load_module(module_path: Path, attr: str = None):
    """Carga un módulo dinámicamente desde una ruta."""
    spec = importlib.util.spec_from_file_location(module_path.stem, str(module_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"No se pudo cargar: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, attr) if attr else module


def _find_raw_dataset_file(raw_dir: Path, dataset_name: str, suffixes: tuple[str, ...]) -> Path | None:
    """Busca un archivo por nombre base y extensión, ignorando mayúsculas en la extensión."""
    dataset_name_lower = dataset_name.lower()
    valid_suffixes = {suffix.lower() for suffix in suffixes}

    for candidate in raw_dir.iterdir():
        if not candidate.is_file():
            continue
        if candidate.stem.lower() != dataset_name_lower:
            continue
        if candidate.suffix.lower() in valid_suffixes:
            return candidate

    return None


def _run_clasificador_pipeline(dataset_name: str):
    """Pipeline alternativo para clasificación de modalidades de extorsión."""
    import asyncio
    scripts_dir = Path(__file__).resolve().parent / "pipeline"
    clasificador_mod = _load_module(scripts_dir / "9_clasificador_extorsion.py")
    run_classification = getattr(clasificador_mod, "run_classification")
    
    # Buscar Excel: primero en data/raw/, luego en raíz del proyecto
    root = config.paths.project_root
    excel_path = root / "data" / "raw" / f"{dataset_name}.xlsx"
    
    if not excel_path.exists():
        excel_path = root / f"{dataset_name}.xlsx"
    
    if not excel_path.exists():
        # Buscar por coincidencia parcial en data/raw/ y luego raíz
        candidates = list((root / "data" / "raw").glob("*[Ee]xtorsi*n*.xlsx"))
        if not candidates:
            candidates = list(root.glob("*[Ee]xtorsi*n*.xlsx"))
        if candidates:
            excel_path = candidates[0]
        else:
            print(f"❌ No se encontró '{dataset_name}.xlsx'")
            print(f"   Buscado en: {root / 'data' / 'raw'} y {root}")
            return
    
    print(f"📂 Excel: {excel_path.name}")
    
    # Configurar ruta de salida en data/results/
    output_path = config.paths.results_dir / f"{excel_path.stem}_clasificado.xlsx"
    
    proc_cfg = config.get_processing_config()
    max_concurrent = proc_cfg.get('max_concurrent_workers', 10)
    
    asyncio.run(run_classification(
        excel_path=excel_path,
        output_path=output_path,
        max_concurrent=max_concurrent,
        auto_confirm=False
    ))


def run_pipeline(dataset_name: str, api_key: str = None, provider: str = "deepseek"):
    """Ejecuta el pipeline completo de validación."""
    
    # ── Detectar si es flujo clasificador (modo simple + v1_clasificador) ──
    processing_mode = config.get_processing_mode()
    prompt_version = config.get_prompts_version()
    
    if processing_mode == "simple" and prompt_version == "1_clasificador":
        logger.info("Detectado modo CLASIFICADOR DE EXTORSIÓN (simple + v1_clasificador)")
        _run_clasificador_pipeline(dataset_name)
        return
    
    results_run_dir = config.initialize_results_run(dataset_name)
    logger.info(f"Iniciando pipeline para dataset: {dataset_name}")
    logger.info(f"Carpeta de resultados activa: {results_run_dir}")
    paths = config.get_dataset_paths(dataset_name)
    scripts_dir = Path(__file__).resolve().parent / "pipeline"

    # Cargar módulos
    process_excel = _load_module(scripts_dir / "1_data_processor.py", "process_excel")
    prepare_excel = _load_module(scripts_dir / "1a_excel_preparer.py", "prepare_excel")
    pattern_cleaner_mod = _load_module(scripts_dir / "2_pattern_analyzer_cleaner.py")
    PatternAnalyzerCleaner = getattr(pattern_cleaner_mod, "PatternAnalyzerCleaner")
    run_validation = _load_module(scripts_dir / "4_api_validator.py", "run_validation")
    mod_lotes = _load_module(scripts_dir / "5_lotes_processor.py")
    ResultProcessor = getattr(mod_lotes, "ResultProcessor")
    error_analyzer_mod = _load_module(scripts_dir / "6_error_analyzer.py")
    ErrorAnalyzer = getattr(error_analyzer_mod, "ErrorAnalyzer")
    excel_reporter_mod = _load_module(scripts_dir / "7_excel_reporter.py")
    ExcelAnalysisGenerator = getattr(excel_reporter_mod, "ExcelAnalysisGenerator")
    excel_merge_mod = _load_module(scripts_dir / "8_excel_merge.py")
    ExcelMerger = getattr(excel_merge_mod, "ExcelMerger")

    # Nota: Paso 0 (conversión SAV→Excel) se ejecuta en get_dataset_interactively si es necesario
    
    # ── Paso 0.5: Preparar Excel (filtros + columnas nuevas) — solo complex ──
    processing_mode = config.get_processing_mode()
    input_excel = paths['raw']
    
    if processing_mode == "complex":
        logger.info("Paso 0.5: Preparando Excel (filtros P400A_C, PERSONAL_NUEVO, P424_ID)")
        if config.is_sobremuestra():
            logger.info("⚠️  MODO SOBREMUESTRA activo: separación por UBIGEO, solo analistas específicos")
        prepared_path = paths['prepared']
        prepare_excel(str(input_excel), str(prepared_path))
        input_excel = prepared_path  # El pipeline trabaja con el Excel preparado
    
    logger.info("Paso 1: Procesando archivo Excel inicial")
    processed_path = paths['processed']
    reports_dir = paths['reports_dir']
    rejected_path = reports_dir / f"rechazados_{dataset_name}.jsonl"
    
    process_excel(input_excel, processed_path, rejected_path, reports_dir)

    logger.info("Paso 2: Analizando y limpiando patrones")
    pattern_cleaner = PatternAnalyzerCleaner(dataset_name)
    pattern_cleaner.run()

    logger.info("Paso 2.5: Filtro regex + filtro por versión de prompts")
    regex_version = config.get_regex_version()
    regex_enabled = config.is_regex_enabled()

    if regex_enabled:
        regex_filter_mod = _load_module(scripts_dir / "3_regex_filter.py")
        RegexFilterProcessor = getattr(regex_filter_mod, "RegexFilterProcessor")
        regex_processor = RegexFilterProcessor(dataset_name, regex_version)
        regex_processor.process()
    else:
        logger.info("Filtro regex inactivo según config.yaml. Se omite este paso.")

    logger.info("Paso 3: Validando datos con API")
    config.create_dataset_structure(dataset_name)
    validation_completed = run_validation(dataset_name, provider=provider, auto_confirm=False, show_header=True, api_key=api_key)
    
    if not validation_completed:
        logger.warning("Pipeline cancelado por el usuario o error en validación")
        print("\n" + "="*80)
        print("❌ Pipeline cancelado. No se ejecutarán scripts posteriores.")
        print("="*80)
        return

    logger.info("Paso 4: Unificando resultados de lotes")
    lotes_dir = paths['lotes_dir']
    if lotes_dir.exists() and any(lotes_dir.glob("*.jsonl")):
        processor = ResultProcessor(dataset_name)
        processor.process()
    else:
        print(f"No hay lotes en {lotes_dir}. Se omite unificación.")

    logger.info("Paso 5: Analizando errores y casos problemáticos")
    analyzer = ErrorAnalyzer(dataset_name)
    analysis_results = analyzer.run_analysis()
    
    print("\n" + "="*80)
    print("REVISION DE ERRORES COMPLETADA")
    print("="*80)
    print(f"Casos problemáticos encontrados: {analysis_results['problematic_cases']}")
    print(f"Total de registros procesados: {analysis_results['total_records']}")
    
    if analysis_results['problematic_cases'] > 0:
        print(f"\nAdvertencia: Se encontraron {analysis_results['problematic_cases']} casos problemáticos.")
        print("Los archivos de error están guardados en la carpeta 'Errores' del dataset.")

    logger.info("Paso 6: Generando reportes Excel")
    try:
        gen = ExcelAnalysisGenerator(dataset_name)
        gen.generate_excel()
    except Exception as e:
        logger.error(f"Error generando Excel de análisis: {e}")
        print(f"Aviso: no se pudo generar Excel de análisis: {e}")
    
    logger.info("Paso 7: Fusionando resultados con Excel original")
    merge_output_folder = None  # carpeta timestamped creada por el merge
    try:
        # Intentar usar R primero (mucho más rápido)
        run_r_script = getattr(excel_merge_mod, "run_r_script", None)
        r_result = run_r_script() if run_r_script else False
        if r_result and r_result is not False:
            # r_result es el Path de la carpeta de entrega (o True si no se capturó)
            from pathlib import Path as _Path
            if isinstance(r_result, _Path):
                merge_output_folder = r_result
            logger.info("Merge completado usando R")
        else:
            # Fallback a Python
            merger = ExcelMerger(dataset_name)
            stats = merger.process()
            
            # Validar que se retornaron estadísticas válidas
            if stats and isinstance(stats, dict):
                merger.print_report(stats)
                output_file = stats.get('output_file')
                if output_file:
                    merge_output_folder = Path(output_file).parent
                logger.info(f"Merge completado. Archivo final: {output_file or 'desconocida'}")
            else:
                logger.error("process() retornó estadísticas inválidas")
                print("Aviso: no se pudo validar las estadísticas de fusión")
    except Exception as e:
        logger.error(f"Error fusionando con Excel original: {e}")
        print(f"Aviso: no se pudo fusionar con Excel original: {e}")

    # ── Paso 8: Separación por ODEI (solo complex) ────────────────────────
    if processing_mode == "complex":
        logger.info("Paso 8: Separando Excel por ODEI / Analista")
        try:
            separador_mod = _load_module(scripts_dir / "10_separador_odei.py")
            run_separation = getattr(separador_mod, "run_separation")
            output_folder = run_separation(dataset_name, output_folder=merge_output_folder)
            logger.info(f"Separación completada. Entrega en: {output_folder}")
        except Exception as e:
            logger.error(f"Error en separación por ODEI: {e}")
            print(f"Aviso: no se pudo separar por ODEI: {e}")


def _api_key_preflight_error_kind(error: Exception) -> str:
    """Clasifica el fallo del pre-flight de API: auth, red o desconocido."""
    error_str = str(error).lower()
    auth_markers = (
        "401", "403", "unauthorized", "authentication", "invalid api key",
        "incorrect api key", "invalid_api_key", "permission denied",
    )
    if any(marker in error_str for marker in auth_markers):
        return "auth"
    network_markers = (
        "timeout", "timed out", "time out", "connection", "connect",
        "network", "unreachable", "refused", "dns", "ssl", "handshake",
    )
    if any(marker in error_str for marker in network_markers):
        return "network"
    return "unknown"


def get_api_key() -> str:
    """Valida y retorna la API key configurada."""
    env_file = project_root / ".env"
    if not env_file.exists():
        print("\n❌ ERROR: No se encontró el archivo .env en la raíz del proyecto")
        print(f"   Ruta esperada: {env_file}")
        print("   1. Copia .env.example → .env")
        print("   2. Asigna DEEPSEEK_API_KEY=sk-...")
        print("   3. Vuelve a ejecutar python -m src.main")
        sys.exit(1)

    try:
        api_key = config.get_api_key("deepseek")
    except ValueError as exc:
        print(str(exc))
        sys.exit(1)

    if api_key == "sk-reemplazar_con_tu_clave_real":
        print("\n❌ ERROR: API_KEY no está configurada en .env")
        print("   1. Abre el archivo .env en la raíz del proyecto")
        print("   2. Reemplaza el valor placeholder con tu clave real")
        print("   3. Guarda el archivo y vuelve a ejecutar")
        sys.exit(1)

    if not api_key or len(api_key) < 20:
        print("\n❌ ERROR: API_KEY vacía o inválida en .env")
        print("   Las claves de API deben tener al menos 20 caracteres")
        sys.exit(1)

    if not api_key.startswith("sk-"):
        print("\n❌ ERROR: API_KEY tiene formato inválido")
        print("   Las claves deben comenzar con 'sk-'")
        print(f"   Tu clave comienza con: {api_key[:5]}...")
        sys.exit(1)

    import re
    if not re.match(r'^sk-[a-zA-Z0-9\-]+$', api_key):
        print("\n❌ ERROR: API_KEY contiene caracteres inválidos")
        print("   Solo se permiten letras, números y guiones")
        sys.exit(1)

    from openai import OpenAI
    last_error = None
    for attempt, timeout_seconds in enumerate((8.0, 20.0), start=1):
        try:
            test_client = OpenAI(
                api_key=api_key,
                base_url=config.api.base_url,
                timeout=timeout_seconds,
            )
            test_client.models.list()
            print("✓ API Key validada correctamente (pre-flight OK)")
            return api_key
        except Exception as exc:
            last_error = exc
            kind = _api_key_preflight_error_kind(exc)
            if kind == "auth":
                print("\n❌ ERROR: API_KEY rechazada por el servidor")
                print("   La clave tiene formato válido pero el servidor la rechazó (401/403).")
                print("   Corrige DEEPSEEK_API_KEY en .env antes de consumir registros en la API.")
                print(f"   Detalle: {str(exc)[:120]}")
                print("   Diagnóstico: python src/validation/diagnostico_api.py")
                sys.exit(1)
            if kind == "network" and attempt < 2:
                continue
            break

    if last_error is not None and _api_key_preflight_error_kind(last_error) == "network":
        print("\n⚠️  Advertencia: pre-flight de API no respondió (timeout o red)")
        print("   El formato de la clave es válido; no se pudo confirmar con el servidor.")
        print("   Si el paso 3 falla con 401, revisa DEEPSEEK_API_KEY y ejecuta:")
        print("   python src/validation/diagnostico_api.py")
        return api_key

    print("\n❌ ERROR: No se pudo validar la API key antes de iniciar el pipeline")
    print(f"   Detalle: {str(last_error)[:120]}")
    print("   Ejecuta: python src/validation/diagnostico_api.py")
    sys.exit(1)


def get_dataset_interactively() -> str:
    """Obtiene y valida el dataset configurado. Convierte SAV a Excel si es necesario."""
    current_dataset = config.default_dataset_name
    raw_dir = config.paths.raw_data_dir

    # Si config aún no auto-detectó el nombre (subcarpeta vacía al arrancar),
    # escanear en tiempo de ejecución para encontrar el primer SAV disponible
    if not raw_dir.exists():
        print(f"\nERROR: La carpeta configurada no existe: {raw_dir}")
        print(f"Crea la carpeta y coloca el archivo SAV dentro.")
        sys.exit(1)

    sav_files = sorted(
        f for f in raw_dir.iterdir()
        if f.is_file() and f.suffix.lower() == '.sav'
    )
    if sav_files and sav_files[0].stem.lower() != current_dataset.lower():
        # El SAV real tiene otro nombre: sincronizar
        current_dataset = sav_files[0].stem
        config.default_dataset_name = current_dataset

    excel_file = _find_raw_dataset_file(raw_dir, current_dataset, ('.xlsx', '.xls'))
    sav_file   = _find_raw_dataset_file(raw_dir, current_dataset, ('.sav',))
    target_excel_file = raw_dir / f"{current_dataset}.xlsx"

    # PRIORIDAD: Si existen ambos (SAV y Excel), usa Excel (ya procesado)
    if excel_file is not None and sav_file is not None and excel_file.exists() and sav_file.exists():
        logger.info(f"Detectados SAV y Excel. Priorizando Excel (ya procesado)")
        print(f"\n✓ Encontrados {current_dataset}.sav y {current_dataset}.xlsx en {raw_dir}")
        print(f"  → Usando Excel (SAV ya convertido)")

    # Paso 0: Si existe SAV pero NO Excel, convertirlo
    elif sav_file is not None and sav_file.exists() and (excel_file is None or not excel_file.exists()):
        logger.info(f"Paso 0: Detectado archivo SAV, convirtiendo a Excel (con filtrado)")
        scripts_dir = Path(__file__).resolve().parent / "pipeline"
        convert_sav_to_excel = _load_module(scripts_dir / "0_sav_converter.py", "convert_sav_to_excel")
        try:
            excel_file = convert_sav_to_excel(sav_file, target_excel_file)
            logger.info(f"Conversión SAV completada: {excel_file.name}")
        except Exception as e:
            print(f"\n❌ ERROR: No se pudo convertir archivo SAV: {e}")
            sys.exit(1)

    # Verificar que existe el archivo Excel
    if excel_file is None or not excel_file.exists():
        all_files = sorted(
            f for f in raw_dir.iterdir()
            if f.is_file() and f.suffix.lower() in {'.xlsx', '.xls', '.sav'}
        )
        if not all_files:
            print(f"\nERROR: No hay archivos Excel ni SAV en {raw_dir}")
            sys.exit(1)
        print(f"\nERROR: No se encontró '{current_dataset}.xlsx' o '{current_dataset}.sav' en {raw_dir}")
        print(f"\nArchivos disponibles:")
        for i, f in enumerate(all_files, 1):
            ftype = "SAV" if f.suffix.lower() == ".sav" else "Excel"
            print(f"   {i}. {f.stem} ({ftype})")
        print(f"\nRevisa 'raw_subfolder' en config.yaml")
        sys.exit(1)

    return current_dataset


def main():
    """Punto de entrada principal."""
    print("=" * 80)
    print("PIPELINE DE VALIDACION DE DELITOS")
    print("=" * 80)
    
    try:
        api_key = get_api_key()
        dataset_name = get_dataset_interactively()
        
        print("\nIniciando pipeline...\n")
        run_pipeline(dataset_name, api_key)
        
    except KeyboardInterrupt:
        print("\n\n⏸️ Proceso cancelado por el usuario.")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ ERROR CRÍTICO: {str(e)}")
        print("   Por favor, corrige el problema y vuelve a ejecutar.")
        sys.exit(1)


if __name__ == "__main__":
    main()


