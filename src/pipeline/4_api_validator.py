#!/usr/bin/env python3
# © Ali Cerna Enciso
"""Validador de delitos vía API con procesamiento asíncrono en lotes"""

import os
import gc
import json
import asyncio
import sys
import re
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Tuple
from tqdm.asyncio import tqdm_asyncio
from openai import AsyncOpenAI

project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

from src.config.config_manager import config
from src.prompts.crime_validation_prompts import get_knowledge_base
from src.utils.analyst_assignments import get_odeis_for_analyst
from src.utils import get_project_logger

logger = get_project_logger(__name__)

class AsyncAPIDelitoValidator:
    
    def __init__(self, knowledge_base=None, dataset_name: str = None, max_concurrent: int = None, api_key: str = None):
        """knowledge_base/dataset_name/max_concurrent/api_key: None usa config."""
        if knowledge_base is None:
            prompt_version = config.get_prompts_version()
            knowledge_base = get_knowledge_base(version=prompt_version)
        
        if dataset_name is None:
            dataset_name = config.default_dataset_name
        
        # Si max_concurrent no se proporciona, usar del config
        if max_concurrent is None:
            proc_cfg = config.get_processing_config()
            max_concurrent = proc_cfg.get('max_concurrent_workers', 10)
        
        logger.info(f"Inicializando validador para dataset: {dataset_name}")
        
        # Sin proxy del sistema: trust_env=False.
        import httpx as _httpx
        _http_client = _httpx.AsyncClient(trust_env=False)
        
        if not api_key:
            api_key = config.get_api_key("deepseek") or os.environ.get("DEEPSEEK_API_KEY")

        self.api_client = AsyncOpenAI(
            api_key=api_key,
            base_url=config.api.base_url,
            http_client=_http_client,
        )
        
        self.knowledge_base = knowledge_base
        self.dataset_name = dataset_name
        self.max_concurrent = max_concurrent
        self.results_saved = 0
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self.dataset_paths = config.get_dataset_paths(dataset_name)
        config.create_dataset_structure(dataset_name)
    
    async def generate_prediction_api(self, system_prompt: str, user_prompt: str, case_id: str) -> str:
        """Llama a la API con reintentos (backoff + jitter). Devuelve JSON o 'ERROR:'. """
        max_retries = config.api.max_retries
        base_timeout = config.api.timeout
        base_delay = 2
        val_tokens = getattr(config.api, "max_tokens", 1000)
        configured_max_tokens = int(val_tokens) if val_tokens is not None else 1000
        model_name = str(getattr(config.api, "model_name", "")).lower()
        is_deepseek_v4 = "deepseek-v4" in model_name

        # En v4 el modelo suele generar más texto; un techo muy bajo incrementa truncamientos.
        effective_max_tokens = configured_max_tokens
        if is_deepseek_v4 and configured_max_tokens < 1600:
            effective_max_tokens = 1600

        for attempt in range(max_retries):
            try:
                # Timeout incremental: aumenta con cada reintento
                current_timeout = base_timeout + (attempt * 30)  # +30s por cada reintento

                async with self.semaphore:
                    request_kwargs = {
                        "model": config.api.model_name,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt}
                        ],
                        "max_tokens": effective_max_tokens,
                        "temperature": config.api.temperature,
                        "top_p": config.api.top_p,
                        "timeout": current_timeout,
                        "response_format": {"type": "json_object"}
                    }

                    response = await self.api_client.chat.completions.create(
                        **request_kwargs
                    )

                    choice = response.choices[0]
                    content = (choice.message.content or "").strip()
                    finish_reason = getattr(choice, "finish_reason", None)

                    if not content:
                        # Reintento inmediato sin json_object mode: a veces el modelo
                        # devuelve vacío solo con ese formato activado
                        retry_kwargs = dict(request_kwargs)
                        del retry_kwargs["response_format"]
                        retry_resp = await self.api_client.chat.completions.create(**retry_kwargs)
                        content = ((retry_resp.choices[0].message.content or "").strip()
                                   if retry_resp.choices else "")
                        if not content:
                            raise RuntimeError("Respuesta vacía en JSON mode")

                    if finish_reason == "length":
                        # No tiene sentido reintentar: el modelo generó la misma
                        # respuesta larga y se truncó igual. Devolvemos lo que
                        # llegó para que parse_response extraiga los códigos vía
                        # regex en lugar de gastar 3 reintentos adicionales.
                        logger.warning(f"[{case_id}] Respuesta truncada (max_tokens), extrayendo parcial")
                        return content

                    return content

            except Exception as e:
                error_type = type(e).__name__
                error_str = str(e).lower()

                # Backoff exponencial con jitter
                if attempt < max_retries - 1:
                    # Backoff exponencial: 2^(attempt+1) + jitter
                    import random
                    backoff = (base_delay ** (attempt + 1))
                    jitter = random.uniform(0, attempt * 0.5)
                    wait_time = backoff + jitter

                    # Casos especiales
                    if "RateLimitError" in error_type or "rate_limit" in error_str:
                        # Rate limit: usar delay configurado + backoff
                        wait_time = config.api.retry_delay + (attempt * 15)
                        print(f"[{case_id}] Rate limit (intento {attempt + 1}/{max_retries}) - esperando {wait_time:.1f}s")

                    elif "timeout" in error_str or "timed out" in error_str:
                        # Timeout: próximo intento con timeout más largo
                        next_timeout = base_timeout + ((attempt + 1) * 30)
                        print(f"[{case_id}] Timeout (intento {attempt + 1}/{max_retries}) - próximo timeout: {next_timeout}s, esperando {wait_time:.1f}s")

                    elif "connection" in error_str or "network" in error_str:
                        # Error de red: esperar más tiempo
                        wait_time = backoff * 2 + jitter
                        print(f"[{case_id}] Error de red (intento {attempt + 1}/{max_retries}) - esperando {wait_time:.1f}s")

                    else:
                        print(f"[{case_id}] Error {error_type} (intento {attempt + 1}/{max_retries}) - esperando {wait_time:.1f}s")

                    await asyncio.sleep(wait_time)
                else:
                    # Último intento fallido
                    logger.error(f"[{case_id}] Error final después de {max_retries} intentos: {error_type} - {str(e)[:100]}")
                    print(f"[{case_id}] ❌ Error final después de {max_retries} intentos: {error_type} - {str(e)[:100]}")
                    return '{"razonamiento": "ERROR: Máximo de reintentos alcanzado después de múltiples intentos con timeout incremental", "clasificaciones": []}'

        return '{"razonamiento": "ERROR en llamada API", "clasificaciones": []}'

    def _extract_balanced_json_object(self, text: str) -> str:
        """Primer objeto JSON balanceado del texto."""
        if not text:
            return ""

        start = text.find("{")
        if start == -1:
            return ""

        depth = 0
        in_string = False
        escaped = False

        for idx in range(start, len(text)):
            ch = text[idx]

            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue

            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start:idx + 1]

        return text[start:]

    def _looks_truncated_response(self, response: str) -> bool:
        """True si la respuesta parece truncada o vacia."""
        if response is None:
            return True

        text = response.strip()
        if not text:
            return True

        if text.count("{") > text.count("}"):
            return True

        if "\"clasificaciones\"" in text and not text.endswith("}"):
            return True

        if "\"razonamiento\"" in text and "\"clasificaciones\"" not in text:
            return True

        return False


    def _build_compact_retry_prompt(self, observacion: str) -> Tuple[str, str]:
        """Prompt corto de reintento."""
        system_prompt = (
            "Eres un analista experto en ENAPRES. "
            "Responde SOLO con JSON válido, minificado y sin texto adicional."
        )

        user_prompt = f"""
Analiza la observación y clasifica TODOS los códigos aplicables.

Reglas críticas:
- Usa únicamente hechos explícitos del texto.
- No dupliques códigos.
- Si no hay delito explícito, devuelve clasificaciones vacías.
- EXTORSIÓN (19 vs 20): código 19 si el pago/entrega SE REALIZÓ; código 20 si la víctima NO pagó ni entregó nada.
- AMENAZAS (14): intimidación SIN exigencia de pago; si hay exigencia económica, usar 19 o 20.
- ESTAFA (21): solo consumada; la víctima debió haber perdido dinero o bienes realmente.
- FRAUDE BANCARIO (23): incluye intentos de operación bloqueados a tiempo.

Catálogo:
{self.knowledge_base.get_definitions_text()}

Formato obligatorio (una sola línea):
{{"clasificaciones":[{{"codigo":"X","justificacion":"máx 120 caracteres"}}],"razonamiento":"máx 240 caracteres"}}

Observación:
{observacion}
"""

        return system_prompt, user_prompt
    
    def parse_response(self, response: str) -> Tuple[List[str], str]:
        response = (response or "").strip()

        try:
            data = json.loads(response)
            razonamiento = data.get("razonamiento", "No se encontró razonamiento.")
            clasificaciones = data.get("clasificaciones", [])
            codigos = sorted([str(item.get("codigo", "")) for item in clasificaciones if isinstance(item, dict) and item.get("codigo")])
            return codigos, razonamiento
        except json.JSONDecodeError:
            try:
                cleaned = re.sub(r'^```(?:json)?\s*|\s*```$', '', response, flags=re.IGNORECASE | re.DOTALL)
                balanced = self._extract_balanced_json_object(cleaned)
                if balanced:
                    data = json.loads(balanced)
                    razonamiento = data.get("razonamiento", "Razonamiento extraído parcialmente.")
                    clasificaciones = data.get("clasificaciones", [])
                    codigos = sorted([str(item.get("codigo", "")) for item in clasificaciones if isinstance(item, dict) and item.get("codigo")])
                    return codigos, razonamiento
            except:
                pass
        
        try:
            codes_matches = re.findall(r'"codigo"\s*:\s*"?(\d+)"?', response)
            if codes_matches:
                return sorted(list(set(codes_matches))), "Códigos extraídos con regex."
        except:
            pass
        
        return [], f"Error de parseo - respuesta no válida: {response[:100]}..."
    
    async def process_single_case(self, case_data: Dict) -> Dict:
        """Genera prompt, llama a la API y parsea. Incluye compact retry."""
        try:
            case_id = case_data.get("id", "unknown")
            observacion = case_data.get("observacion", "")

            # Manejar codigos_esperados de forma defensiva y robusta
            codigos_raw = case_data.get("codigos_esperados", [])

            # Normalizar a lista si es string único
            if isinstance(codigos_raw, str):
                codigos_raw = [codigos_raw] if codigos_raw.strip() else []
            elif not isinstance(codigos_raw, list):
                codigos_raw = []

            # Procesar y filtrar códigos válidos
            expected_codes = []
            for c in codigos_raw:
                if isinstance(c, (int, float)) and not (isinstance(c, float) and c != c):  # Excluir NaN
                    expected_codes.append(str(int(c)))
                elif isinstance(c, str) and c.strip():
                    expected_codes.append(c.strip())
                elif isinstance(c, dict) and "codigo" in c:
                    codigo_val = c.get("codigo")
                    if codigo_val is not None and str(codigo_val).strip():
                        expected_codes.append(str(codigo_val).strip())

            # Eliminar duplicados y ordenar
            expected_codes = sorted(list(set(expected_codes)))

            ids_delito_originales = case_data.get("ids_delito_originales", [])
            
            system_prompt, user_prompt = self.knowledge_base.get_validation_prompt(observacion)
            raw_response = await self.generate_prediction_api(system_prompt, user_prompt, case_id)
            predicted_codes, razonamiento = self.parse_response(raw_response)

            # Activar compact retry si:
            # (a) la respuesta parece truncada/vacía, O
            # (b) generate_prediction_api agotó todos sus intentos (devuelve el
            #     string de error con "ERROR: Máximo de reintentos"). Esto ocurre
            #     en observaciones muy largas con muchos delitos donde el modelo
            #     devuelve vacío en JSON mode aunque los tokens sean suficientes.
            _api_exhausted = "ERROR: Máximo de reintentos" in raw_response
            
            # FIX: El Compact Retry debe activarse SIEMPRE que la respuesta esté truncada
            # incluso si el parseador logró extraer códigos parciales (predicted_codes no está vacío).
            if (not predicted_codes or self._looks_truncated_response(raw_response)) or _api_exhausted:
                retry_system_prompt, retry_user_prompt = self._build_compact_retry_prompt(observacion)
                retry_response = await self.generate_prediction_api(
                    retry_system_prompt,
                    retry_user_prompt,
                    f"{case_id}-retry"
                )
                retry_codes, retry_razonamiento = self.parse_response(retry_response)

                if retry_codes or "Error de parseo" not in retry_razonamiento:
                    raw_response = retry_response
                    predicted_codes = retry_codes
                    razonamiento = retry_razonamiento
            
            return {
                "id": case_id,
                "observacion": observacion,
                "expected_codes": expected_codes,
                "ids_delito_originales": ids_delito_originales,
                "predicted_codes": predicted_codes,
                "razonamiento_modelo": razonamiento,
                "raw_response": raw_response,
                "timestamp": datetime.now().isoformat()
            }
        except Exception as e:
            import traceback
            logger.error(f"Error procesando caso {case_data.get('id', 'unknown')}: {e}", exc_info=True)
            print(f"Error procesando caso {case_data.get('id', 'unknown')}: {e}")
            traceback.print_exc()
            return {
                "id": case_data.get("id", "unknown"),
                "observacion": case_data.get("observacion", ""),
                "expected_codes": case_data.get("codigos_esperados", []),
                "ids_delito_originales": case_data.get("ids_delito_originales", []),
                "predicted_codes": [],
                "razonamiento_modelo": f"Error en procesamiento: {e}",
                "raw_response": "",
                "timestamp": datetime.now().isoformat(),
                "error": True
            }
    
    async def process_batch_async(self, batch_data: List[Dict], batch_id: int) -> List[Dict]:
        """Procesa un lote de casos de forma concurrente con barra de progreso.

        Args:
            batch_data: Lista de dicts de casos (ver ``process_single_case``).
            batch_id: Número de lote para mostrar en la barra tqdm.

        Returns:
            Lista de resultados en el mismo orden que ``batch_data``.
        """
        tasks = [self.process_single_case(case_data) for case_data in batch_data]
        results = await tqdm_asyncio.gather(*tasks, desc=f"Lote {batch_id}")
        return results
    
    def save_batch_results(self, results: List[Dict], batch_id: int) -> str:
        """Serializa los resultados del lote en un archivo JSONL.

        El archivo se guarda en ``data/results/{dataset}/Lotes/`` con nombre
        ``resultados_lote_{batch_id}_{timestamp}.jsonl``.

        Args:
            results: Lista de dicts devuelta por ``process_batch_async``.
            batch_id: Número de lote (usado en el nombre del archivo).

        Returns:
            Nombre del archivo creado (sin ruta completa).
        """
        timestamp = datetime.now().strftime("%Y%m%d_%H%M")
        filename = f"resultados_lote_{batch_id}_{timestamp}.jsonl"
        filepath = self.dataset_paths['lotes_dir'] / filename
        
        with open(filepath, 'w', encoding='utf-8') as f:
            for result in results:
                f.write(json.dumps(result, ensure_ascii=False) + '\n')
        
        self.results_saved += len(results)
        logger.info(f"Lote {batch_id} guardado: {len(results)} resultados en {filename}")
        return filename

    

def _count_prepared_excel_rows(dataset_name: str) -> int | None:
    """Cuenta filas del Excel preparado si existe (modo complex)."""
    if config.get_processing_mode() != "complex":
        return None

    prepared_path = config.get_dataset_paths(dataset_name)["prepared"]
    if not prepared_path.exists():
        return None

    try:
        import pandas as pd
        return len(pd.read_excel(prepared_path, dtype=str))
    except Exception as exc:
        logger.warning(f"No se pudo leer Excel preparado para verificación: {exc}")
        return None


def load_clean_data(dataset_name: str) -> tuple[List[Dict], int]:
    """
    Carga datos para procesar. Prioridad:
    1. Archivo filtrado (Sfiltrado_*.jsonl) - si se ejecutó script 3
    2. Archivo limpio (Sprocesado_*.jsonl) - si no hay filtrado
    """
    dataset_paths = config.get_dataset_paths(dataset_name)
    
    # Priorizar archivo filtrado si existe
    filtered_file_path = dataset_paths['filtered']
    clean_file_path = dataset_paths['clean']
    
    if filtered_file_path.exists():
        input_file = filtered_file_path
        print(f"📂 Usando archivo filtrado (post-regex): {filtered_file_path.name}")
    elif clean_file_path.exists():
        input_file = clean_file_path
        print(f"📂 Usando archivo limpio (sin filtro regex): {clean_file_path.name}")
    else:
        raise FileNotFoundError(f"No se encuentra archivo de datos:\n  - {filtered_file_path}\n  - {clean_file_path}")
    
    data = []
    total_records_original = 0
    with open(input_file, 'r', encoding='utf-8') as f:
        for line_num, line in enumerate(f, 1):
            try:
                record = json.loads(line.strip())
                if "messages" in record and len(record["messages"]) >= 3:
                    observacion = record["messages"][1]["content"]
                    assistant_content = json.loads(record["messages"][2]["content"])
                    
                    # Normalizar campos que pueden ser escalares en vez de listas
                    # (R toJSON con auto_unbox=TRUE convierte vectores de 1 elem en escalar)
                    ids_originales = assistant_content.get("ids_delito_originales", [])
                    if isinstance(ids_originales, str):
                        ids_originales = [ids_originales]
                    elif not isinstance(ids_originales, list):
                        ids_originales = [ids_originales]
                    
                    codigos = assistant_content.get("codigos_delito", [])
                    if isinstance(codigos, str):
                        codigos = [codigos] if codigos.strip() else []
                    elif isinstance(codigos, (int, float)):
                        codigos = [str(int(codigos))]
                    elif not isinstance(codigos, list):
                        codigos = []
                    
                    total_records_original += len(ids_originales)
                    data.append({
                        "id": record.get("id"),
                        "observacion": observacion,
                        "codigos_esperados": codigos,
                        "ids_delito_originales": ids_originales
                    })
            except Exception:
                pass
    
    return data, total_records_original

async def run_validation_async(dataset_name: str, max_concurrent: int = None,
                               batch_size: int = None, auto_confirm: bool = True,
                               show_header: bool = True, api_key: str = None):
    """Orquesta el proceso completo de validación asíncrona por lotes.

    Lee el archivo de entrada (filtrado o limpio), divide en lotes, procesa
    cada lote de forma asíncrona y guarda los resultados en JSONL.

    Args:
        dataset_name: Nombre del dataset (sin extensión).
        max_concurrent: Workers paralelos; si None usa config.
        batch_size: Tamaño de lote; si None usa ``config.processing.batch_size``.
        auto_confirm: Si False, pide confirmación interactiva antes de procesar.
        show_header: Si True, imprime el encabezado informativo del proceso.
        api_key: API key a usar; si None se obtiene de ``config.get_api_key``.

    Returns:
        True si el proceso terminó correctamente, False si se canceló o falló.
    """
    
    # Si max_concurrent no se proporciona, usar del config
    if max_concurrent is None:
        proc_cfg = config.get_processing_config()
        max_concurrent = proc_cfg.get('max_concurrent_workers', 10)
    
    if show_header:
        print("="*80)
        print("VALIDACIÓN VÍA API")
        print("="*80)
    
    if not api_key:
        api_key = config.get_api_key("deepseek")
    
    if show_header:
        print("\n" + "="*80)
        print("RESUMEN DE DATOS A VALIDAR")
        print("="*80)
    
    try:
        prompt_version = config.get_prompts_version()
        
        knowledge_base = get_knowledge_base(version=prompt_version)
        
        if show_header:
            print(f"📋 Versión de prompts cargada: V{prompt_version}")
        
        if hasattr(knowledge_base, 'version'):
            kb_version = knowledge_base.version
            if show_header:
                print(f"✓ Knowledge Base inicializada: Versión {kb_version}")
            if str(kb_version) != str(prompt_version):
                print(f"❌ ERROR: Se esperaba V{prompt_version} pero se cargó V{kb_version}")
                return False
        elif hasattr(knowledge_base, 'description'):
            if show_header:
                print(f"✓ Knowledge Base inicializada: {knowledge_base.description}")
        
        if show_header:
            print()
        
        data_to_process, total_original = load_clean_data(dataset_name)
        logger.info(f"Cargados {len(data_to_process)} casos para procesar (de {total_original} registros originales)")
        
        if not data_to_process:
            logger.warning("No hay datos para procesar")
            print("No hay datos para procesar")
            return True  # Retorna True (completó, aunque sin datos)
        
        total_cases = len(data_to_process)
        batch_size = batch_size or config.processing.batch_size
        num_batches = (total_cases + batch_size - 1) // batch_size
        analyst_filter_cfg = config.get_analyst_filter_config()
        selected_analyst = str(analyst_filter_cfg.get('analyst', 'ALL')).strip().upper()
        analyst_filter_active = bool(analyst_filter_cfg.get('enabled')) and selected_analyst not in {'ALL', 'TODOS'}

        if analyst_filter_active:
            prepared_rows = _count_prepared_excel_rows(dataset_name)
            if prepared_rows is not None and total_cases > prepared_rows:
                warning_msg = (
                    f"ADVERTENCIA: El JSONL tiene {total_cases:,} casos pero el Excel "
                    f"preparado tiene {prepared_rows:,} filas. Posible omisión del paso 1a "
                    f"(filtro por analista). La API podría procesar registros fuera del "
                    f"alcance de {selected_analyst}."
                )
                logger.warning(warning_msg)
                if show_header:
                    print(f"\n⚠️  {warning_msg}")

        allowed_odeis = []
        if analyst_filter_active:
            try:
                allowed_odeis = get_odeis_for_analyst(selected_analyst)
            except Exception:
                allowed_odeis = []
        
        if show_header:
            # Obtener modo de procesamiento
            processing_mode = config.get_processing_mode() if config else "complex"
            is_sobremuestra = config.is_sobremuestra() if config else False
            
            print(f"\n📊 CONFIGURACIÓN DEL SISTEMA")
            print(f"  ├─ Modo de procesamiento: {processing_mode.upper()}")
            print(f"  └─ Versión de prompts: V{prompt_version}")
            
            print(f"\n📁 Base de datos elegida para procesar:")
            print(f"  └─ {dataset_name}.xlsx")

            if is_sobremuestra:
                ubigeo_col = config.get_analyst_filter_config().get('ubigeo_column', 'UBIGEO') if config else 'UBIGEO'
                print(f"\n🧩 Filtro situacional (Modo SOBREMUESTRA - por {ubigeo_col}):")
            else:
                print(f"\n🧩 Filtro situacional (Modo NORMAL - por NOMBRE_ODEI):")

            if analyst_filter_active:
                print(f"  ├─ Estado: ACTIVO")
                print(f"  ├─ Analista: {selected_analyst}")
                
                # Obtener la lista correcta dependiendo del modo
                if is_sobremuestra:
                    from src.utils.analyst_assignments import get_ubigeos_for_analyst
                    allowed = get_ubigeos_for_analyst(selected_analyst)
                    label = "UBIGEOS permitidos"
                else:
                    from src.utils.analyst_assignments import get_odeis_for_analyst
                    allowed = get_odeis_for_analyst(selected_analyst)
                    label = "ODEIs permitidas"
                
                if allowed:
                    # Limitar a 5 items para no llenar la pantalla
                    display_list = ", ".join(allowed[:5]) + ("..." if len(allowed) > 5 else "")
                    print(f"  └─ {label}: {display_list} ({len(allowed)} total)")
                else:
                    print(f"  └─ {label}: (según configuración del analista)")
            else:
                print(f"  └─ Estado: INACTIVO (Procesando todos los registros)")
            
            print(f"\n📈 Cantidad de datos:")
            print(f"  ├─ Registros originales en Excel: {total_original}")
            print(f"  └─ Observaciones únicas a procesar: {total_cases}")
            
            print(f"\n🔑 Verificación de Clave API:")
            print(f"  └─ ...{api_key[-5:]} ✓")
            
            print(f"\n⚙️  Configuración de procesamiento:")
            print(f"  ├─ Tamaño de lote: {batch_size}")
            print(f"  ├─ Total de lotes: {num_batches}")
            print(f"  ├─ Workers paralelos: {max_concurrent}")
            print(f"  └─ Estimación: {total_cases / (max_concurrent * 6):.1f} minutos")
        
        if not auto_confirm:
            print("\n" + "=" * 80)
            confirm = input("¿Deseas proceder con la validación? (Y/n): ").lower()
            if confirm in ['n', 'no']:
                print("\n⏸️  Proceso cancelado por el usuario.")
                return False  # Retorna False indicando que se canceló
            print("=" * 80)
        
        # Crear backup de lotes antiguos antes de eliminar
        lotes_dir = config.get_dataset_paths(dataset_name)['lotes_dir']
        if lotes_dir.exists():
            old_files = list(lotes_dir.glob("resultados_*.jsonl"))
            if old_files:
                import shutil
                backup_dir = lotes_dir / f"backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                backup_dir.mkdir(parents=True, exist_ok=True)

                print(f"\n📦 Creando backup de {len(old_files)} archivos antiguos...")
                for old_file in old_files:
                    shutil.move(str(old_file), str(backup_dir / old_file.name))
                print(f"   ✓ Backup guardado en: {backup_dir.name}")
        
        validator = AsyncAPIDelitoValidator(knowledge_base, dataset_name, max_concurrent, api_key=api_key)
        
        start_time = datetime.now()
        
        for batch_idx in range(num_batches):
            start_idx = batch_idx * batch_size
            end_idx = min(start_idx + batch_size, total_cases)
            batch_data = data_to_process[start_idx:end_idx]
            batch_id = batch_idx + 1
            
            print(f"\n{'-'*60}")
            print(f"LOTE {batch_id}/{num_batches} - Casos {start_idx + 1}-{end_idx}")
            print(f"{'-'*60}")
            
            batch_results = await validator.process_batch_async(batch_data, batch_id)
            filename = validator.save_batch_results(batch_results, batch_id)
            errors_count = sum(1 for r in batch_results if r.get('error', False))
            print(f"✅ Lote completado - Procesados: {len(batch_results)} | Errores: {errors_count}")
            print(f"   Guardado en: {filename}")
            
            if batch_idx % 3 == 0:
                gc.collect()
        
        processing_time = datetime.now() - start_time
        cases_per_minute = total_cases / (processing_time.total_seconds() / 60)
        
        logger.info(f"Procesamiento completado: {total_cases} casos en {processing_time} ({cases_per_minute:.1f} casos/min)")
        print(f"\n{'='*80}")
        print("✅ PROCESAMIENTO COMPLETADO")
        print(f"Tiempo: {processing_time} | Velocidad: {cases_per_minute:.1f} casos/min")
        print(f"{'='*80}")
        return True  # Retorna True indicando que completó exitosamente
        
    except KeyboardInterrupt:
        logger.warning("Procesamiento interrumpido por usuario")
        print("\nInterrumpido por usuario")
        return False  # Retorna False si se interrumpe
    except Exception as e:
        logger.error(f"Error en validación: {e}", exc_info=True)
        print(f"\nError: {e}")
        import traceback
        traceback.print_exc()
        return False  # Retorna False si hay error

def run_validation(dataset_name: str, auto_confirm: bool = True, show_header: bool = True, api_key: str = None, **kwargs):
    """Wrapper síncrono de ``run_validation_async`` para llamadas desde main.py.

    Args:
        dataset_name: Nombre del dataset a procesar.
        auto_confirm: Si False, pide confirmación antes de procesar.
        show_header: Si True, imprime el encabezado informativo.
        api_key: API key opcional; si None la obtiene del config.

    Returns:
        True si el proceso completó exitosamente, False si falló o fue cancelado.
    """
    proc_cfg = config.get_processing_config()
    max_concurrent = proc_cfg.get('max_concurrent_workers', 10)
    return asyncio.run(run_validation_async(dataset_name, max_concurrent, auto_confirm=auto_confirm, show_header=show_header, api_key=api_key))

def main():
    dataset_name = config.default_dataset_name
    proc_cfg = config.get_processing_config()
    max_concurrent = proc_cfg.get('max_concurrent_workers', 10)
    asyncio.run(run_validation_async(dataset_name, max_concurrent=max_concurrent, auto_confirm=True))

if __name__ == "__main__":
    main()