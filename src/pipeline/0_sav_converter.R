#!/usr/bin/env Rscript
# © Ali Cerna Enciso
# Convertidor SAV → Excel usando R (ultra rápido) con filtrado

library(haven)
library(writexl)
library(yaml)
library(dplyr)

# Obtener argumentos de línea de comandos
args <- commandArgs(trailingOnly = TRUE)

if (length(args) < 1) {
  cat("ERROR: Se requiere la ruta al archivo SAV\n")
  cat("Uso: Rscript 0_sav_converter.R <archivo.sav> [salida.xlsx] [config.yaml]\n")
  quit(status = 1)
}

sav_path <- args[1]
excel_path <- if (length(args) >= 2) args[2] else sub("\\.sav$", ".xlsx", sav_path, ignore.case = TRUE)
config_path <- if (length(args) >= 3) args[3] else "config.yaml"

# Validar que existe el archivo SAV
if (!file.exists(sav_path)) {
  cat(sprintf("ERROR: Archivo SAV no encontrado: %s\n", sav_path))
  quit(status = 1)
}

# Cargar configuración para filtrado
filter_column <- NULL
filter_value <- NULL

if (file.exists(config_path)) {
  config <- read_yaml(config_path)
  if (!is.null(config$data_processing$complex$crime_indicator_column)) {
    filter_column <- config$data_processing$complex$crime_indicator_column
    filter_value <- config$data_processing$complex$crime_indicator_value
  }
}

cat("================================================================================\n")
cat("CONVERSIÓN SAV → EXCEL (R) CON FILTRADO\n")
cat("================================================================================\n")
cat(sprintf("Archivo de entrada:  %s\n", sav_path))
cat(sprintf("Archivo de salida:   %s\n", excel_path))
if (!is.null(filter_column)) {
  cat(sprintf("\n🔍 FILTRADO ACTIVO: %s == %s\n", filter_column, filter_value))
}
cat("\n")

# Leer archivo SAV
cat("⏳ Leyendo archivo SAV...\n")
start_time <- Sys.time()
df <- read_sav(sav_path)
read_time <- Sys.time() - start_time

total_rows_raw <- nrow(df)
total_cols <- ncol(df)

cat(sprintf("\n✓ Archivo SAV leído exitosamente en %.1f segundos\n", as.numeric(read_time)))
cat(sprintf("  - Filas originales: %s\n", format(total_rows_raw, big.mark = ",")))
cat(sprintf("  - Columnas: %d\n", total_cols))

# ============================================================================
# FILTRADO SEGÚN CONFIGURACIÓN
# ============================================================================
if (!is.null(filter_column) && !is.null(filter_value)) {
  cat(sprintf("\n🔍 Aplicando filtro: %s == %s\n", filter_column, filter_value))
  
  if (filter_column %in% names(df)) {
    df_filtered <- df %>% filter(!!sym(filter_column) == filter_value)
    total_rows_filtered <- nrow(df_filtered)
    rows_removed <- total_rows_raw - total_rows_filtered
    
    cat(sprintf("✓ Filtrado completado:\n"))
    cat(sprintf("  - Filas que SÍ cumplen (delitos): %s\n", format(total_rows_filtered, big.mark = ",")))
    cat(sprintf("  - Filas eliminadas (no delitos): %s\n", format(rows_removed, big.mark = ",")))
    cat(sprintf("  - Reducción: %.1f%%\n", (rows_removed / total_rows_raw) * 100))
    
    df <- df_filtered
    total_rows <- total_rows_filtered
  } else {
    cat(sprintf("⚠️  Advertencia: Columna '%s' no encontrada. No se aplicó filtro.\n", filter_column))
    total_rows <- total_rows_raw
  }
} else {
  cat("\nℹ️  Sin filtrado (no configurado)\n")
  total_rows <- total_rows_raw
}

# ============================================================================
# GUARDAR COMO EXCEL
# ============================================================================
excel_max_rows <- 1048576

if (total_rows >= excel_max_rows) {
  cat(sprintf("\n❌ ERROR: Incluso después del filtrado, hay %s filas (límite Excel: %s)\n", 
              format(total_rows, big.mark = ","), 
              format(excel_max_rows, big.mark = ",")))
  cat("   Por favor ajusta los filtros en config.yaml\n")
  quit(status = 1)
}

cat("\n⏳ Guardando Excel...\n")
cat("   ℹ️  Usando motor: writexl (R - ultra rápido)\n")

# ============================================================================
# FIDELIDAD DIRECTA AL SAV
# - Las columnas character del SAV ya conservan ceros a la izquierda.
# - Las columnas numéricas se exportan como numéricas, sin zero-padding.
# Si alguna variable numérica debe tratarse después como código, esa regla debe
# declararse fuera de este conversor (por ejemplo en config o en el script que
# realmente la consume).
# ============================================================================
cat("   ℹ️  Exportando valores del SAV sin zero-padding adicional\n")

write_start <- Sys.time()
write_xlsx(df, excel_path)
write_time <- Sys.time() - write_start

output_path <- excel_path
file_format <- "Excel (XLSX)"

# Calcular tamaño del archivo
file_size_mb <- file.info(output_path)$size / (1024 * 1024)

total_time <- Sys.time() - start_time

cat(sprintf("\n✓ Conversión completada en %.1f segundos\n", as.numeric(total_time)))
cat(sprintf("  - Tiempo de lectura: %.1f seg\n", as.numeric(read_time)))
cat(sprintf("  - Tiempo de filtrado + escritura: %.1f seg\n", as.numeric(write_time)))
cat(sprintf("  - Formato: %s\n", file_format))
cat(sprintf("  - Archivo generado: %s\n", basename(output_path)))
cat(sprintf("  - Filas finales: %s\n", format(total_rows, big.mark = ",")))
cat(sprintf("  - Tamaño: %.2f MB\n", file_size_mb))
cat("================================================================================\n\n")
