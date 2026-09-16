#!/usr/bin/env Rscript
# © Ali Cerna Enciso
# Script independiente: Convertidor SAV → Excel (cualquier capítulo)
# Convierte archivos .sav a Excel respetando al 100% los valores de cada columna
# Salida en carpeta results/

library(haven)
library(writexl)

# Obtener argumentos de línea de comandos
args <- commandArgs(trailingOnly = TRUE)

if (length(args) < 1) {
  cat("ERROR: Se requiere el nombre del archivo SAV\n")
  cat("Uso: Rscript sav_to_excel_standalone.R <nombre_archivo.sav> [nombre_salida.xlsx]\n")
  cat("\nEjemplos:\n")
  cat("  Rscript sav_to_excel_standalone.R CAP400A.sav\n")
  cat("  Rscript sav_to_excel_standalone.R archivo_ejemplo.sav mi_salida.xlsx\n")
  cat("\nNota: El script buscará el archivo en data/raw/ y guardará en data/results/\n")
  quit(status = 1)
}

sav_filename <- args[1]
output_filename <- if (length(args) >= 2) args[2] else sub("\\.sav$", ".xlsx", sav_filename, ignore.case = TRUE)

# Rutas de entrada y salida
sav_path <- file.path("data", "raw", sav_filename)
results_dir <- "data/results"
output_path <- file.path(results_dir, output_filename)

# Validar que existe el archivo SAV
if (!file.exists(sav_path)) {
  cat(sprintf("ERROR: Archivo SAV no encontrado: %s\n", sav_path))
  cat("\nVerifique que el archivo existe en la carpeta data/raw/\n")
  quit(status = 1)
}

# Crear carpeta de resultados si no existe
if (!dir.exists(results_dir)) {
  dir.create(results_dir, recursive = TRUE)
  cat(sprintf("✓ Carpeta de resultados creada: %s\n", results_dir))
}

cat("================================================================================\n")
cat("CONVERSIÓN SAV → EXCEL (INDEPENDIENTE)\n")
cat("================================================================================\n")
cat(sprintf("Archivo de entrada:  %s\n", sav_path))
cat(sprintf("Archivo de salida:   %s\n", output_path))
cat("\n")

# Leer archivo SAV
cat("⏳ Leyendo archivo SAV...\n")
start_time <- Sys.time()

# Leer SAV sin aplicar formatos de valores (respeta valores originales)
df <- read_sav(sav_path, user_na = FALSE)

read_time <- Sys.time() - start_time

total_rows <- nrow(df)
total_cols <- ncol(df)

cat(sprintf("\n✓ Archivo SAV leído exitosamente en %.1f segundos\n", as.numeric(read_time)))
cat(sprintf("  - Filas: %s\n", format(total_rows, big.mark = ",")))
cat(sprintf("  - Columnas: %d\n", total_cols))

# Verificar límite de Excel
excel_max_rows <- 1048576

if (total_rows >= excel_max_rows) {
  cat(sprintf("\n❌ ERROR: El archivo tiene %s filas (límite Excel: %s)\n", 
              format(total_rows, big.mark = ","), 
              format(excel_max_rows, big.mark = ",")))
  cat("   No se puede convertir directamente a Excel.\n")
  quit(status = 1)
}

# Guardar como Excel
cat("\n⏳ Guardando Excel...\n")
cat("   ℹ️  Motor: writexl (R - ultra rápido)\n")
cat("   ℹ️  Los valores originales se mantienen sin modificación\n")

write_start <- Sys.time()
write_xlsx(df, output_path)
write_time <- Sys.time() - write_start

# Calcular tamaño del archivo
file_size_mb <- file.info(output_path)$size / (1024 * 1024)

total_time <- Sys.time() - start_time

cat(sprintf("\n✓ Conversión completada en %.1f segundos\n", as.numeric(total_time)))
cat(sprintf("  - Tiempo de lectura: %.1f seg\n", as.numeric(read_time)))
cat(sprintf("  - Tiempo de escritura: %.1f seg\n", as.numeric(write_time)))
cat(sprintf("  - Formato: Excel (XLSX)\n"))
cat(sprintf("  - Archivo generado: %s\n", output_path))
cat(sprintf("  - Filas: %s\n", format(total_rows, big.mark = ",")))
cat(sprintf("  - Columnas: %d\n", total_cols))
cat(sprintf("  - Tamaño: %.2f MB\n", file_size_mb))
cat("================================================================================\n\n")
