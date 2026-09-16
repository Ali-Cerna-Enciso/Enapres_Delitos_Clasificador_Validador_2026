#!/usr/bin/env Rscript
# requirements.R — paquetes R del proyecto

pkgs <- c(
  "haven",       # Leer archivos .sav (SPSS)
  "writexl",     # Escribir archivos .xlsx
  "readxl",      # Leer archivos .xlsx
  "yaml",        # Leer archivos .yaml
  "dplyr",       # Manipulación de datos
  "stringr",     # Manipulación de cadenas
  "jsonlite",    # Leer/escribir JSON
  "openxlsx",    # Crear/editar Excel con formato
  "data.table"   # Procesamiento de tablas grande/rápido
)

missing <- pkgs[!pkgs %in% rownames(installed.packages())]

if (length(missing) == 0) {
  cat("✓ Todos los paquetes ya están instalados.\n")
} else {
  cat(sprintf("Instalando %d paquete(s): %s\n", length(missing), paste(missing, collapse = ", ")))
  install.packages(missing, repos = "https://cloud.r-project.org")
  cat("✓ Instalación completa.\n")
}
