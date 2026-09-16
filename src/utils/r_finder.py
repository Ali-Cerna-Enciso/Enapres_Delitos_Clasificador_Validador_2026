#!/usr/bin/env python3
"""Localiza Rscript en el sistema."""

import sys
import shutil
from pathlib import Path
from typing import Optional


def find_rscript() -> Optional[str]:
    """Busca Rscript en PATH y rutas comunes. None si no existe."""
    rscript = shutil.which("Rscript")
    if rscript:
        return rscript

    is_windows = sys.platform.startswith("win")

    if is_windows:
        # Windows, de mas nuevo a mas viejo
        common_paths = [
            r"C:\Program Files\R\R-4.5.1\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.5.0\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.4.2\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.4.1\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.4.0\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.3.3\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.3.2\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.3.1\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.3.0\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.2.3\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.2.2\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.2.1\bin\Rscript.exe",
            r"C:\Program Files\R\R-4.2.0\bin\Rscript.exe",
        ]
    else:
        # Paso 2b: Ubicaciones comunes en Linux y macOS
        common_paths = [
            "/usr/bin/Rscript",
            "/usr/local/bin/Rscript",
            "/opt/R/bin/Rscript",
            "/opt/homebrew/bin/Rscript",   # macOS Apple Silicon (Homebrew)
            "/usr/local/opt/r/bin/Rscript", # macOS Intel (Homebrew)
        ]

    for path in common_paths:
        if Path(path).exists():
            return path

    return None


def verify_r_installation() -> tuple[bool, str]:
    """(disponible, ruta) o (False, instrucciones de instalacion)."""
    rscript = find_rscript()
    if rscript:
        return True, rscript
    return False, "Rscript no encontrado en PATH ni rutas comunes. Instala R: https://cran.r-project.org/"
