#!/usr/bin/env python3
# © Ali Cerna Enciso
"""Clasifica modalidades de extorsion (prompt v1_clasificador). Entrada: Excel, salida: +TIPO_EXTORSION."""

import os
import gc
import json
import asyncio
import sys
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Tuple
from tqdm.asyncio import tqdm_asyncio
from openai import AsyncOpenAI
import pandas as pd

project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

from src.config.config_manager import config
from src.prompts.crime_validation_prompts import get_knowledge_base
from src.utils import get_project_logger

logger = get_project_logger(__name__)

# Codigo -> modalidad.
MODALIDAD_NOMBRES = {
    "1": "Telefónica o Por mensajes de texto",
    "2": "Cobro de cupos",
    "3": "Cobro por servicio de seguridad (Chalequeo)",
    "4": "Supuesto secuestro o Supuesto accidente",
    "5": "Préstamo gota a gota",
    "6": "OTRO tipo de extorsión",
    "99": "INDETERMINADO",
}


class ClasificadorExtorsion:
    """Clasificador asíncrono de modalidades de extorsión vía API."""
    
    def __init__(self, knowledge_base=None, max_concurrent: int = None):
        if knowledge_base is None:
            knowledge_base = get_knowledge_base(version="1_clasificador")
        
        if max_concurrent is None:
            proc_cfg = config.get_processing_config()
            max_concurrent = proc_cfg.get('max_concurrent_workers', 10)
        
        # trust_env=False: evita que el cliente HTTP use proxies del sistema
        # registrados en variables de entorno (HTTP_PROXY, HTTPS_PROXY, etc.).
        # Es útil cuando se ejecuta en entornos con proxies heredados que
        # no deben aplicarse a llamadas a APIs externas.
        import httpx as _httpx
        _http_client = _httpx.AsyncClient(trust_env=False)
        self.api_client = AsyncOpenAI(
            api_key=os.environ.get("DEEPSEEK_API_KEY"),
            base_url=config.api.base_url,
            http_client=_http_client,
        )
        self.knowledge_base = knowledge_base
        self.max_concurrent = max_concurrent
        self.semaphore = asyncio.Semaphore(max_concurrent)
    
    async def call_api(self, system_prompt: str, user_prompt: str, row_id: str) -> str:
        """Llama a la API con reintentos."""
        max_retries = config.api.max_retries
        base_timeout = config.api.timeout
        base_delay = 2
        configured_max_tokens = int(getattr(config.api, "max_tokens", 1000) or 1000)
        model_name = str(getattr(config.api, "model_name", "")).lower()
        is_deepseek_v4 = "deepseek-v4" in model_name

        effective_max_tokens = configured_max_tokens
        if is_deepseek_v4 and configured_max_tokens < 1200:
            effective_max_tokens = 1200

        for attempt in range(max_retries):
            try:
                current_timeout = base_timeout + (attempt * 30)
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

                    response = await self.api_client.chat.completions.create(**request_kwargs)
                    choice = response.choices[0]
                    content = (choice.message.content or "").strip()
                    finish_reason = getattr(choice, "finish_reason", None)

                    if not content:
                        raise RuntimeError("Respuesta vacía en JSON mode")

                    if finish_reason == "length":
                        raise RuntimeError("Respuesta truncada por max_tokens")

                    return content
            except Exception as e:
                if attempt < max_retries - 1:
                    import random
                    backoff = (base_delay ** (attempt + 1))
                    jitter = random.uniform(0, attempt * 0.5)
                    wait_time = backoff + jitter
                    
                    error_str = str(e).lower()
                    if "rate_limit" in error_str:
                        wait_time = config.api.retry_delay + (attempt * 15)
                    
                    print(f"[ID:{row_id}] Error intento {attempt+1}/{max_retries} - esperando {wait_time:.1f}s")
                    await asyncio.sleep(wait_time)
                else:
                    logger.error(f"[ID:{row_id}] Error final: {e}")
                    return json.dumps({
                        "id": row_id,
                        "razonamiento": f"ERROR: {str(e)[:200]}",
                        "clasificaciones": []
                    })
        
        return json.dumps({"id": row_id, "razonamiento": "ERROR en API", "clasificaciones": []})
    
    def parse_response(self, response: str, row_id: str) -> Dict:
        """Parsea la respuesta JSON de la API. Devuelve exactamente UNA modalidad."""
        result = {"id": row_id, "codigo": "99", "modalidad": MODALIDAD_NOMBRES["99"], "razonamiento": ""}
        
        try:
            data = json.loads(response.strip())
            result["razonamiento"] = data.get("razonamiento", "Sin razonamiento.")
            
            clasificaciones = data.get("clasificaciones", [])
            if clasificaciones and isinstance(clasificaciones, list) and len(clasificaciones) > 0:
                primera = clasificaciones[0]
                if isinstance(primera, dict) and primera.get("codigo"):
                    codigo = str(primera["codigo"])
                    result["codigo"] = codigo
                    result["modalidad"] = MODALIDAD_NOMBRES.get(codigo, f"Código desconocido ({codigo})")
            
            # Verificar que el ID devuelto coincide
            returned_id = str(data.get("id", ""))
            if returned_id and returned_id != str(row_id):
                logger.warning(f"ID mismatch: enviado={row_id}, recibido={returned_id}")
            
            return result
        except json.JSONDecodeError:
            # Intentar regex
            try:
                code_match = re.search(r'"codigo":\s*"(\d+)"', response)
                if code_match:
                    codigo = code_match.group(1)
                    result["codigo"] = codigo
                    result["modalidad"] = MODALIDAD_NOMBRES.get(codigo, f"Código desconocido ({codigo})")
                
                razon_match = re.search(r'"razonamiento":\s*"(.*?)"', response, re.DOTALL)
                if razon_match:
                    result["razonamiento"] = razon_match.group(1)
            except Exception:
                pass
            
            result["razonamiento"] = result["razonamiento"] or f"Error de parseo: {response[:100]}"
            return result
    
    async def classify_single(self, row_id: str, observacion: str) -> Dict:
        """Clasifica una sola observación."""
        system_prompt, user_prompt = self.knowledge_base.get_classification_prompt(observacion, row_id)
        raw_response = await self.call_api(system_prompt, user_prompt, row_id)
        result = self.parse_response(raw_response, row_id)
        result["timestamp"] = datetime.now().isoformat()
        return result
    
    async def classify_batch(self, records: List[Dict]) -> List[Dict]:
        """Clasifica un lote de registros en paralelo."""
        tasks = [self.classify_single(r["id"], r["observacion"]) for r in records]
        results = await tqdm_asyncio.gather(*tasks, desc="Clasificando")
        return results


def load_excel(excel_path: Path) -> Tuple[pd.DataFrame, str, str]:
    """
    Carga el Excel de extorsiones y detecta columnas clave.
    
    Returns:
        (DataFrame, nombre_col_id, nombre_col_obs)
    """
    df = pd.read_excel(excel_path, engine='openpyxl')
    
    # Detectar columna de ID: usar la primera columna solo si tiene valores únicos.
    # Si no es única (p.ej. ANIO en todas las filas), crear un índice sintético.
    first_col = df.columns[0]
    if df[first_col].nunique() == len(df):
        id_col = first_col
    else:
        id_col = "__ROW_ID__"
        df.insert(0, id_col, range(1, len(df) + 1))
    
    # Detectar columna de observación (buscar OBS_400A en headers)
    obs_col = None
    for col in df.columns:
        col_upper = str(col).upper()
        if 'OBS_400A' in col_upper:
            obs_col = col
            break
    
    if obs_col is None:
        # Fallback: buscar la columna con texto más largo promedio
        text_cols = df.select_dtypes(include=['object']).columns
        if len(text_cols) > 0:
            avg_lens = {c: df[c].dropna().str.len().mean() for c in text_cols}
            obs_col = max(avg_lens, key=avg_lens.get)
        else:
            raise ValueError("No se pudo detectar columna de observaciones en el Excel")
    
    print(f"  Columna ID: '{id_col}'")
    print(f"  Columna observación: '{obs_col}'")
    print(f"  Total filas: {len(df)}")
    
    return df, id_col, obs_col


def prepare_records(df: pd.DataFrame, id_col: str, obs_col: str) -> Tuple[List[Dict], int]:
    """Prepara registros para enviar a la API. Incluye TODAS las filas.
    
    Returns:
        (lista_registros_con_observacion, cantidad_sin_observacion)
    """
    records = []
    sin_obs = 0
    for idx, row in df.iterrows():
        raw_id = row[id_col]
        if pd.notna(raw_id) and str(raw_id).strip():
            row_id = str(raw_id).strip()
        else:
            row_id = f"ROW_{idx+1}"
        
        obs = row[obs_col]
        if pd.isna(obs) or not str(obs).strip():
            sin_obs += 1
            continue  # Sin texto no se puede clasificar, se marcará aparte
        
        records.append({
            "id": row_id,
            "observacion": str(obs).strip(),
            "df_index": idx
        })
    
    return records, sin_obs


async def run_classification(excel_path: Path, output_path: Path = None, 
                              max_concurrent: int = None, batch_size: int = None,
                              auto_confirm: bool = True):
    """Ejecuta el flujo completo de clasificación."""
    config.reload()
    
    if max_concurrent is None:
        proc_cfg = config.get_processing_config()
        max_concurrent = proc_cfg.get('max_concurrent_workers', 10)
    
    if batch_size is None:
        batch_size = config.processing.batch_size
    
    print("=" * 80)
    print("CLASIFICADOR DE MODALIDADES DE EXTORSIÓN")
    print("=" * 80)
    
    # Validar API key
    api_key = config.get_api_key("deepseek")
    
    # Cargar Excel
    print(f"\n📂 Cargando Excel: {excel_path.name}")
    df, id_col, obs_col = load_excel(excel_path)
    
    # Preparar registros (todas las filas pasan, las vacías se marcan aparte)
    records, sin_obs = prepare_records(df, id_col, obs_col)
    total = len(records)
    
    if total == 0:
        print("❌ No hay observaciones para clasificar")
        return None
    
    # Cargar knowledge base
    kb = get_knowledge_base(version="1_clasificador")
    
    num_batches = (total + batch_size - 1) // batch_size
    
    print(f"\n📊 CONFIGURACIÓN")
    print(f"  ├─ Prompt: v1_clasificador (modalidades de extorsión)")
    print(f"  ├─ Observaciones a clasificar: {total}")
    print(f"  ├─ Filas sin observación (sin enviar a API): {sin_obs}")
    print(f"  ├─ Tamaño de lote: {batch_size}")
    print(f"  ├─ Total de lotes: {num_batches}")
    print(f"  ├─ Workers paralelos: {max_concurrent}")
    print(f"  └─ API Key: ...{api_key[-5:]} ✓")
    
    if not auto_confirm:
        confirm = input("\n¿Proceder con la clasificación? (Y/n): ").lower()
        if confirm in ['n', 'no']:
            print("⏸️  Cancelado por usuario")
            return None
    
    # Clasificar
    clasificador = ClasificadorExtorsion(kb, max_concurrent)
    all_results = []
    start_time = datetime.now()
    
    for batch_idx in range(num_batches):
        start_idx = batch_idx * batch_size
        end_idx = min(start_idx + batch_size, total)
        batch = records[start_idx:end_idx]
        batch_id = batch_idx + 1
        
        print(f"\n{'─'*60}")
        print(f"LOTE {batch_id}/{num_batches} - Registros {start_idx+1}-{end_idx}")
        print(f"{'─'*60}")
        
        batch_results = await clasificador.classify_batch(batch)
        all_results.extend(batch_results)
        
        errors = sum(1 for r in batch_results if "ERROR" in r.get("razonamiento", ""))
        print(f"✅ Lote completado - Procesados: {len(batch_results)} | Errores: {errors}")
        
        if batch_idx % 3 == 0:
            gc.collect()
    
    # Mapear resultados de vuelta al DataFrame por ID
    results_by_id = {}
    for result in all_results:
        results_by_id[str(result["id"])] = result
    
    # Crear columnas nuevas
    tipo_extorsion = []
    razonamiento = []
    
    for idx, row in df.iterrows():
        raw_id = row[id_col]
        if pd.notna(raw_id) and str(raw_id).strip():
            row_id = str(raw_id).strip()
        else:
            row_id = f"ROW_{idx+1}"
        
        obs = row[obs_col]
        has_obs = pd.notna(obs) and str(obs).strip() != ""
        
        result = results_by_id.get(row_id)
        if result:
            tipo_extorsion.append(result.get("modalidad", ""))
            razonamiento.append(result.get("razonamiento", ""))
        elif not has_obs:
            tipo_extorsion.append("SIN OBSERVACIÓN")
            razonamiento.append("Fila sin texto en OBS_400A, no se pudo clasificar.")
        else:
            tipo_extorsion.append("")
            razonamiento.append("")
    
    # Guardar Excel: copiar original (preserva todo el formato/estilos) y agregar columnas al final
    if output_path is None:
        stem = excel_path.stem
        output_path = excel_path.parent / f"{stem}_clasificado.xlsx"
    
    # Versionado si archivo está bloqueado
    final_path = output_path
    version_num = 1
    while final_path.exists():
        try:
            with open(final_path, 'a'):
                pass
            break
        except (OSError, PermissionError):
            final_path = output_path.parent / f"{output_path.stem}_{version_num}{output_path.suffix}"
            version_num += 1
    
    # Copiar el archivo original sin modificaciones
    shutil.copy2(excel_path, final_path)
    
    # Abrir la copia con openpyxl y agregar las dos columnas al final
    from openpyxl import load_workbook
    wb = load_workbook(final_path)
    ws = wb.active
    next_col = ws.max_column + 1
    
    ws.cell(row=1, column=next_col,     value="TIPO DE EXTORSIÓN")
    ws.cell(row=1, column=next_col + 1, value="RAZONAMIENTO")
    
    for i, (tipo, razon) in enumerate(zip(tipo_extorsion, razonamiento)):
        ws.cell(row=i + 2, column=next_col,     value=tipo)
        ws.cell(row=i + 2, column=next_col + 1, value=razon)
    
    wb.save(final_path)
    
    processing_time = datetime.now() - start_time
    
    # Estadísticas
    print(f"\n{'='*80}")
    print("✅ CLASIFICACIÓN COMPLETADA")
    print(f"{'='*80}")
    print(f"  Tiempo: {processing_time}")
    print(f"  Registros clasificados: {total}")
    
    # Distribución de modalidades (contar cada modalidad individual, no combinaciones)
    from collections import Counter
    modalidad_counter = Counter(t for t in tipo_extorsion if t and t != "SIN OBSERVACIÓN")
    print(f"\n📊 DISTRIBUCIÓN DE MODALIDADES:")
    for modalidad, count in modalidad_counter.most_common():
        pct = (count / total) * 100
        print(f"  {modalidad}: {count} ({pct:.1f}%)")
    print(f"  Filas sin observación: {sin_obs}")
    
    print(f"\n📁 Excel guardado: {final_path}")
    return final_path


def main():
    """Punto de entrada: busca el Excel en la raíz o en data/raw/."""
    config.reload()
    
    # Buscar Excel de extorsiones
    root = Path(project_root)
    
    # Prioridad 1: Nombre específico en raíz
    excel_path = root / "OBSERVACIONES_EJEMPLO.xlsx"
    
    if not excel_path.exists():
        # Prioridad 2: En data/raw con nombre del config
        dataset_name = config.default_dataset_name
        excel_path = root / "data" / "raw" / f"{dataset_name}.xlsx"
    
    if not excel_path.exists():
        # Prioridad 3: Cualquier Excel con "extorsion" en data/raw/
        candidates = list((root / "data" / "raw").glob("*[Ee]xtorsi*n*.xlsx"))
        if not candidates:
            # Prioridad 4: Cualquier Excel con "extorsion" en raíz
            candidates = list(root.glob("*[Ee]xtorsi*n*.xlsx"))
        if candidates:
            excel_path = candidates[0]
        else:
            print("❌ No se encontró Excel de extorsiones.")
            print(f"   Buscado en: {root} y {root / 'data' / 'raw'}")
            sys.exit(1)
    
    print(f"📂 Archivo detectado: {excel_path.name}")
    
    proc_cfg = config.get_processing_config()
    max_concurrent = proc_cfg.get('max_concurrent_workers', 10)
    
    asyncio.run(run_classification(
        excel_path=excel_path,
        max_concurrent=max_concurrent,
        auto_confirm=False
    ))


if __name__ == "__main__":
    main()
