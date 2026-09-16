#!/usr/bin/env python3
# © Ali Cerna Enciso
"""Convertidor de archivos SAV (SPSS) a Excel usando R"""

import sys
from pathlib import Path

# Agregar directorio raíz al path
project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

from src.utils import get_project_logger
from src.utils.r_finder import find_rscript, verify_r_installation

logger = get_project_logger(__name__)


def convert_sav_to_excel(sav_path: Path, output_excel_path: Path = None) -> Path:
    """Convierte un archivo SPSS (.sav) a Excel (.xlsx) mediante R.

    Delega en 0_sav_converter.R usando Rscript. Solo convierte si el Excel
    de destino no existe o es más antiguo que el SAV fuente.

    Args:
        sav_path: Ruta al archivo .sav de entrada.
        output_excel_path: Ruta de salida (opcional). Si no se da, se genera
                           con el mismo nombre + .xlsx junto al .sav.

    Returns:
        Path al Excel generado.

    Raises:
        FileNotFoundError: Si el .sav no existe.
        RuntimeError: Si R no está instalado o la conversión falla.
    """
    import subprocess
    
    # Verificar que R está instalado
    r_ok, r_info = verify_r_installation()
    if not r_ok:
        raise FileNotFoundError(r_info)
    
    r_executable = r_info  # r_info es la ruta cuando está disponible
    
    # Validar que el archivo existe
    if not sav_path.exists():
        raise FileNotFoundError(f"Archivo SAV no encontrado: {sav_path}")
    
    # Determinar ruta de salida
    if output_excel_path is None:
        output_excel_path = sav_path.with_suffix('.xlsx')
    
    # Ruta al script R
    r_script = Path(__file__).parent / "0_sav_converter.R"
    
    # Ruta al config.yaml
    config_yaml = Path(__file__).resolve().parents[2] / "config.yaml"
    
    logger.info(f"Convirtiendo SAV a Excel usando R (con filtrado): {sav_path.name}")
    
    try:
        # Ejecutar script R con config.yaml
        # encoding='utf-8' + errors='replace': evita UnicodeDecodeError en Windows
        # cuando R emite stderr en UTF-8 y el locale del sistema es cp1252 (byte 0x8d
        # es indefinido en cp1252 pero válido en UTF-8).
        result = subprocess.run(
            [r_executable, str(r_script), str(sav_path), str(output_excel_path), str(config_yaml)],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=True
        )
        
        # Mostrar salida de R
        print(result.stdout)
        
        if result.stderr:
            logger.warning(f"Advertencias de R: {result.stderr}")
        
        logger.info(f"Archivo Excel creado exitosamente: {output_excel_path.name}")
        return output_excel_path
        
    except subprocess.CalledProcessError as e:
        logger.error(f"Error ejecutando script R: {e.stderr}")
        print(f"\n❌ Error durante la conversión con R:")
        print(e.stderr)
        raise
    except Exception as e:
        logger.error(f"Error durante la conversión: {str(e)}")
        print(f"\n❌ Error durante la conversión: {str(e)}")
        raise


def main():
    """Función principal para uso standalone del script."""
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Convierte archivos SAV (SPSS) a Excel usando R",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ejemplos:
  python 0_sav_converter.py archivo.sav
  python 0_sav_converter.py datos.sav -o resultados.xlsx
        """
    )
    
    parser.add_argument(
        'sav_file',
        type=str,
        help='Ruta al archivo SAV de entrada'
    )
    
    parser.add_argument(
        '-o', '--output',
        type=str,
        help='Ruta del archivo Excel de salida (opcional)'
    )
    
    args = parser.parse_args()
    
    # Convertir a Path
    sav_path = Path(args.sav_file).resolve()
    output_path = Path(args.output).resolve() if args.output else None
    
    try:
        result_path = convert_sav_to_excel(sav_path, output_path)
        print(f"✓ Conversión exitosa: {result_path}")
        sys.exit(0)
    except Exception as e:
        print(f"❌ Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
