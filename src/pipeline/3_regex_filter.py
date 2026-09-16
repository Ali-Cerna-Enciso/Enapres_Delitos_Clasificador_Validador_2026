#!/usr/bin/env python3
# © Ali Cerna Enciso
"""Pre-filtrado regex ("no victima") antes de la API. Separa sin-delito y no-corresponde."""

import os
import re
import json
import sys
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Tuple, Optional

import yaml

project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

from src.config.config_manager import config
from src.utils import get_project_logger

logger = get_project_logger(__name__)


class RegexFilter:
    """Filtra observaciones usando patrones regex configurados."""
    
    def __init__(self, regex_version: str = "1"):
        self.regex_version = regex_version
        self.patterns: List[Dict] = []
        self.manual_response: Dict = {}
        self.settings: Dict = {}
        
        self._load_regex_config()
    
    def _load_regex_config(self):
        """Carga la configuración de regex desde el archivo YAML."""
        regex_config_path = project_root / "src" / "regex" / "versions" / f"v{self.regex_version}" / "config.yaml"
        
        if not regex_config_path.exists():
            raise FileNotFoundError(f"No se encontró config de regex: {regex_config_path}")
        
        with open(regex_config_path, 'r', encoding='utf-8') as f:
            regex_config = yaml.safe_load(f)
        
        self.manual_response = regex_config.get('manual_response', {
            'codigo_ia': '',
            'respuesta_ia': 'declaró que no hay delitos'
        })
        
        self.settings = regex_config.get('settings', {
            'case_insensitive': True,
            'match_any': True,
            'log_matches': True
        })
        
        # Compilar patrones
        flags = re.IGNORECASE if self.settings.get('case_insensitive', True) else 0
        
        for pattern_def in regex_config.get('patterns', []):
            try:
                compiled = re.compile(pattern_def['pattern'], flags)
                self.patterns.append({
                    'name': pattern_def.get('name', 'unknown'),
                    'pattern': compiled,
                    'description': pattern_def.get('description', '')
                })
            except re.error as e:
                logger.warning(f"Error compilando patrón '{pattern_def.get('name')}': {e}")
        
        logger.info(f"Cargados {len(self.patterns)} patrones regex (versión {self.regex_version})")
    
    def matches(self, text: str) -> Tuple[bool, Optional[str]]:
        """
        Verifica si el texto coincide con algún patrón.
        
        Returns:
            Tuple[bool, Optional[str]]: (coincide, nombre_patron)
        """
        for pattern_info in self.patterns:
            if pattern_info['pattern'].search(text):
                return True, pattern_info['name']
        return False, None


class RegexFilterProcessor:
    """Procesador principal del filtro regex + filtro por versión de prompts."""
    
    def __init__(self, dataset_name: str, regex_version: str = "1"):
        self.dataset_name = dataset_name
        self.dataset_paths = config.get_dataset_paths(dataset_name)
        self.regex_filter = RegexFilter(regex_version)
        
        # Cargar códigos válidos de la versión de prompts seleccionada
        self.valid_codes = config.get_version_definition_codes()
        prompt_version = config.get_prompts_version()
        logger.info(
            f"Códigos válidos de la versión V{prompt_version}: "
            f"{len(self.valid_codes)} códigos (lista completa en paso R si aplica)"
        )
        
        # Estadísticas
        self.stats = {
            'total_records': 0,
            'filtered_no_crime': 0,
            'filtered_no_corresponde': 0,
            'passed_to_api': 0,
            'pattern_counts': {}
        }
    
    def process(self) -> Tuple[Path, Path]:
        """
        Procesa el archivo JSONL y genera tres salidas:
        1. Registros filtrados para la API (pasan regex Y tienen al menos un código válido)
        2. Registros "sin delito" (capturados por regex)
        3. Registros "no corresponde" (todos sus P424_ID están fuera de la versión)
        
        Returns:
            Tuple[Path, Path]: (ruta_api, ruta_sin_delito)
        """
        # Verificar archivo de entrada
        input_file = self.dataset_paths['clean']
        if not input_file.exists():
            raise FileNotFoundError(f"No existe archivo procesado: {input_file}")
        
        # Crear rutas de salida
        output_dir = self.dataset_paths['processed_dir']
        
        # Archivo filtrado para la API (reemplaza al original para el pipeline)
        api_output = output_dir / f"Sfiltrado_{self.dataset_name}.jsonl"
        
        # Archivo de registros "sin delito" (formato compatible con lotes)
        no_crime_output = self.dataset_paths['results_dir'] / "Lotes" / "sin_delito_regex.jsonl"
        no_crime_output.parent.mkdir(parents=True, exist_ok=True)
        
        # Archivo de registros "no corresponde" (P424_ID fuera de versión)
        no_corresponde_output = self.dataset_paths['results_dir'] / "Lotes" / "no_corresponde_version.jsonl"
        
        records_for_api = []
        records_no_crime = []
        records_no_corresponde = []
        
        prompt_version = config.get_prompts_version()
        
        print(f"\n{'='*60}")
        print(f"🔍 FILTRO REGEX + VERSIÓN - Pre-procesamiento")
        print(f"{'='*60}")
        print(f"📂 Entrada: {input_file.name}")
        print(f"📂 Salida API: {api_output.name}")
        print(f"📂 Salida Sin Delito: {no_crime_output.name}")
        print(f"📂 Salida No Corresponde: {no_corresponde_output.name}")
        print(
            f"📋 Versión prompts: V{prompt_version} → "
            f"{len(self.valid_codes)} códigos válidos según definitions"
        )
        print(f"{'='*60}\n")
        
        # Procesar archivo
        with open(input_file, 'r', encoding='utf-8') as f:
            for line in f:
                try:
                    record = json.loads(line.strip())
                    self.stats['total_records'] += 1
                    
                    # Extraer texto de observación
                    observation_text = self._extract_observation(record)
                    
                    # FILTRO 1: Verificar si coincide con patrón "no víctima" (regex)
                    # Si la observación supera max_chars, se omite el regex (obs. larga → probable delito real)
                    max_chars = self.regex_filter.settings.get('max_chars', 0)
                    if max_chars and len(observation_text) > max_chars:
                        is_no_crime, pattern_name = False, None
                    else:
                        is_no_crime, pattern_name = self.regex_filter.matches(observation_text)
                    
                    if is_no_crime:
                        # Registrar estadística del patrón
                        self.stats['filtered_no_crime'] += 1
                        self.stats['pattern_counts'][pattern_name] = \
                            self.stats['pattern_counts'].get(pattern_name, 0) + 1
                        
                        # Crear registro "sin delito" en formato compatible con lotes
                        no_crime_record = self._create_no_crime_record(record, observation_text)
                        records_no_crime.append(no_crime_record)
                        continue
                    
                    # FILTRO 2: Verificar si ALGÚN código P424_ID está en la versión
                    expected_codes = self._extract_expected_codes(record)
                    has_valid_code = any(str(c) in self.valid_codes for c in expected_codes)
                    
                    if not has_valid_code and expected_codes:
                        # TODOS los códigos están fuera del scope de la versión → no enviar a API
                        self.stats['filtered_no_corresponde'] += 1
                        no_corresponde_record = self._create_no_corresponde_record(record, observation_text)
                        records_no_corresponde.append(no_corresponde_record)
                    else:
                        # Pasa al pipeline de la API
                        self.stats['passed_to_api'] += 1
                        records_for_api.append(record)
                        
                except json.JSONDecodeError as e:
                    logger.warning(f"Error JSON en línea: {e}")
                except Exception as e:
                    logger.warning(f"Error procesando registro: {e}")
        
        # Guardar archivos (sin_delito y no_corresponde solo si tienen registros)
        self._save_jsonl(api_output, records_for_api)
        if records_no_crime:
            self._save_jsonl(no_crime_output, records_no_crime)
        else:
            print(f"ℹ️  sin_delito_regex: 0 registros → archivo no generado")
        if records_no_corresponde:
            self._save_jsonl(no_corresponde_output, records_no_corresponde)
        else:
            print(f"ℹ️  no_corresponde_version: 0 registros → archivo no generado")
        
        # Mostrar estadísticas
        self._print_stats()
        
        return api_output, no_crime_output
    
    def _extract_observation(self, record: Dict) -> str:
        """Extrae el texto de observación del registro JSONL."""
        try:
            # Formato: messages[1] es el "user" con el texto
            messages = record.get('messages', [])
            for msg in messages:
                if msg.get('role') == 'user':
                    return msg.get('content', '')
        except (KeyError, IndexError, TypeError):
            pass
        return ''
    
    def _create_no_crime_record(self, original_record: Dict, observation: str) -> Dict:
        """
        Crea un registro en formato compatible con el procesador de lotes.
        Este formato permite que se integre correctamente en la anidación/desanidación.
        
        IMPORTANTE: El formato debe ser idéntico al que genera el script 4 (API)
        para que el script 5 (lotes) lo procese correctamente.
        """
        record_id = original_record.get('id', '')
        expected_codes = self._extract_expected_codes(original_record)
        
        # Razonamiento descriptivo para el Excel
        razonamiento = (
            "FILTRADO POR REGEX: La observación indica explícitamente que el informante "
            "declaró NO haber sido víctima de ningún hecho delictivo durante el periodo de referencia. "
            "Por lo tanto, no corresponde asignar ningún código de delito."
        )
        
        # Formato EXACTAMENTE igual al que genera script 4 (API)
        return {
            "id": record_id,
            "observacion": observation,
            "expected_codes": expected_codes,
            "predicted_codes": [],  # Vacío = FALSE en Excel (no hay delito predicho)
            "raw_response": json.dumps({
                "razonamiento": razonamiento,
                "clasificaciones": []  # Vacío = sin delitos
            }, ensure_ascii=False),
            "razonamiento_modelo": razonamiento,
            "timestamp": datetime.now().isoformat(),
            "error": False
        }
    
    def _create_no_corresponde_record(self, original_record: Dict, observation: str) -> Dict:
        """
        Crea un registro para observaciones cuyos P424_ID NO están en la versión activa.
        
        Formato compatible con el procesador de lotes (script 5).
        Se distingue del sin_delito por el razonamiento y por no tener predicted_codes.
        """
        record_id = original_record.get('id', '')
        expected_codes = self._extract_expected_codes(original_record)
        prompt_version = config.get_prompts_version()
        
        razonamiento = (
            f"NO CORRESPONDE: Los códigos de delito asignados ({', '.join(str(c) for c in expected_codes)}) "
            f"no están incluidos en las definiciones de la versión V{prompt_version} del prompt. "
            f"Esta observación no fue enviada a la API para validación."
        )
        
        return {
            "id": record_id,
            "observacion": observation,
            "expected_codes": expected_codes,
            "predicted_codes": [],
            "raw_response": json.dumps({
                "razonamiento": razonamiento,
                "clasificaciones": []
            }, ensure_ascii=False),
            "razonamiento_modelo": razonamiento,
            "timestamp": datetime.now().isoformat(),
            "error": False,
            "no_corresponde": True  # Marcador para distinguir en scripts posteriores
        }
    
    def _extract_expected_codes(self, record: Dict) -> List[str]:
        """Extrae los códigos esperados del registro original."""
        try:
            messages = record.get('messages', [])
            for msg in messages:
                if msg.get('role') == 'assistant':
                    content = json.loads(msg.get('content', '{}'))
                    codes = content.get('codigos_delito', [])
                    # Normalizar: si es string escalar (e.g. "20"), convertir a lista ["20"]
                    if isinstance(codes, str):
                        codes = [codes] if codes.strip() else []
                    elif isinstance(codes, (int, float)):
                        codes = [str(int(codes))]
                    elif not isinstance(codes, list):
                        codes = []
                    return [str(c) for c in codes]
        except (json.JSONDecodeError, KeyError, TypeError):
            pass
        return []
    
    def _save_jsonl(self, path: Path, records: List[Dict]):
        """Guarda registros en formato JSONL."""
        with open(path, 'w', encoding='utf-8') as f:
            for record in records:
                f.write(json.dumps(record, ensure_ascii=False) + '\n')
        print(f"✅ Guardado: {path.name} ({len(records):,} registros)")
    
    def _print_stats(self):
        """Muestra estadísticas del filtrado."""
        total = max(1, self.stats['total_records'])
        print(f"\n{'='*60}")
        print(f"📊 ESTADÍSTICAS DEL FILTRADO")
        print(f"{'='*60}")
        print(f"   Total registros procesados: {self.stats['total_records']:,}")
        print(f"   🚫 Filtrados (sin delito):     {self.stats['filtered_no_crime']:,} "
              f"({self.stats['filtered_no_crime']/total*100:.1f}%)")
        print(f"   ⚪ No corresponde (versión):   {self.stats['filtered_no_corresponde']:,} "
              f"({self.stats['filtered_no_corresponde']/total*100:.1f}%)")
        print(f"   ✅ Pasan a la API:             {self.stats['passed_to_api']:,} "
              f"({self.stats['passed_to_api']/total*100:.1f}%)")
        
        if self.stats['pattern_counts']:
            print(f"\n   Patrones regex detectados:")
            for pattern, count in sorted(self.stats['pattern_counts'].items(), 
                                         key=lambda x: -x[1]):
                print(f"      - {pattern}: {count:,}")
        print(f"{'='*60}\n")


def main():
    """Función principal."""
    config.reload()
    
    # Obtener nombre del dataset desde config
    dataset_name = config.default_dataset_name
    
    # Obtener versión de regex desde config (default: 1)
    regex_version = config.get_regex_version()
    
    print(f"\n{'#'*60}")
    print(f"# SCRIPT 3: FILTRO REGEX PRE-API")
    print(f"# Dataset: {dataset_name}")
    print(f"# Regex versión: {regex_version}")
    print(f"{'#'*60}\n")
    
    try:
        processor = RegexFilterProcessor(dataset_name, regex_version)
        api_file, no_crime_file = processor.process()
        
        print(f"\n✅ Proceso completado exitosamente")
        print(f"   📄 Archivo para API: {api_file}")
        print(f"   📄 Archivo sin delito: {no_crime_file}")
        print(f"\n💡 Siguiente paso: Ejecutar script 4 (API)")
        print(f"   python src/pipeline/4_api_validator.py")
        
    except FileNotFoundError as e:
        print(f"\n❌ Error: {e}")
        print("   Asegúrate de haber ejecutado el script 1 y 2 primero.")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ Error inesperado: {e}")
        logger.exception("Error en script 3")
        sys.exit(1)


if __name__ == "__main__":
    main()
