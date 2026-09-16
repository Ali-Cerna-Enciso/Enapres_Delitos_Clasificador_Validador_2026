#!/usr/bin/env python3
# © Ali Cerna Enciso
"""Procesador de datos: Excel a JSONL con limpieza y agrupación (Wrapper R)"""

import os
import sys
import subprocess
from pathlib import Path

project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

try:
    from src.utils import get_project_logger
    logger = get_project_logger(__name__)
except Exception as e:
    print(f"⚠️  Advertencia: No se pudo cargar logger: {e}")
    logger = None

from src.utils.r_finder import find_rscript, verify_r_installation

def log_msg(msg, level="info"):
    """Helper para logging flexible"""
    if logger:
        getattr(logger, level)(msg)
    else:
        print(msg)

def process_excel(
    input_excel_path: str,
    output_processed_path: str,
    output_rejected_path: str,
    reports_dir: str
):
    """
    Procesa Excel a JSONL usando script R nativo para máxima velocidad
    
    Args:
        input_excel_path: Ruta al archivo Excel de entrada
        output_processed_path: Ruta para guardar registros procesados (.jsonl)
        output_rejected_path: Ruta para guardar registros rechazados (.jsonl)
        reports_dir: Directorio para reportes adicionales
    """
    
    # Verificar que R esté instalado
    r_ok, r_info = verify_r_installation()
    if not r_ok:
        error_msg = r_info
        log_msg(error_msg, "error")
        raise FileNotFoundError(error_msg)
    
    rscript_path = r_info  # r_info es la ruta cuando está disponible
    
    # Verificar archivo de entrada
    if not os.path.exists(input_excel_path):
        error_msg = f"❌ ERROR: Archivo Excel no encontrado: {input_excel_path}"
        log_msg(error_msg, "error")
        raise FileNotFoundError(error_msg)
    
    # Crear directorio de salida si no existe
    os.makedirs(os.path.dirname(output_processed_path), exist_ok=True)
    os.makedirs(reports_dir, exist_ok=True)
    
    # Ruta al script R
    r_script_path = Path(__file__).parent / "1_data_processor.R"
    
    if not r_script_path.exists():
        error_msg = f"❌ ERROR: Script R no encontrado: {r_script_path}"
        log_msg(error_msg, "error")
        raise FileNotFoundError(error_msg)
    
    # Ruta al config.yaml
    config_yaml_path = project_root / "config.yaml"
    
    log_msg(f"\n🚀 Iniciando procesamiento Excel → JSONL con R...")
    log_msg(f"   📂 Entrada: {os.path.basename(input_excel_path)}")
    log_msg(f"   💾 Salida procesados: {os.path.basename(output_processed_path)}")
    log_msg(f"   💾 Salida rechazados: {os.path.basename(output_rejected_path)}")
    
    try:
        # Ejecutar script R
        result = subprocess.run(
            [
                rscript_path,
                str(r_script_path),
                str(input_excel_path),
                str(output_processed_path),
                str(output_rejected_path),
                str(reports_dir),
                str(config_yaml_path)
            ],
            check=True,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace'
        )
        
        # Mostrar salida de R
        if result.stdout:
            print(result.stdout)
        
        # Verificar archivo de salida
        if not os.path.exists(output_processed_path):
            error_msg = f"❌ ERROR: No se generó el archivo de salida: {output_processed_path}"
            log_msg(error_msg, "error")
            raise RuntimeError(error_msg)
        
        file_size_mb = os.path.getsize(output_processed_path) / (1024 * 1024)
        log_msg(f"✓ Procesamiento completado exitosamente")
        log_msg(f"   Tamaño archivo generado: {file_size_mb:.2f} MB")
        
        return output_processed_path
        
    except subprocess.CalledProcessError as e:
        error_msg = f"❌ ERROR durante la ejecución del script R:\n{e.stderr}"
        log_msg(error_msg, "error")
        raise RuntimeError(error_msg) from e
    
    except Exception as e:
        error_msg = f"❌ ERROR inesperado: {str(e)}"
        log_msg(error_msg, "error")
        raise


if __name__ == "__main__":
    if len(sys.argv) < 5:
        print("Uso: python 1_data_processor.py <input_excel> <output_processed> <output_rejected> <reports_dir>")
        sys.exit(1)
    
    input_excel = sys.argv[1]
    output_proc = sys.argv[2]
    output_rej = sys.argv[3]
    reports = sys.argv[4]
    
    try:
        process_excel(input_excel, output_proc, output_rej, reports)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
