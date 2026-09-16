#!/usr/bin/env Rscript
# © Ali Cerna Enciso
# Procesador de datos: Excel a JSONL con limpieza y agrupación (R nativo)
# Réplica 100% de 1_data_processor.py

library(readxl)
library(dplyr)
library(stringr)
library(jsonlite)
library(yaml)

# Operador %||% (null coalescing) — compatible con R < 4.4
if (!exists("%||%")) `%||%` <- function(a, b) if (is.null(a) || length(a) == 0) b else a

# Argumentos de línea de comandos
args <- commandArgs(trailingOnly = TRUE)

if (length(args) < 4) {
  cat("ERROR: Argumentos insuficientes\n")
  cat("Uso: Rscript 1_data_processor.R <input_excel> <output_processed> <output_rejected> <reports_dir> <config_yaml>\n")
  quit(status = 1)
}

input_excel_path <- args[1]
output_processed_path <- args[2]
output_rejected_path <- args[3]
reports_dir <- args[4]
config_yaml_path <- if (length(args) >= 5) args[5] else "config.yaml"

# Cargar configuración
if (file.exists(config_yaml_path)) {
  config <- read_yaml(config_yaml_path)
  
  PROCESSING_MODE <- config$data_processing$mode %||% config$processing_mode %||% "complex"
  
  if (PROCESSING_MODE == "complex") {
    ID_COMPONENTS <- config$data_processing$complex$id_components %||% c("HOGAR", "P201", "ID", "P424_ID")
    EXCEL_TEXT_COLUMN <- config$data_processing$complex$excel_text_column %||% "OBS_400A"
    EXCEL_CODE_COLUMN <- config$data_processing$complex$excel_code_column %||% "P424_ID"
    # NUEVO: Columna indicadora de delito confirmado (P424=1 significa "Sí es delito")
    CRIME_INDICATOR_COLUMN <- config$data_processing$complex$crime_indicator_column %||% NULL
    CRIME_INDICATOR_VALUE <- config$data_processing$complex$crime_indicator_value %||% 1
  } else {
    SIMPLE_ID_COLUMN <- config$data_processing$simple$id_column %||% "ID"
    SIMPLE_CODE_COLUMN <- config$data_processing$simple$code_column
    EXCEL_TEXT_COLUMN <- config$data_processing$simple$text_column %||% "OBSERVACION"
    CRIME_INDICATOR_COLUMN <- NULL
    CRIME_INDICATOR_VALUE <- NULL
  }
  
  # Cargar versión de prompts y códigos permitidos desde definitions
  PROMPTS_VERSION <- config$prompts$version %||% "1"
} else {
  # Fallback
  PROCESSING_MODE <- "complex"
  ID_COMPONENTS <- c("HOGAR", "P201", "ID", "P424_ID")
  EXCEL_TEXT_COLUMN <- "OBS_400A"
  EXCEL_CODE_COLUMN <- "P424_ID"
  SIMPLE_ID_COLUMN <- "ID"
  SIMPLE_CODE_COLUMN <- "CODIGO"
  CRIME_INDICATOR_COLUMN <- NULL
  CRIME_INDICATOR_VALUE <- 1
  PROMPTS_VERSION <- "1"
}

# Cargar códigos permitidos desde definitions de la versión
ALLOWED_CODES <- NULL
if (PROCESSING_MODE == "complex") {
  # Obtener directorio del script (compatible con Rscript)
  get_script_dir <- function() {
    cmdArgs <- commandArgs(trailingOnly = FALSE)
    file_arg <- cmdArgs[grep("^--file=", cmdArgs)]
    if (length(file_arg) > 0) {
      script_path <- sub("^--file=", "", file_arg)
      return(dirname(normalizePath(script_path)))
    }
    return(getwd())
  }
  
  # Construir ruta al config de la versión
  script_dir <- get_script_dir()
  version_config_path <- file.path(dirname(dirname(script_dir)), "src", "prompts", "versions", paste0("v", PROMPTS_VERSION), "config.yaml")
  
  if (file.exists(version_config_path)) {
    version_config <- read_yaml(version_config_path)
    if (!is.null(version_config$definitions)) {
      ALLOWED_CODES <- names(version_config$definitions)
      cat(sprintf("✓ Versión de prompts: v%s\n", PROMPTS_VERSION))
      cat(sprintf("✓ Códigos permitidos según definitions: %s\n", paste(ALLOWED_CODES, collapse = ", ")))
    }
  } else {
    cat(sprintf("⚠️  Advertencia: No se encontró config de versión en '%s'\n", version_config_path))
    cat("   Procesando sin filtro de códigos permitidos.\n")
  }
}

ID_DELITO_COL <- "ID_DELITO_IA"
ID_BASE_PREFIX_COL <- "ID_BASE_INTERNO"
ID_OBSERVATION_COL <- "ID_OBSERVACION_IA"
ROW_ORDER_COL <- "ORDEN_FILA_IA"

MIN_OBS_LENGTH <- 21
MIN_WORDS <- 5

# Función de limpieza de texto (replica limpiar_texto_completo)
limpiar_texto_completo <- function(texto) {
  if (!is.character(texto) || is.na(texto)) {
    return("")
  }
  
  # Quitar dígitos de los primeros 60 caracteres
  if (nchar(texto) > 60) {
    parte_inicial <- substr(texto, 1, 60)
    resto_del_texto <- substr(texto, 61, nchar(texto))
    texto <- paste0(str_remove_all(parte_inicial, "\\d"), resto_del_texto)
  } else {
    texto <- str_remove_all(texto, "\\d")
  }
  
  texto <- str_trim(texto)
  
  # Quitar palabras clave (case insensitive)
  patron_palabras_clave <- "\\b(P\\.?|ITEM|P_?|PREG\\.?|PGR\\.?|PRG\\.?|CAPÍTULO|ITEN|PGTA|I|ALTERNATIVA)\\b"
  texto <- str_replace_all(texto, regex(patron_palabras_clave, ignore_case = TRUE), "")
  
  # Quitar puntuación inicial
  texto <- str_replace(texto, "^[^A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]+", "")
  
  # Normalizar espacios múltiples
  texto <- str_replace_all(texto, "\\s{2,}", " ")
  texto <- str_trim(texto)
  
  return(texto)
}

# Contar palabras alfabéticas
contar_palabras <- function(texto) {
  palabras <- str_extract_all(texto, "[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+")[[1]]
  return(length(palabras))
}

# ============================================================================
# INICIO DEL PROCESAMIENTO
# ============================================================================

cat("📂 Cargando Excel...\n")
start_time <- Sys.time()

# Leer Excel
df <- read_excel(input_excel_path)
total_rows <- nrow(df)

cat(sprintf("✓ Datos cargados: %s registros desde '%s'\n", 
            format(total_rows, big.mark = ","), 
            basename(input_excel_path)))

if (total_rows > 100000) {
  cat(sprintf("⚠️  Archivo grande (%s filas). El procesamiento puede tardar varios minutos.\n", 
              format(total_rows, big.mark = ",")))
}

# Validar columnas
if (PROCESSING_MODE == "complex") {
  required_cols <- c(ID_COMPONENTS, EXCEL_TEXT_COLUMN, EXCEL_CODE_COLUMN)
  # Agregar columna indicadora de delito si está configurada
  if (!is.null(CRIME_INDICATOR_COLUMN) && CRIME_INDICATOR_COLUMN != "") {
    required_cols <- c(required_cols, CRIME_INDICATOR_COLUMN)
  }
} else {
  required_cols <- c(SIMPLE_ID_COLUMN, EXCEL_TEXT_COLUMN)
  if (!is.null(SIMPLE_CODE_COLUMN)) {
    required_cols <- c(required_cols, SIMPLE_CODE_COLUMN)
  }
}

required_cols <- required_cols[!is.na(required_cols)]

if (!all(required_cols %in% colnames(df))) {
  missing_cols <- required_cols[!required_cols %in% colnames(df)]
  cat(sprintf("ERROR: Columnas requeridas no encontradas: %s\n", paste(missing_cols, collapse = ", ")))
  cat(sprintf("Columnas disponibles: %s\n", paste(head(colnames(df), 20), collapse = ", ")))
  quit(status = 1)
}

# ============================================================================
# FILTRO POR INDICADOR DE DELITO (P424 = 1 significa "Sí es delito")
# ============================================================================
if (PROCESSING_MODE == "complex" && !is.null(CRIME_INDICATOR_COLUMN) && CRIME_INDICATOR_COLUMN != "") {
  cat(sprintf("\n🔍 Filtrando por indicador de delito: %s = %s...\n", CRIME_INDICATOR_COLUMN, CRIME_INDICATOR_VALUE))
  
  total_antes_filtro <- nrow(df)
  
  # Convertir columna a numérico para comparación
  df[[CRIME_INDICATOR_COLUMN]] <- as.numeric(df[[CRIME_INDICATOR_COLUMN]])
  
  # Filtrar solo filas donde el indicador coincide (ej: P424 = 1)
  df <- df[df[[CRIME_INDICATOR_COLUMN]] == CRIME_INDICATOR_VALUE & !is.na(df[[CRIME_INDICATOR_COLUMN]]), ]
  
  total_despues_filtro <- nrow(df)
  registros_sin_delito <- total_antes_filtro - total_despues_filtro
  
  cat(sprintf("   -> Registros con delito confirmado (%s=%s): %s\n", 
              CRIME_INDICATOR_COLUMN, CRIME_INDICATOR_VALUE,
              format(total_despues_filtro, big.mark = ",")))
  cat(sprintf("   -> Registros SIN delito (descartados): %s (%.1f%%)\n", 
              format(registros_sin_delito, big.mark = ","),
              (registros_sin_delito / total_antes_filtro) * 100))
  
  if (nrow(df) == 0) {
    cat("ERROR: No hay registros con delito confirmado después del filtro.\n")
    quit(status = 1)
  }
}

# ============================================================================
# INFO: CÓDIGOS DE LA VERSIÓN (Solo informativo, NO se filtra aquí)
# ============================================================================
# El filtrado por versión se hace downstream:
#   - Script 3 (regex_filter): decide qué observaciones van a la API
#   - Script 7 (excel_reporter): marca "NO CORRESPONDE" en el Excel
# Aquí se pasan TODAS las filas con P424=1 para mantener el conteo completo.
if (PROCESSING_MODE == "complex") {
  # Convertir P424_ID a character para consistencia
  df[[EXCEL_CODE_COLUMN]] <- as.character(as.integer(as.numeric(df[[EXCEL_CODE_COLUMN]])))
  
  if (!is.null(ALLOWED_CODES) && length(ALLOWED_CODES) > 0) {
    codigos_en_datos <- unique(df[[EXCEL_CODE_COLUMN]])
    codigos_fuera <- setdiff(codigos_en_datos, ALLOWED_CODES)
    n_fuera <- sum(df[[EXCEL_CODE_COLUMN]] %in% codigos_fuera)
    
    cat(sprintf("\nℹ️  Códigos en datos vs versión v%s:\n", PROMPTS_VERSION))
    cat(sprintf("   -> Total registros: %s\n", format(nrow(df), big.mark = ",")))
    cat(sprintf("   -> Con códigos en versión: %s\n", format(nrow(df) - n_fuera, big.mark = ",")))
    cat(sprintf("   -> Con códigos fuera de versión: %s (se marcarán NO CORRESPONDE)\n", 
                format(n_fuera, big.mark = ",")))
    if (length(codigos_fuera) > 0) {
      cat(sprintf("   -> Códigos fuera: %s\n", paste(sort(as.numeric(codigos_fuera)), collapse = ", ")))
    }
  }
}

# ============================================================================
# 2. GENERACIÓN DE IDENTIFICADORES ÚNICOS
# ============================================================================

cat("\n2. Generando identificadores únicos...\n")

if (PROCESSING_MODE == "complex") {
  if (length(ID_COMPONENTS) < 2) {
    stop("ERROR: ID_COMPONENTS debe tener al menos 2 columnas en modo complex")
  }

  # Convertir componentes de ID a string, manejando NAs
  for (col in ID_COMPONENTS) {
    df[[col]] <- as.character(as.integer(as.numeric(df[[col]])))
    df[[col]][is.na(df[[col]])] <- "NULO"
  }

  if (ROW_ORDER_COL %in% names(df)) {
    df[[ROW_ORDER_COL]] <- as.character(as.integer(as.numeric(df[[ROW_ORDER_COL]])))
  } else {
    df[[ROW_ORDER_COL]] <- as.character(seq_len(nrow(df)))
  }

  observation_components <- ID_COMPONENTS[1:(length(ID_COMPONENTS) - 1)]
  df[[ID_BASE_PREFIX_COL]] <- apply(df[, observation_components], 1, function(row) {
    paste(row, collapse = "-")
  })
  
  # Crear ID_DELITO_IA concatenando componentes + orden de fila interno
  df[[ID_DELITO_COL]] <- apply(df[, c(ID_COMPONENTS, ROW_ORDER_COL)], 1, function(row) {
    paste(row, collapse = "-")
  })

  cat(sprintf("   -> Columna '%s' creada. Ejemplo: %s\n", ID_DELITO_COL, df[[ID_DELITO_COL]][1]))
  cat(sprintf("   -> Prefijo observación '%s'. Ejemplo: %s\n", ID_BASE_PREFIX_COL, df[[ID_BASE_PREFIX_COL]][1]))
  
} else {
  # Modo simple
  if (ROW_ORDER_COL %in% names(df)) {
    df[[ROW_ORDER_COL]] <- as.character(as.integer(as.numeric(df[[ROW_ORDER_COL]])))
  } else {
    df[[ROW_ORDER_COL]] <- as.character(seq_len(nrow(df)))
  }

  df[[ID_DELITO_COL]] <- paste(as.character(df[[SIMPLE_ID_COLUMN]]), df[[ROW_ORDER_COL]], sep = "-")
  df[[ID_BASE_PREFIX_COL]] <- as.character(df[[SIMPLE_ID_COLUMN]])
  df[[ID_OBSERVATION_COL]] <- df[[ID_DELITO_COL]]
  cat(sprintf("   -> ID_DELITO_IA = %s + %s (interno)\n", SIMPLE_ID_COLUMN, ROW_ORDER_COL))
  cat(sprintf("   -> ID observación = ID_DELITO_IA (sin agrupar)\n"))
}

# ============================================================================
# 3. LIMPIEZA Y FILTRADO
# ============================================================================

cat("\n3. Aplicando limpieza y filtros de calidad...\n")

# Limpiar texto
df$observacion_limpia <- sapply(df[[EXCEL_TEXT_COLUMN]], function(x) {
  if (is.na(x)) return("")
  limpiar_texto_completo(as.character(x))
})

# Aplicar filtros
df$temp_nchar <- nchar(df$observacion_limpia)
df$temp_nwords <- sapply(df$observacion_limpia, contar_palabras)

mask_validos <- (df$temp_nchar >= MIN_OBS_LENGTH) & (df$temp_nwords >= MIN_WORDS)

df_limpio <- df[mask_validos, ]
df_rechazados <- df[!mask_validos, ]

# Limpiar columnas temporales
df_limpio <- df_limpio[, !names(df_limpio) %in% c("temp_nchar", "temp_nwords")]
df_rechazados <- df_rechazados[, !names(df_rechazados) %in% c("temp_nchar", "temp_nwords")]

cat(sprintf("   -> Registros válidos: %s\n", format(nrow(df_limpio), big.mark = ",")))

# ============================================================================
# GUARDAR REGISTROS RECHAZADOS
# ============================================================================

if (nrow(df_rechazados) > 0) {
  cat(sprintf("   💾 Guardando %s registros rechazados...\n", format(nrow(df_rechazados), big.mark = ",")))
  
  # Crear directorio si no existe
  dir.create(dirname(output_rejected_path), showWarnings = FALSE, recursive = TRUE)
  
  # Preparar registros rechazados
  rejected_records <- df_rechazados %>%
    select(all_of(c(ID_DELITO_COL, EXCEL_TEXT_COLUMN, "observacion_limpia"))) %>%
    rename(
      id_delito_ia = all_of(ID_DELITO_COL),
      observacion_original = all_of(EXCEL_TEXT_COLUMN)
    )
  
  # Guardar como JSONL
  con <- file(output_rejected_path, "w", encoding = "UTF-8")
  for (i in 1:nrow(rejected_records)) {
    json_line <- toJSON(rejected_records[i, ], auto_unbox = TRUE, na = "null")
    writeLines(json_line, con)
  }
  close(con)
  
  cat(sprintf("   ✓ Registros rechazados guardados en '%s'\n", basename(output_rejected_path)))
}

# ============================================================================
# 4. AGRUPACIÓN
# ============================================================================

cat("\n4. Preparando registros para API...\n")

if (PROCESSING_MODE == "complex") {
  cat("   Agrupando registros por observación única...\n")
  
  df_agrupado <- df_limpio %>%
    group_by(across(all_of(c(ID_BASE_PREFIX_COL, "observacion_limpia")))) %>%
    summarise(
      first_row_order = min(as.integer(.data[[ROW_ORDER_COL]]), na.rm = TRUE),
      codigos_delito = list(sort(unique(as.character(as.integer(as.numeric(.data[[EXCEL_CODE_COLUMN]])[!is.na(.data[[EXCEL_CODE_COLUMN]])]))))),
      ids_delito_originales = list(sort(unique(.data[[ID_DELITO_COL]]))),
      .groups = "drop"
    )

  df_agrupado[[ID_OBSERVATION_COL]] <- paste(df_agrupado[[ID_BASE_PREFIX_COL]], df_agrupado$first_row_order, sep = "-")
  df_agrupado <- df_agrupado[, c(ID_OBSERVATION_COL, ID_BASE_PREFIX_COL, "observacion_limpia", "codigos_delito", "ids_delito_originales")]
  
  cat(sprintf("   -> Registros agrupados: %s → %s observaciones únicas\n", 
              format(nrow(df_limpio), big.mark = ","),
              format(nrow(df_agrupado), big.mark = ",")))
  
} else {
  # Modo simple
  cat("   Sin agrupación (modo simple, ID único por fila)...\n")
  
  cols_to_select <- c(ID_OBSERVATION_COL, ID_BASE_PREFIX_COL, "observacion_limpia", ID_DELITO_COL)
  if (!is.null(SIMPLE_CODE_COLUMN)) {
    cols_to_select <- c(cols_to_select, SIMPLE_CODE_COLUMN)
  }
  
  df_agrupado <- df_limpio[, cols_to_select]
  
  # Procesar códigos
  if (!is.null(SIMPLE_CODE_COLUMN)) {
    df_agrupado$codigos_delito <- lapply(df_agrupado[[SIMPLE_CODE_COLUMN]], function(x) {
      if (is.na(x)) return(list())
      return(list(as.character(as.integer(x))))
    })
  } else {
    df_agrupado$codigos_delito <- lapply(1:nrow(df_agrupado), function(i) list())
  }
  
  df_agrupado$ids_delito_originales <- lapply(df_agrupado[[ID_DELITO_COL]], function(x) list(x))
  
  # Seleccionar columnas finales
  df_agrupado <- df_agrupado[, c(ID_OBSERVATION_COL, ID_BASE_PREFIX_COL, "observacion_limpia", "codigos_delito", "ids_delito_originales")]
  
  cat(sprintf("   -> Registros procesados: %s (sin cambios, 1:1)\n", format(nrow(df_agrupado), big.mark = ",")))
}

# ============================================================================
# REPORTE DE AGRUPACIÓN
# ============================================================================

cat("\n")
cat(paste(rep("-", 50), collapse = ""), "\n")
cat(" REPORTE DE AGRUPACIÓN\n")
cat(paste(rep("-", 50), collapse = ""), "\n")

filas_antes <- nrow(df_limpio)
filas_despues <- nrow(df_agrupado)

if (filas_antes > 0) {
  reduccion_pct <- (1 - filas_despues / filas_antes) * 100
  cat(sprintf("Registros procesados: %s → %s\n", 
              format(filas_antes, big.mark = ","),
              format(filas_despues, big.mark = ",")))
  cat(sprintf("Reducción: %s registros (%.2f%%)\n", 
              format(filas_antes - filas_despues, big.mark = ","),
              reduccion_pct))
}

# Verificación de consistencia
obs_unicas_por_id_base <- df_limpio %>%
  group_by(across(all_of(ID_BASE_PREFIX_COL))) %>%
  summarise(n_unicas = n_distinct(observacion_limpia), .groups = "drop")

ids_inconsistentes <- obs_unicas_por_id_base %>% filter(n_unicas > 1)

if (nrow(ids_inconsistentes) == 0) {
  cat("Verificación: Consistencia de observaciones confirmada\n")
} else {
  cat(sprintf("Advertencia: %s ID_BASE con observaciones inconsistentes\n", nrow(ids_inconsistentes)))
  ejemplos <- head(ids_inconsistentes[[ID_BASE_PREFIX_COL]], 3)
  cat(sprintf("Ejemplos: %s\n", paste(ejemplos, collapse = ", ")))
}

cat(paste(rep("-", 50), collapse = ""), "\n")

# ============================================================================
# 5. GUARDAR DATASET FINAL
# ============================================================================

cat("\n5. Generando archivo de salida...\n")

# Crear directorio si no existe
dir.create(dirname(output_processed_path), showWarnings = FALSE, recursive = TRUE)

# Guardar como JSONL
con <- file(output_processed_path, "w", encoding = "UTF-8")

for (i in 1:nrow(df_agrupado)) {
  row <- df_agrupado[i, ]
  
  # IMPORTANTE: Asegurar que codigos_delito e ids_delito_originales siempre sean arrays JSON,
  # incluso cuando tienen un solo elemento. auto_unbox=TRUE convierte vectores de 1 elemento
  # en escalares ("20" en vez de ["20"]), lo cual causa que Python itere sobre caracteres.
  codigos <- unlist(row$codigos_delito)
  ids_orig <- unlist(row$ids_delito_originales)
  
  # Forzar que siempre sean arrays: serializar manualmente estos campos
  codigos_json <- paste0("[", paste0('"', codigos, '"', collapse = ","), "]")
  ids_json <- paste0("[", paste0('"', ids_orig, '"', collapse = ","), "]")
  
  # Construir el content del assistant como JSON string con arrays garantizados
  assistant_json <- paste0('{"codigos_delito":', codigos_json, ',"ids_delito_originales":', ids_json, '}')
  
  json_line <- list(
    id = row[[ID_OBSERVATION_COL]],
    messages = list(
      list(role = "system", content = "P0P"),
      list(role = "user", content = row$observacion_limpia),
      list(role = "assistant", content = assistant_json)
    )
  )
  
  writeLines(toJSON(json_line, auto_unbox = TRUE), con)
}

close(con)

total_time <- Sys.time() - start_time

cat(sprintf("   -> Dataset procesado guardado: '%s'\n", basename(output_processed_path)))
cat(sprintf("\n✓ Procesamiento completado en %.1f segundos\n", as.numeric(total_time)))
cat(sprintf("   Registros finales: %s\n", format(nrow(df_agrupado), big.mark = ",")))
