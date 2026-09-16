#!/usr/bin/env python3
"""
Gestor de Configuración Centralizado
Jerarquía de carga:
1. Variables de entorno (desde .env o sistema)
2. Archivo config.yaml (si existe y PyYAML instalado)
3. Valores por defecto en este archivo (fallback)
"""

import os
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Optional

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

try:
    import yaml  # type: ignore
except Exception:
    yaml = None

# Cargar variables de entorno desde .env si existe
if load_dotenv:
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if env_file.exists():
        load_dotenv(env_file, override=True)  # override=True fuerza actualización
    else:
        load_dotenv(override=True)  # Fallback a búsqueda automática


RESULTS_RUN_DIR_ENV_VAR = "ENAPRES_RESULTS_RUN_DIR"


# ============================================================================
# Defaults si config.yaml no existe o no se lee.

@dataclass
class APIConfig:
    """Defaults si config.yaml no esta disponible."""
    model_name: str = "deepseek-v4-flash"
    base_url: str = "https://api.deepseek.com/v1"
    temperature: float = 0.2
    max_tokens: int = 512
    top_p: float = 0.95
    timeout: int = 30
    max_retries: int = 1
    retry_delay: int = 30


@dataclass
class ProcessingConfig:
    """Defaults si config.yaml no esta disponible."""
    save_every: int = 10
    batch_size: int = 100
    max_concurrent_workers: int = 10
    memory_cleanup_every: int = 2
    pattern_min_count: int = 5
    pattern_min_percent: float = 2.0
    words_to_skip: list = field(default_factory=list)


@dataclass
class DataProcessingConfig:
    """Modo de procesamiento (complex/simple)."""
    mode: str = "complex"              # "complex" o "simple"
    
    # COMPLEX mode
    complex_id_components: list = None
    complex_text_column: str = "OBS_400A"
    complex_code_column: str = "P424_ID"
    complex_crime_indicator_column: str = "P424"
    complex_crime_indicator_value: int = 1
    
    # SIMPLE mode
    simple_id_column: str = "ID"
    simple_code_column: Optional[str] = None
    simple_text_column: str = "DESCRIPCION1"
    
    def __post_init__(self):
        if self.complex_id_components is None:
            self.complex_id_components = ["HOGAR", "P201", "ID", "P424_ID"]

@dataclass
class PromptsConfig:
    """Configuración de prompts - Selección de versión"""
    version: str = "1"                 # Versión de prompts: "1" o "2"


@dataclass
class AnalystFilterConfig:
    """Filtro situacional para procesar solo observaciones de un analista."""
    enabled: bool = False
    analyst: str = "ALL"
    sobremuestra: bool = False  # true = separación por UBIGEO, solo analistas asignados
    ubigeo_column: str = "UBIGEO" # columna a usar en caso de sobremuestra


@dataclass
class PathConfig:
    """Rutas del proyecto - Se crean automáticamente si no existen"""
    project_root: Path
    data_dir: Path
    raw_data_dir: Path
    processed_data_dir: Path
    results_dir: Path

    def __post_init__(self):
        for path_attr in [
            'data_dir', 'raw_data_dir', 'processed_data_dir',
            'results_dir'
        ]:
            path = getattr(self, path_attr)
            path.mkdir(parents=True, exist_ok=True)


# ============================================================================
# GESTOR DE CONFIGURACIÓN
# ============================================================================

class ConfigManager:
    
    def __init__(self, project_root: Optional[Path] = None):
        if project_root is None:
            project_root = Path(__file__).resolve().parents[2]
        
        # Inicializar rutas
        self.paths = PathConfig(
            project_root=project_root,
            data_dir=project_root / "data",
            raw_data_dir=project_root / "data" / "raw",
            processed_data_dir=project_root / "data" / "processed",
            results_dir=project_root / "data" / "results",
        )
        
        # Inicializar configuraciones con valores por defecto
        self.api = APIConfig()
        self.processing = ProcessingConfig()
        self.data_processing = DataProcessingConfig()
        self.prompts = PromptsConfig()
        self.analyst_filter = AnalystFilterConfig()
        
        # Dataset por defecto (fallback final)
        self.default_dataset_name = os.getenv("DATASET_NAME", "DATASET_EJEMPLO")
        self._active_results_run_dirs: Dict[str, Path] = {}
        self._raw_yaml = {}  # Inicializado vacío; se puebla con _load_yaml_config
        
        # Cargar y sobrescribir desde config.yaml (si existe)
        self._load_yaml_config(project_root / "config.yaml")
    
    def reload(self):
        """Recarga config.yaml para obtener valores actualizados"""
        yaml_path = self.paths.project_root / "config.yaml"
        self._load_yaml_config(yaml_path)

    def _load_yaml_config(self, yaml_path: Path):
        """Carga configuración desde config.yaml y sobrescribe valores por defecto"""
        
        if yaml is None:
            print("⚠️  ADVERTENCIA: PyYAML no instalado. Ejecuta: pip install PyYAML")
            print("   Usando configuración por defecto.")
            return
        
        if not yaml_path.exists():
            print(f"⚠️  ADVERTENCIA: No se encontró {yaml_path}")
            print("   Usando configuración por defecto.")
            return
        
        try:
            with open(yaml_path, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
            
            self._raw_yaml = data
            
            # Sobrescribir dataset_name (compatibilidad con configs antiguas)
            if 'dataset_name' in data:
                self.default_dataset_name = str(data['dataset_name'])

            # Sobrescribir raw_data_dir según subcarpeta configurada y
            # auto-detectar dataset_name desde el SAV que esté dentro
            if 'raw_subfolder' in data:
                subfolder = str(data['raw_subfolder']).strip('/')
                if subfolder:
                    subdir = self.paths.project_root / "data" / "raw" / subfolder
                    self.paths.raw_data_dir = subdir
                    # Auto-detectar dataset_name solo si no fue declarado explícitamente
                    if 'dataset_name' not in data:
                        try:
                            if subdir.exists():
                                sav_files = sorted(
                                    f for f in subdir.iterdir()
                                    if f.is_file() and f.suffix.lower() == '.sav'
                                )
                                if sav_files:
                                    self.default_dataset_name = sav_files[0].stem
                        except Exception:
                            pass
            
            # Sobrescribir configuración de API
            api_cfg = data.get('api', {})
            for k, v in api_cfg.items():
                if hasattr(self.api, k):
                    setattr(self.api, k, v)
            # Compatibilidad legacy: bloque model.name (deprecado)
            model_cfg = data.get('model', {})
            if model_cfg.get('name') and not api_cfg.get('model_name'):
                self.api.model_name = str(model_cfg['name'])
            
            # Sobrescribir configuración de procesamiento
            proc_cfg = data.get('processing', {})
            for k, v in proc_cfg.items():
                if hasattr(self.processing, k):
                    setattr(self.processing, k, v)
            
            # Sobrescribir configuración de data processing (COMPLEX/SIMPLE)
            # Soporta tanto 'processing_mode' (top-level) como 'data_processing.mode'
            if 'processing_mode' in data:
                self.data_processing.mode = str(data['processing_mode'])
            
            dp_cfg = data.get('data_processing', {})
            if 'mode' in dp_cfg:
                self.data_processing.mode = dp_cfg['mode']
            
            if 'complex' in dp_cfg:
                complex_cfg = dp_cfg['complex']
                if 'id_components' in complex_cfg:
                    self.data_processing.complex_id_components = complex_cfg['id_components']
                if 'excel_text_column' in complex_cfg:
                    self.data_processing.complex_text_column = complex_cfg['excel_text_column']
                if 'excel_code_column' in complex_cfg:
                    self.data_processing.complex_code_column = complex_cfg['excel_code_column']
                if 'crime_indicator_column' in complex_cfg:
                    self.data_processing.complex_crime_indicator_column = complex_cfg['crime_indicator_column']
                if 'crime_indicator_value' in complex_cfg:
                    self.data_processing.complex_crime_indicator_value = complex_cfg['crime_indicator_value']
            
            if 'simple' in dp_cfg:
                simple_cfg = dp_cfg['simple']
                if 'id_column' in simple_cfg:
                    self.data_processing.simple_id_column = simple_cfg['id_column']
                if 'code_column' in simple_cfg:
                    self.data_processing.simple_code_column = simple_cfg['code_column']
                if 'text_column' in simple_cfg:
                    self.data_processing.simple_text_column = simple_cfg['text_column']
            
            # Sobrescribir configuración de prompts
            prompts_cfg = data.get('prompts', {})
            if 'version' in prompts_cfg:
                self.prompts.version = str(prompts_cfg['version'])

            # Filtro situacional por analista (pre-IA)
            analyst_cfg = data.get('analyst_filter', {}) or {}
            if 'enabled' in analyst_cfg:
                self.analyst_filter.enabled = bool(analyst_cfg['enabled'])
            if 'analyst' in analyst_cfg and analyst_cfg['analyst'] is not None:
                self.analyst_filter.analyst = str(analyst_cfg['analyst'])
            if 'ubigeo_column' in analyst_cfg and analyst_cfg['ubigeo_column']:
                self.analyst_filter.ubigeo_column = str(analyst_cfg['ubigeo_column'])

            # Flag de sobremuestra (se puede declarar aquí o en top-level)
            self.analyst_filter.sobremuestra = bool(
                data.get('sobremuestra', False)
                or analyst_cfg.get('sobremuestra', False)
            )
        
        except Exception as e:
            print(f"❌ ERROR leyendo config.yaml: {e}")
            print("   Usando configuración por defecto.")
            import traceback
            traceback.print_exc()
    
    
    # ========================================================================
    # MÉTODOS DE API
    # ========================================================================
    def get_api_key(self, provider: str = "deepseek") -> str:
        env_var = f"{provider.upper()}_API_KEY"
        api_key = os.getenv(env_var)
        if api_key:
            return api_key

        # Mensaje de error detallado
        env_file = Path(__file__).resolve().parents[2] / ".env"
        raise ValueError(
            f"\n❌ ERROR: No se encontró {env_var}\n"
            f"   Buscó en: {env_file}\n"
            f"   Asegúrate de que existe el archivo .env en la raíz del proyecto\n"
            f"   y que contiene: {env_var}=tu_clave_aqui"
        )

    def setup_api_client(self, provider: str = "deepseek"):
        import openai  # lazy import
        api_key = self.get_api_key(provider)
        if provider == "deepseek":
            client = openai.OpenAI(api_key=api_key, base_url=self.api.base_url)
        elif provider == "openai":
            client = openai.OpenAI(api_key=api_key)
        else:
            raise ValueError(f"Proveedor no soportado: {provider}")
        return client

    # ========================================================================
    # MÉTODOS DE RUTAS
    # ========================================================================

    def _matches_results_dir_to_dataset(self, results_dir: Path, dataset_name: str) -> bool:
        """Valida que una carpeta de resultados corresponda al dataset."""
        dir_name = results_dir.name
        return dir_name == dataset_name or dir_name.startswith(f"{dataset_name}_")

    def find_latest_results_run_dir(self, dataset_name: str) -> Optional[Path]:
        """Busca la carpeta de resultados con timestamp más reciente para un dataset."""
        candidates = sorted(
            path for path in self.paths.results_dir.glob(f"{dataset_name}_*")
            if path.is_dir()
        )
        return candidates[-1] if candidates else None

    def get_active_results_dir(self, dataset_name: str) -> Path:
        """Retorna la carpeta de resultados activa del dataset.

        Prioridad:
        1. Carpeta inicializada en el proceso actual
        2. Variable de entorno compartida entre procesos del pipeline
        3. Última carpeta timestamped existente
        4. Carpeta plana legada data/results/{dataset}
        """
        cached_dir = self._active_results_run_dirs.get(dataset_name)
        if cached_dir is not None:
            return cached_dir

        env_dir = os.getenv(RESULTS_RUN_DIR_ENV_VAR, "").strip()
        if env_dir:
            env_path = Path(env_dir)
            if self._matches_results_dir_to_dataset(env_path, dataset_name):
                self._active_results_run_dirs[dataset_name] = env_path
                return env_path

        latest_run_dir = self.find_latest_results_run_dir(dataset_name)
        if latest_run_dir is not None:
            self._active_results_run_dirs[dataset_name] = latest_run_dir
            return latest_run_dir

        return self.paths.results_dir / dataset_name

    def initialize_results_run(self, dataset_name: str) -> Path:
        """Crea y fija una carpeta única de resultados para la ejecución actual."""
        env_dir = os.getenv(RESULTS_RUN_DIR_ENV_VAR, "").strip()
        if env_dir:
            env_path = Path(env_dir)
            if self._matches_results_dir_to_dataset(env_path, dataset_name):
                env_path.mkdir(parents=True, exist_ok=True)
                self._active_results_run_dirs[dataset_name] = env_path
                return env_path

        now = datetime.now()
        timestamp = f"{now.day}{now.month:02d}{now.year}_{now.hour:02d}{now.minute:02d}"
        base_dir = self.paths.results_dir / f"{dataset_name}_{timestamp}"
        candidate = base_dir

        counter = 1
        while candidate.exists():
            candidate = self.paths.results_dir / f"{base_dir.name}_{counter}"
            counter += 1

        candidate.mkdir(parents=True, exist_ok=True)
        os.environ[RESULTS_RUN_DIR_ENV_VAR] = str(candidate)
        self._active_results_run_dirs[dataset_name] = candidate
        return candidate
    
    def get_dataset_paths(self, dataset_name: str) -> Dict[str, Path]:
        """Retorna todas las rutas relacionadas con un dataset específico"""
        dataset_processed_dir = self.paths.processed_data_dir / dataset_name
        results_dir = self.get_active_results_dir(dataset_name)

        return {
            'raw': self.paths.raw_data_dir / f"{dataset_name}.xlsx",
            'prepared': dataset_processed_dir / f"prepared_{dataset_name}.xlsx",
            'dataset_dir': dataset_processed_dir,
            'processed_dir': dataset_processed_dir,  # Alias para compatibilidad
            'processed': dataset_processed_dir / f"procesado_{dataset_name}.jsonl",
            'clean': dataset_processed_dir / f"Sprocesado_{dataset_name}.jsonl",
            'filtered': dataset_processed_dir / f"Sfiltrado_{dataset_name}.jsonl",  # Post-regex filter
            'reports_dir': dataset_processed_dir / "reports",
            'results_dir': results_dir,
            'lotes_dir': results_dir / "Lotes",
            'sin_delito': results_dir / "Lotes" / "sin_delito_regex.jsonl",
            'no_corresponde': results_dir / "Lotes" / "no_corresponde_version.jsonl",
            'anidado': results_dir / f"anidado_{dataset_name}.jsonl",
            'desanidado': results_dir / f"desanidado_{dataset_name}.jsonl",
            'errores_dir': results_dir / "Errores",
        }

    def validate_dataset_paths(self, dataset_name: str) -> Dict[str, bool]:
        """
        Valida rutas y permisos para un dataset

        Returns:
            Dict con resultados de validación
        """
        import os
        import stat

        paths = self.get_dataset_paths(dataset_name)
        validation_results = {}

        # Validar archivo raw
        raw_path = paths['raw']
        if not raw_path.exists():
            validation_results['raw_exists'] = False
            validation_results['raw_error'] = f"Archivo no encontrado: {raw_path}"
        else:
            validation_results['raw_exists'] = True
            # Verificar permisos de lectura
            if not os.access(raw_path, os.R_OK):
                validation_results['raw_readable'] = False
                validation_results['raw_error'] = "Sin permisos de lectura"
            else:
                validation_results['raw_readable'] = True
                # Verificar tamaño
                size_mb = raw_path.stat().st_size / (1024 * 1024)
                validation_results['raw_size_mb'] = round(size_mb, 2)

        # Validar directorios de escritura
        write_dirs = ['dataset_dir', 'reports_dir', 'results_dir', 'lotes_dir', 'errores_dir']
        for dir_key in write_dirs:
            dir_path = paths[dir_key]
            try:
                dir_path.mkdir(parents=True, exist_ok=True)
                # Verificar permisos de escritura
                if not os.access(dir_path, os.W_OK):
                    validation_results[f'{dir_key}_writable'] = False
                    validation_results[f'{dir_key}_error'] = "Sin permisos de escritura"
                else:
                    validation_results[f'{dir_key}_writable'] = True
            except Exception as e:
                validation_results[f'{dir_key}_writable'] = False
                validation_results[f'{dir_key}_error'] = str(e)

        # Verificar espacio en disco
        try:
            import shutil
            total, used, free = shutil.disk_usage(self.paths.project_root)
            free_gb = free / (1024 ** 3)
            validation_results['disk_space_free_gb'] = round(free_gb, 2)
            validation_results['disk_space_sufficient'] = free_gb > 1.0  # Al menos 1GB libre
        except Exception as e:
            validation_results['disk_space_error'] = str(e)

        return validation_results

    def print_dataset_validation(self, dataset_name: str) -> bool:
        """
        Imprime resultados de validación de dataset

        Returns:
            True si todas las validaciones pasaron
        """
        results = self.validate_dataset_paths(dataset_name)

        print("\n" + "="*80)
        print("VALIDACIÓN DE DATASET")
        print("="*80)
        print(f"\nDataset: {dataset_name}")

        all_valid = True

        # Archivo raw
        print(f"\n📄 Archivo de entrada:")
        if results.get('raw_exists'):
            print(f"   ✓ Existe")
            if results.get('raw_readable'):
                print(f"   ✓ Legible ({results.get('raw_size_mb', 0)} MB)")
            else:
                print(f"   ❌ {results.get('raw_error', 'No legible')}")
                all_valid = False
        else:
            print(f"   ❌ {results.get('raw_error', 'No encontrado')}")
            all_valid = False

        # Directorios
        print(f"\n📁 Directorios de salida:")
        write_dirs = ['dataset_dir', 'reports_dir', 'results_dir', 'lotes_dir', 'errores_dir']
        for dir_key in write_dirs:
            if results.get(f'{dir_key}_writable'):
                print(f"   ✓ {dir_key}")
            else:
                error_msg = results.get(f'{dir_key}_error', 'No escribible')
                print(f"   ❌ {dir_key}: {error_msg}")
                all_valid = False

        # Espacio en disco
        print(f"\n💾 Espacio en disco:")
        if 'disk_space_free_gb' in results:
            free_gb = results['disk_space_free_gb']
            sufficient = results.get('disk_space_sufficient', False)
            status = "✓" if sufficient else "⚠️"
            print(f"   {status} Espacio libre: {free_gb} GB")
            if not sufficient:
                print(f"      Advertencia: Se recomienda al menos 1 GB libre")
        else:
            print(f"   ⚠️  No se pudo verificar: {results.get('disk_space_error', 'Unknown')}")

        print("="*80)

        return all_valid

    def create_dataset_structure(self, dataset_name: str):
        paths = self.get_dataset_paths(dataset_name)
        paths['dataset_dir'].mkdir(parents=True, exist_ok=True)
        paths['reports_dir'].mkdir(parents=True, exist_ok=True)
        paths['results_dir'].mkdir(parents=True, exist_ok=True)
        paths['lotes_dir'].mkdir(parents=True, exist_ok=True)
        paths['errores_dir'].mkdir(parents=True, exist_ok=True)
        return paths
    
    # ========================================================================
    # MÉTODOS DE CONFIGURACIÓN DE PROCESAMIENTO DE DATOS
    # ========================================================================
    
    def get_processing_mode(self) -> str:
        """Retorna el modo de procesamiento: 'complex' o 'simple'"""
        return self.data_processing.mode
    
    def get_prompts_version(self) -> str:
        """Retorna la versión de prompts a usar: '1', '2' o '3'"""
        return self.prompts.version
        
    def get_regex_version(self) -> str:
        """Retorna la versión del filtro regex configurada."""
        return str(self._raw_yaml.get('regex', {}).get('version', '1'))
        
    def is_regex_enabled(self) -> bool:
        """Retorna si el filtro regex está habilitado en config."""
        return bool(self._raw_yaml.get('regex', {}).get('enabled', False))

    def get_version_definition_codes(self) -> set:
        """Retorna los códigos P424_ID válidos de la versión de prompts seleccionada.
        
        Estos códigos son las llaves del diccionario 'definitions' en el config.yaml
        de la versión activa. Se usa para filtrar qué delitos enviar a la API.
        """
        from src.prompts.crime_validation_prompts import get_knowledge_base
        kb = get_knowledge_base(self.prompts.version)
        return kb.get_definition_codes()
    
    def get_processing_config(self) -> dict:
        """Retorna la configuración completa según el modo actual"""
        mode = self.data_processing.mode
        
        config_dict = {
            'mode': mode,
            'processing_mode': mode,  # Para compatibilidad con scripts existentes
            # Configuración general de procesamiento (batching/concurrencia)
            'batch_size': self.processing.batch_size,
            'max_concurrent_workers': self.processing.max_concurrent_workers,
        }
        
        if mode == "complex":
            config_dict.update({
                'id_components': self.data_processing.complex_id_components,
                'text_column': self.data_processing.complex_text_column,
                'code_column': self.data_processing.complex_code_column,
                'crime_indicator_column': self.data_processing.complex_crime_indicator_column,
                'crime_indicator_value': self.data_processing.complex_crime_indicator_value,
            })
        else:  # simple
            config_dict.update({
                'id_column': self.data_processing.simple_id_column,
                'code_column': self.data_processing.simple_code_column,
                'text_column': self.data_processing.simple_text_column,
            })
        
        return config_dict

    def get_analyst_filter_config(self) -> dict:
        """Retorna configuración normalizada del filtro situacional por analista."""
        analyst = (self.analyst_filter.analyst or "ALL").strip()
        if not analyst:
            analyst = "ALL"

        return {
            'enabled': bool(self.analyst_filter.enabled),
            'analyst': analyst.upper(),
            'sobremuestra': bool(self.analyst_filter.sobremuestra),
            'ubigeo_column': self.analyst_filter.ubigeo_column,
        }

    def is_sobremuestra(self) -> bool:
        """Retorna True si el dataset actual es de sobremuestra (CAP400ASC)."""
        return bool(self.analyst_filter.sobremuestra)


# ============================================================================
# INSTANCIA GLOBAL
# ============================================================================
# Esta instancia se importa en todos los scripts

config = ConfigManager()
