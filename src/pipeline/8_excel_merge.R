#!/usr/bin/env Rscript
# © Ali Cerna Enciso
# ============================================================================
# Script 8: Fusionador de Excel Original con Análisis (Versión R - Ultra Rápida)
# ============================================================================
# MODO COMPLEX:

# ============================================================================

# Cargar librerías necesarias (suprimir avisos benignos de versión patch de R)
suppressWarnings(suppressPackageStartupMessages({
  library(yaml)
  library(readxl)
  library(openxlsx)
  library(data.table)
}))

# Operador %||% (null coalescing) — compatible con R < 4.4
if (!exists("%||%")) `%||%` <- function(a, b) if (is.null(a) || length(a) == 0) b else a

# ============================================================================
# OBTENER DIRECTORIO DEL PROYECTO
# ============================================================================
get_project_root <- function() {
  # Intentar obtener desde argumentos de línea de comandos
  args <- commandArgs(trailingOnly = FALSE)
  script_path <- NULL
  
  for (arg in args) {
    if (grepl("--file=", arg)) {
      script_path <- sub("--file=", "", arg)
      break
    }
  }
  
  if (!is.null(script_path)) {
    return(normalizePath(file.path(dirname(script_path), "..", ".."), winslash = "/"))
  }
  
  # Fallback: directorio de trabajo actual
  return(normalizePath(getwd(), winslash = "/"))
}

PROJECT_ROOT <- get_project_root()

# ============================================================================
# CARGAR CONFIGURACIÓN
# ============================================================================
config_path <- file.path(PROJECT_ROOT, "config.yaml")

if (!file.exists(config_path)) {
  stop(sprintf("ERROR: No se encontró config.yaml en: %s", config_path))
}

config <- yaml::read_yaml(config_path)

# Extraer configuración
# Fallback: si dataset_name no está en config.yaml, usar variable de entorno
# (Python la establece automáticamente al detectar el SAV en raw_subfolder)
DATASET_NAME <- config$dataset_name %||% Sys.getenv("DATASET_NAME", unset = "")
if (!nzchar(DATASET_NAME)) stop("ERROR: dataset_name no encontrado en config.yaml ni en variable de entorno DATASET_NAME")
PROCESSING_MODE <- config$processing_mode %||% "complex"

# Configuración de modo complex
if (PROCESSING_MODE == "complex") {
  ID_COMPONENTS <- config$data_processing$complex$id_components
  ROW_ORDER_COL <- "ORDEN_FILA_IA"
  EXCEL_CODE_COLUMN <- config$data_processing$complex$excel_code_column %||% "P424_ID"
  CRIME_INDICATOR_COLUMN <- config$data_processing$complex$crime_indicator_column %||% NULL
  CRIME_INDICATOR_VALUE <- config$data_processing$complex$crime_indicator_value %||% 1
  # Columnas IA para el Excel final (MATCH_DELITO se renombrará a COINCIDENCIA tras el merge)
  COLUMNS_TO_COPY <- c("MATCH_DELITO", "JUSTIFICACION_ACIERTO", "RAZONAMIENTO_GENERAL")
} else {
  ID_COLUMN <- config$data_processing$simple$id_column %||% "ID"
  EXCEL_CODE_COLUMN <- NULL
  CRIME_INDICATOR_COLUMN <- NULL
  CRIME_INDICATOR_VALUE <- NULL
  COLUMNS_TO_COPY <- c("RAZONAMIENTO_GENERAL")
}

# Cargar códigos permitidos desde definitions de la versión
PROMPTS_VERSION <- config$prompts$version %||% "1"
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
  }
}

# Rutas de archivos
# Respetar raw_subfolder si está configurado (env var pasada desde Python)
raw_subfolder_env <- Sys.getenv("RAW_SUBFOLDER", unset = "")
if (nzchar(raw_subfolder_env)) {
  RAW_DIR <- file.path(PROJECT_ROOT, "data", "raw", raw_subfolder_env)
} else {
  RAW_DIR <- file.path(PROJECT_ROOT, "data", "raw")
}
PROCESSED_DIR <- file.path(PROJECT_ROOT, "data", "processed", DATASET_NAME)
RESULTS_BASE <- file.path(PROJECT_ROOT, "data", "results")

# Carpeta activa de resultados del pipeline
RUN_RESULTS_DIR <- Sys.getenv("ENAPRES_RESULTS_RUN_DIR", unset = "")
if (nzchar(RUN_RESULTS_DIR)) {
  OUTPUT_FOLDER <- RUN_RESULTS_DIR
} else {
  latest_candidates <- Sys.glob(file.path(RESULTS_BASE, paste0(DATASET_NAME, "_*")))
  latest_candidates <- latest_candidates[dir.exists(latest_candidates)]
  if (length(latest_candidates) > 0) {
    OUTPUT_FOLDER <- sort(latest_candidates)[length(latest_candidates)]
  } else {
    OUTPUT_FOLDER <- file.path(RESULTS_BASE, DATASET_NAME)
  }
}
dir.create(OUTPUT_FOLDER, recursive = TRUE, showWarnings = FALSE)
RESULTS_DIR <- OUTPUT_FOLDER

# En complex: usar el Excel preparado si existe (con filtros + columnas nuevas)
PREPARED_EXCEL <- file.path(PROCESSED_DIR, paste0("prepared_", DATASET_NAME, ".xlsx"))
if (PROCESSING_MODE == "complex" && file.exists(PREPARED_EXCEL)) {
  ORIGINAL_EXCEL <- PREPARED_EXCEL
  cat(sprintf("\u2713 Usando Excel preparado: %s\n", basename(ORIGINAL_EXCEL)))
} else {
  ORIGINAL_EXCEL <- file.path(RAW_DIR, paste0(DATASET_NAME, ".xlsx"))
}
ANALYSIS_EXCEL <- file.path(RESULTS_DIR, paste0("analisis_", DATASET_NAME, ".xlsx"))
# El validado se guarda directamente en la carpeta activa del run
OUTPUT_EXCEL <- file.path(OUTPUT_FOLDER, paste0("validado_", DATASET_NAME, ".xlsx"))
SCHEMA_CONFIG_PATH <- file.path(PROJECT_ROOT, "src", "config", "final_output_schema.yaml")

if (!file.exists(SCHEMA_CONFIG_PATH)) {
  stop(sprintf("ERROR: No se encontró final_output_schema.yaml en: %s", SCHEMA_CONFIG_PATH))
}

schema_config <- yaml::read_yaml(SCHEMA_CONFIG_PATH)

variant_alias_rows <- schema_config$variant_aliases %||% list()

# ============================================================================
# ORDEN DE COLUMNAS PARA EL EXCEL FINAL (modo complex)
# Basado en Obs_400A_001.xlsx — 107 columnas SAV/nuevas + 2 columnas IA al final
# ============================================================================
FINAL_COLUMN_ORDER <- unlist(schema_config$final_column_order %||% list(), use.names = FALSE)

# Columnas IA al final
AI_COLUMNS <- unlist(schema_config$ai_columns %||% list(), use.names = FALSE)

SCHEMA_STANDARD <- "estandar"
SCHEMA_OVERSAMPLE <- "sobremuestra"
SCHEMA_MIXED <- "mixto"
SCHEMA_UNKNOWN <- "indeterminado"

if (length(variant_alias_rows) > 0) {
  SCHEMA_COLUMN_ALIASES <- setNames(
    vapply(variant_alias_rows, function(item) item$oversample %||% "", character(1)),
    vapply(variant_alias_rows, function(item) item$standard %||% "", character(1))
  )
} else {
  SCHEMA_COLUMN_ALIASES <- c()
}

STANDARD_ONLY_OPTIONAL_COLUMNS <- unlist(schema_config$standard_only_optional_columns %||% list(), use.names = FALSE)
GLOBALLY_OPTIONAL_COLUMNS <- unlist(schema_config$globally_optional_columns %||% list(), use.names = FALSE)

SCHEMA_STATUS_LABELS <- c(
  estandar = "estandar limpio",
  sobremuestra = "sobremuestra limpio",
  mixto = "cruce entre estandar y sobremuestra",
  indeterminado = "sin columnas variantes suficientes para inferir esquema"
)

resolve_variant_schema <- function(available_cols) {
  available_cols <- unique(available_cols)

  standard_only <- character(0)
  oversample_only <- character(0)
  duplicated <- character(0)
  missing_pairs <- character(0)

  for (standard_col in names(SCHEMA_COLUMN_ALIASES)) {
    oversample_col <- unname(SCHEMA_COLUMN_ALIASES[[standard_col]])
    has_standard <- standard_col %in% available_cols
    has_oversample <- oversample_col %in% available_cols

    if (has_standard && has_oversample) {
      duplicated <- c(duplicated, sprintf("%s | %s", standard_col, oversample_col))
    } else if (has_standard) {
      standard_only <- c(standard_only, standard_col)
    } else if (has_oversample) {
      oversample_only <- c(oversample_only, oversample_col)
    } else {
      missing_pairs <- c(missing_pairs, sprintf("%s | %s", standard_col, oversample_col))
    }
  }

  if (length(standard_only) > 0 && length(oversample_only) == 0 && length(duplicated) == 0) {
    schema_status <- SCHEMA_STANDARD
  } else if (length(oversample_only) > 0 && length(standard_only) == 0 && length(duplicated) == 0) {
    schema_status <- SCHEMA_OVERSAMPLE
  } else if (length(standard_only) > 0 || length(oversample_only) > 0 || length(duplicated) > 0) {
    if (length(standard_only) > 0 && length(oversample_only) == 0) {
      schema_status <- SCHEMA_STANDARD
    } else if (length(oversample_only) > 0 && length(standard_only) == 0) {
      schema_status <- SCHEMA_OVERSAMPLE
    } else {
      schema_status <- SCHEMA_MIXED
    }
  } else {
    schema_status <- SCHEMA_UNKNOWN
  }

  if (identical(schema_status, SCHEMA_STANDARD)) {
    preferred_schema <- SCHEMA_STANDARD
  } else if (identical(schema_status, SCHEMA_OVERSAMPLE)) {
    preferred_schema <- SCHEMA_OVERSAMPLE
  } else if (length(oversample_only) > length(standard_only)) {
    preferred_schema <- SCHEMA_OVERSAMPLE
  } else {
    preferred_schema <- SCHEMA_STANDARD
  }

  resolved_order <- character(0)
  selected_standard <- character(0)
  selected_oversample <- character(0)
  missing_plain <- character(0)
  missing_standard_only <- character(0)
  unresolved_aliases <- character(0)

  for (column_name in FINAL_COLUMN_ORDER) {
    if (!column_name %in% names(SCHEMA_COLUMN_ALIASES)) {
      if (column_name %in% available_cols) {
        resolved_order <- c(resolved_order, column_name)
      } else if (column_name %in% GLOBALLY_OPTIONAL_COLUMNS) {
        next
      } else if (column_name %in% STANDARD_ONLY_OPTIONAL_COLUMNS && identical(preferred_schema, SCHEMA_OVERSAMPLE)) {
        missing_standard_only <- c(missing_standard_only, column_name)
      } else {
        missing_plain <- c(missing_plain, column_name)
      }
      next
    }

    alias_column <- unname(SCHEMA_COLUMN_ALIASES[[column_name]])
    has_standard <- column_name %in% available_cols
    has_oversample <- alias_column %in% available_cols

    if (has_standard && !has_oversample) {
      resolved_order <- c(resolved_order, column_name)
      selected_standard <- c(selected_standard, column_name)
    } else if (has_oversample && !has_standard) {
      resolved_order <- c(resolved_order, alias_column)
      selected_oversample <- c(selected_oversample, alias_column)
    } else if (has_standard && has_oversample) {
      chosen_column <- if (identical(preferred_schema, SCHEMA_OVERSAMPLE)) alias_column else column_name
      resolved_order <- c(resolved_order, chosen_column)
      if (identical(chosen_column, column_name)) {
        selected_standard <- c(selected_standard, column_name)
      } else {
        selected_oversample <- c(selected_oversample, alias_column)
      }
    } else {
      unresolved_aliases <- c(unresolved_aliases, sprintf("%s | %s", column_name, alias_column))
    }
  }

  summary_line <- unname(SCHEMA_STATUS_LABELS[[schema_status]])
  if (identical(schema_status, SCHEMA_MIXED)) {
    summary_line <- sprintf("%s | prioridad de resolucion: %s", summary_line, preferred_schema)
  }

  list(
    schema_status = schema_status,
    preferred_schema = preferred_schema,
    summary_line = summary_line,
    selected_standard = selected_standard,
    selected_oversample = selected_oversample,
    duplicated = duplicated,
    missing_pairs = missing_pairs,
    missing_plain = missing_plain,
    missing_standard_only = missing_standard_only,
    unresolved_aliases = unresolved_aliases,
    resolved_order = resolved_order
  )
}

print_variant_schema_report <- function(report) {
  cat(sprintf("   🧭 Esquema de columnas variantes: %s\n", report$summary_line))

  if (length(report$selected_standard) > 0) {
    cat(sprintf("      - Nombres estandar usados: %s\n", paste(report$selected_standard, collapse = ", ")))
  }

  if (length(report$selected_oversample) > 0) {
    cat(sprintf("      - Nombres sobremuestra usados: %s\n", paste(report$selected_oversample, collapse = ", ")))
  }

  if (length(report$duplicated) > 0) {
    cat(sprintf(
      "      - Ambos formatos coexistieron en: %s | prioridad aplicada: %s\n",
      paste(report$duplicated, collapse = ", "),
      report$preferred_schema
    ))
  }

  if (length(report$missing_standard_only) > 0) {
    cat(sprintf(
      "      - Columnas exclusivas del esquema estandar ausentes: %s\n",
      paste(report$missing_standard_only, collapse = ", ")
    ))
  }

  if (length(report$unresolved_aliases) > 0) {
    cat(sprintf(
      "      - Variantes no encontradas ni en estandar ni en sobremuestra: %s\n",
      paste(report$unresolved_aliases, collapse = ", ")
    ))
  }
}

collect_dynamic_consistency_columns <- function(available_cols) {
  available_cols <- unique(available_cols)

  obs_cols <- available_cols[grepl("^OBSERVACION_CONSISTENCIA\\.[0-9]+$", available_cols)]
  resp_cols <- available_cols[grepl("^(RESPUESTA_CAMPO|JUSTIFICACION_CAMPO)\\.[0-9]+$", available_cols)]

  obs_suffixes <- suppressWarnings(as.integer(sub("^OBSERVACION_CONSISTENCIA\\.", "", obs_cols)))
  resp_suffixes <- suppressWarnings(as.integer(sub("^(RESPUESTA_CAMPO|JUSTIFICACION_CAMPO)\\.", "", resp_cols)))
  suffixes <- sort(unique(c(obs_suffixes, resp_suffixes)))
  suffixes <- suffixes[!is.na(suffixes)]

  ordered_dynamic_cols <- character(0)
  for (suffix in suffixes) {
    obs_col <- paste0("OBSERVACION_CONSISTENCIA.", suffix)
    if (obs_col %in% available_cols) {
      ordered_dynamic_cols <- c(ordered_dynamic_cols, obs_col)
    }

    for (prefix in c("RESPUESTA_CAMPO", "JUSTIFICACION_CAMPO")) {
      resp_col <- paste0(prefix, ".", suffix)
      if (resp_col %in% available_cols) {
        ordered_dynamic_cols <- c(ordered_dynamic_cols, resp_col)
      }
    }
  }

  ordered_dynamic_cols
}

extend_final_order_with_dynamic_consistency_columns <- function(base_order, available_cols) {
  dynamic_cols <- setdiff(collect_dynamic_consistency_columns(available_cols), base_order)

  if (length(dynamic_cols) == 0) {
    return(list(final_order = base_order, dynamic_cols = character(0)))
  }

  insert_after <- length(base_order)
  if ("JUSTIFICACION_CAMPO" %in% base_order) {
    insert_after <- match("JUSTIFICACION_CAMPO", base_order)
  } else if ("OBSERVACION_CONSISTENCIA" %in% base_order) {
    insert_after <- match("OBSERVACION_CONSISTENCIA", base_order)
  }

  list(
    final_order = append(base_order, dynamic_cols, after = insert_after),
    dynamic_cols = dynamic_cols
  )
}

# ============================================================================
# FUNCIONES AUXILIARES
# ============================================================================

get_available_filename <- function(base_path) {
  # Si no existe o se puede escribir, usar el nombre base
  if (!file.exists(base_path)) {
    return(base_path)
  }
  
  # Intentar verificar si está bloqueado
  tryCatch({
    con <- file(base_path, "a")
    close(con)
    return(base_path)
  }, error = function(e) {
    # Archivo bloqueado, buscar nombre alternativo
    dir_name <- dirname(base_path)
    base_name <- tools::file_path_sans_ext(basename(base_path))
    ext <- tools::file_ext(base_path)
    
    for (version in 1:100) {
      new_path <- file.path(dir_name, sprintf("%s_%d.%s", base_name, version, ext))
      if (!file.exists(new_path)) {
        cat(sprintf("⚠️  Archivo '%s' está bloqueado. Guardando como: '%s'\n", 
                    basename(base_path), basename(new_path)))
        return(new_path)
      }
    }
    stop("No se pudo encontrar nombre disponible después de 100 intentos")
  })
}

format_time <- function(seconds) {
  if (seconds < 60) {
    return(sprintf("%.1f segundos", seconds))
  } else {
    mins <- floor(seconds / 60)
    secs <- seconds %% 60
    return(sprintf("%d min %.1f seg", mins, secs))
  }
}

sanitize_excel_text_columns <- function(df) {
  invalid_xml_codes <- c(1:8, 11, 12, 14:31)
  text_columns <- names(df)[vapply(df, function(col) is.character(col) || is.factor(col), logical(1))]
  cleaned_cells <- 0L

  if (length(text_columns) == 0) {
    return(list(data = df, cleaned_cells = cleaned_cells))
  }

  for (column_name in text_columns) {
    values <- as.character(df[[column_name]])
    original_values <- values
    values <- enc2utf8(values)

    for (code in invalid_xml_codes) {
      values <- gsub(intToUtf8(code), "", values, fixed = TRUE)
    }

    cleaned_cells <- cleaned_cells + sum(
      !is.na(original_values) & !is.na(values) & original_values != values
    )

    df[[column_name]] <- values
  }

  list(data = df, cleaned_cells = cleaned_cells)
}

# ============================================================================
# PROCESO PRINCIPAL
# ============================================================================

cat("\n")
cat(strrep("=", 80), "\n")
cat("FUSIÓN CON EXCEL ORIGINAL (R - Ultra Rápido)\n")
cat(strrep("=", 80), "\n")
cat(sprintf("Dataset: %s\n", DATASET_NAME))
cat(sprintf("Modo: %s\n", toupper(PROCESSING_MODE)))
cat(strrep("=", 80), "\n\n")

start_time <- Sys.time()

# Verificar archivos
if (!file.exists(ORIGINAL_EXCEL)) {
  stop(sprintf("ERROR: No se encuentra archivo original: %s", ORIGINAL_EXCEL))
}

if (!file.exists(ANALYSIS_EXCEL)) {
  stop(sprintf("ERROR: No se encuentra archivo de análisis: %s", ANALYSIS_EXCEL))
}

# ============================================================================
# CARGAR DATOS
# ============================================================================

cat("1. Cargando datos...\n")

# Cargar Excel original (con data.table para velocidad)
# IMPORTANTE: col_types = "text" evita que R interprete columnas 0/1 como TRUE/FALSE
cat(sprintf("   📂 Cargando Excel original: %s\n", basename(ORIGINAL_EXCEL)))
load_start <- Sys.time()
df_original <- setDT(read_excel(ORIGINAL_EXCEL, col_types = "text"))  # Leer TODO como texto
load_time <- as.numeric(difftime(Sys.time(), load_start, units = "secs"))
cat(sprintf("   ✓ Cargado: %s filas en %s\n", 
            format(nrow(df_original), big.mark = ","), 
            format_time(load_time)))

# ============================================================================
# APLICAR FILTROS AL EXCEL ORIGINAL (SOLO EN MODO COMPLEX, solo si NO es preparado)
# ============================================================================
if (PROCESSING_MODE == "complex" && !file.exists(PREPARED_EXCEL)) {
  # Solo filtrar si NO estamos usando el Excel preparado (ya viene filtrado)
  if (!is.null(CRIME_INDICATOR_COLUMN) && CRIME_INDICATOR_COLUMN != "") {
    cat("\n2. Aplicando filtros al Excel original...\n")
    
    total_original <- nrow(df_original)
    
    df_original[[CRIME_INDICATOR_COLUMN]] <- as.numeric(df_original[[CRIME_INDICATOR_COLUMN]])
    df_original <- df_original[df_original[[CRIME_INDICATOR_COLUMN]] == CRIME_INDICATOR_VALUE & !is.na(df_original[[CRIME_INDICATOR_COLUMN]]), ]
    
    cat(sprintf("      -> Registros restantes: %s\n", format(nrow(df_original), big.mark = ",")))
    
    df_original[[EXCEL_CODE_COLUMN]] <- as.character(as.integer(as.numeric(df_original[[EXCEL_CODE_COLUMN]])))
    
    cat(sprintf("\n   ✅ Excel filtrado: %s → %s registros (%.1f%%)\n", 
                format(total_original, big.mark = ","),
                format(nrow(df_original), big.mark = ","),
                (nrow(df_original) / total_original * 100)))
    
    if (nrow(df_original) == 0) {
      stop("ERROR: No hay registros después de aplicar filtros")
    }
  }
} else if (PROCESSING_MODE == "complex") {
  cat("\n2. Excel preparado detectado — filtros ya aplicados por 1a_excel_preparer\n")
  cat(sprintf("   ✓ Registros: %s\n", format(nrow(df_original), big.mark = ",")))
  # Convertir P424_ID para consistencia de IDs (set evita copia superficial de data.table)
  if (EXCEL_CODE_COLUMN %in% names(df_original)) {
    set(
      df_original,
      j = EXCEL_CODE_COLUMN,
      value = as.character(as.integer(as.numeric(df_original[[EXCEL_CODE_COLUMN]])))
    )
  }
}

cat(sprintf("\n3. Cargando Excel de análisis...\n"))
cat(sprintf("   📂 Cargando: %s\n", basename(ANALYSIS_EXCEL)))
df_analysis <- setDT(read_excel(ANALYSIS_EXCEL, col_types = "text"))  # Leer TODO como texto
cat(sprintf("   ✓ Cargado: %s filas\n", format(nrow(df_analysis), big.mark = ",")))

# ============================================================================
# MODO COMPLEX: Crear ID y hacer merge
# ============================================================================

if (PROCESSING_MODE == "complex") {
  
  cat("\n4. Generando ID_DELITO_IA en Excel filtrado...\n")
  
  # Convertir componentes de ID a character (set* evita warning de copia superficial)
  for (col in ID_COMPONENTS) {
    if (col %in% names(df_original)) {
      vals <- as.character(as.integer(as.numeric(df_original[[col]])))
      vals[is.na(vals)] <- "NULO"
      set(df_original, j = col, value = vals)
    }
  }

  if (ROW_ORDER_COL %in% names(df_original)) {
    set(
      df_original,
      j = ROW_ORDER_COL,
      value = as.character(as.integer(as.numeric(df_original[[ROW_ORDER_COL]])))
    )
  } else {
    set(df_original, j = ROW_ORDER_COL, value = as.character(seq_len(nrow(df_original))))
  }

  id_cols <- c(ID_COMPONENTS, ROW_ORDER_COL)
  set(
    df_original,
    j = "ID_DELITO_IA",
    value = do.call(paste, c(df_original[, ..id_cols], sep = "-"))
  )
  set(df_original, j = "ROW_ORDER", value = seq_len(nrow(df_original)))

  # Mantener una referencia estable del orden original para validaciones de integridad.
  df_original_reference <- copy(df_original)
  
  cat(sprintf("   ✓ IDs generados: %s únicos\n", 
              format(uniqueN(df_original$ID_DELITO_IA), big.mark = ",")))

  duplicated_original <- unique(df_original$ID_DELITO_IA[duplicated(df_original$ID_DELITO_IA)])
  if (length(duplicated_original) > 0) {
    stop(sprintf(
      "ERROR: El Excel original/preparado tiene %s ID_DELITO_IA duplicados. Ejemplos: %s",
      format(length(duplicated_original), big.mark = ","),
      paste(head(duplicated_original, 5), collapse = ", ")
    ))
  }
  
  # ============================================================================
  # MERGE
  # ============================================================================
  
  cat("\n5. Fusionando datos...\n")
  merge_start <- Sys.time()
  
  # Asegurar que ID_DELITO_IA sea character en ambos
  df_original[, ID_DELITO_IA := as.character(ID_DELITO_IA)]
  df_analysis[, ID_DELITO_IA := as.character(ID_DELITO_IA)]
  
  # Seleccionar solo columnas necesarias del análisis
  cols_analysis <- c("ID_DELITO_IA", intersect(COLUMNS_TO_COPY, names(df_analysis)))
  df_analysis_subset <- df_analysis[, ..cols_analysis]

  duplicated_analysis <- unique(df_analysis_subset$ID_DELITO_IA[duplicated(df_analysis_subset$ID_DELITO_IA)])
  if (length(duplicated_analysis) > 0) {
    stop(sprintf(
      "ERROR: El Excel de análisis tiene %s ID_DELITO_IA duplicados. Ejemplos: %s",
      format(length(duplicated_analysis), big.mark = ","),
      paste(head(duplicated_analysis, 5), collapse = ", ")
    ))
  }

  original_row_count <- nrow(df_original)
  
  # LEFT JOIN usando data.table (muy rápido)
  df_original_keyed <- copy(df_original)
  df_analysis_subset_keyed <- copy(df_analysis_subset)

  setkey(df_original_keyed, ID_DELITO_IA)
  setkey(df_analysis_subset_keyed, ID_DELITO_IA)
  
  df_merged <- merge(df_original_keyed, df_analysis_subset_keyed, by = "ID_DELITO_IA", all.x = TRUE)

  if (nrow(df_merged) != original_row_count) {
    stop(sprintf(
      "ERROR: El merge alteró la cardinalidad del Excel original (%s → %s filas). Revisar duplicados de ID_DELITO_IA.",
      format(original_row_count, big.mark = ","),
      format(nrow(df_merged), big.mark = ",")
    ))
  }

  setorder(df_merged, ROW_ORDER)
  df_merged[, ROW_ORDER := NULL]

  # Validación explícita: OBS_400A debe permanecer idéntica a la base.
  if ("OBS_400A" %in% names(df_original_reference) && "OBS_400A" %in% names(df_merged)) {
    original_obs <- fifelse(is.na(df_original_reference$OBS_400A), "", df_original_reference$OBS_400A)
    merged_obs <- fifelse(is.na(df_merged$OBS_400A), "", df_merged$OBS_400A)

    if (!identical(original_obs, merged_obs)) {
      mismatch_idx <- which(original_obs != merged_obs)
      mismatch_idx <- mismatch_idx[1:min(length(mismatch_idx), 5)]
      examples <- vapply(
        mismatch_idx,
        function(i) sprintf(
          "fila=%s | original=%s | final=%s",
          i + 1,
          substr(shQuote(original_obs[i]), 1, 140),
          substr(shQuote(merged_obs[i]), 1, 140)
        ),
        character(1)
      )
      stop(sprintf(
        "ERROR: OBS_400A cambió de contenido o de orden durante el merge. Ejemplos: %s",
        paste(examples, collapse = " ; ")
      ))
    }

    comparison <- merge(
      df_merged[, .(ID_DELITO_IA, OBS_400A_FINAL = OBS_400A, PRESENTE_FINAL = TRUE)],
      df_original_reference[, .(ID_DELITO_IA, OBS_400A_ORIGINAL = OBS_400A, PRESENTE_ORIGINAL = TRUE)],
      by = "ID_DELITO_IA",
      all = TRUE,
      sort = FALSE
    )

    if (nrow(comparison[is.na(PRESENTE_FINAL) | is.na(PRESENTE_ORIGINAL)]) > 0) {
      examples <- comparison[is.na(PRESENTE_FINAL) | is.na(PRESENTE_ORIGINAL)][1:min(.N, 5)]
      stop(sprintf(
        "ERROR: OBS_400A perdió alineación por ID_DELITO_IA durante el merge. Ejemplos: %s",
        paste(examples$ID_DELITO_IA, collapse = ", ")
      ))
    }

    final_obs <- fifelse(is.na(comparison$OBS_400A_FINAL), "", comparison$OBS_400A_FINAL)
    original_obs_by_id <- fifelse(is.na(comparison$OBS_400A_ORIGINAL), "", comparison$OBS_400A_ORIGINAL)
    if (!all(final_obs == original_obs_by_id)) {
      bad <- comparison[final_obs != original_obs_by_id][1:min(.N, 5)]
      stop(sprintf(
        "ERROR: OBS_400A no coincide con la base al comparar por ID_DELITO_IA. Ejemplos: %s",
        paste(bad$ID_DELITO_IA, collapse = ", ")
      ))
    }
  }
  
  merge_time <- as.numeric(difftime(Sys.time(), merge_start, units = "secs"))
  cat(sprintf("   ✓ Merge completado en %s\n", format_time(merge_time)))
  
  # Renombrar MATCH_DELITO → COINCIDENCIA y rellenar no-procesados
  if ("MATCH_DELITO" %in% names(df_merged)) {
    setnames(df_merged, "MATCH_DELITO", "COINCIDENCIA")
  }
  if ("COINCIDENCIA" %in% names(df_merged)) {
    df_merged[is.na(COINCIDENCIA), COINCIDENCIA := "FALTA OBSERVACIÓN"]
  }

  # ── Aplicar orden de columnas específico (Obs_400A_001) ────────────────
  available_cols <- names(df_merged)
  variant_report <- resolve_variant_schema(available_cols)
  order_extension <- extend_final_order_with_dynamic_consistency_columns(variant_report$resolved_order, available_cols)
  ordered_cols <- order_extension$final_order
  dynamic_consistency_cols <- order_extension$dynamic_cols
  ai_cols <- AI_COLUMNS[AI_COLUMNS %in% available_cols]
  print_variant_schema_report(variant_report)
  if (length(dynamic_consistency_cols) > 0) {
    cat(sprintf(
      "   ✓ Columnas dinámicas de consistencia incluidas: %s\n",
      paste(dynamic_consistency_cols, collapse = ", ")
    ))
  }
  final_cols <- c(ordered_cols, ai_cols)
  
  if (length(variant_report$missing_plain) > 0) {
    cat(sprintf("   ⚠️  Columnas del orden final no encontradas: %s\n", 
                paste(variant_report$missing_plain, collapse = ", ")))
  }
  
  extra_cols <- setdiff(available_cols, c(final_cols, "ID_DELITO_IA", ROW_ORDER_COL))
  if (length(extra_cols) > 0) {
    cat(sprintf("   ℹ️  Columnas del original no incluidas en el orden final: %d\n", 
                length(extra_cols)))
  }
  
  df_merged <- df_merged[, ..final_cols]
  
  # Estadísticas basadas en COINCIDENCIA
  total_rows <- nrow(df_merged)
  if ("COINCIDENCIA" %in% names(df_merged)) {
    records_with_analysis <- sum(df_merged$COINCIDENCIA != "FALTA OBSERVACIÓN", na.rm = TRUE)
    correct <- sum(df_merged$COINCIDENCIA == "VERDADERO", na.rm = TRUE)
    match_rate <- if (records_with_analysis > 0) (correct / records_with_analysis * 100) else 0
  } else {
    records_with_analysis <- 0
    correct <- 0
    match_rate <- 0
  }

  cat(sprintf("\n   📊 Estadísticas:\n"))
  cat(sprintf("      - Total filas: %s\n", format(total_rows, big.mark = ",")))
  cat(sprintf("      - Con análisis IA: %s\n", format(records_with_analysis, big.mark = ",")))
  cat(sprintf("      - VERDADERO (correctos): %s (%.1f%%)\n",
              format(correct, big.mark = ","), match_rate))
  cat(sprintf("      - Columnas finales: %d (orden Obs_400A_001 + IA)\n", length(final_cols)))
  cat(sprintf("      - Esquema variantes: %s\n", variant_report$summary_line))
  
} else {
  # MODO SIMPLE: Solo agregar columna de razonamiento
  cat("\n2. Modo SIMPLE - Agregando RAZONAMIENTO_GENERAL...\n")
  
  df_merged <- copy(df_original)
  
  # Crear mapeo de ID -> Razonamiento
  razonamiento_map <- df_analysis[, .(ID_DELITO_IA, RAZONAMIENTO_GENERAL)]
  setkey(razonamiento_map, ID_DELITO_IA)
  
  # Agregar columna
  df_merged[, ID_TEMP := as.character(get(ID_COLUMN))]
  df_merged <- merge(df_merged, razonamiento_map, 
                     by.x = "ID_TEMP", by.y = "ID_DELITO_IA", all.x = TRUE)
  df_merged[, ID_TEMP := NULL]
  
  cat(sprintf("   ✓ Razonamientos agregados\n"))
}

# ============================================================================
# GUARDAR EXCEL CON FORMATO CONDICIONAL
# ============================================================================

cat("\n4. Guardando Excel con formato condicional...\n")
save_start <- Sys.time()

# Crear directorio si no existe
dir.create(dirname(OUTPUT_EXCEL), showWarnings = FALSE, recursive = TRUE)

# Obtener nombre de archivo disponible
output_file <- get_available_filename(OUTPUT_EXCEL)

# Crear workbook
wb <- createWorkbook()
addWorksheet(wb, "Datos")

match_col <- NA
idx_verde   <- integer(0)
idx_naranja <- integer(0)
idx_gris    <- integer(0)

# Preparar COINCIDENCIA para formato condicional
if (PROCESSING_MODE == "complex" && "COINCIDENCIA" %in% names(df_merged)) {
  match_col <- which(names(df_merged) == "COINCIDENCIA")

  if (length(match_col) > 0) {
    cat(sprintf("   🎨 Preparando formato por COINCIDENCIA...\n"))

    coinc_values <- as.character(df_merged$COINCIDENCIA)

    idx_verde   <- which(coinc_values == "VERDADERO") + 1
    idx_naranja <- which(coinc_values == "FALSO") + 1
    idx_gris    <- which(coinc_values == "FALTA OBSERVACIÓN" | is.na(coinc_values)) + 1

    cat(sprintf("      - Verde  (VERDADERO):          %s filas\n", format(length(idx_verde),   big.mark = ",")))
    cat(sprintf("      - Naranja (FALSO):             %s filas\n", format(length(idx_naranja), big.mark = ",")))
    cat(sprintf("      - Gris   (FALTA OBSERVACIÓN):  %s filas\n", format(length(idx_gris),   big.mark = ",")))
  }
}

# Escribir datos
sanitized_export <- sanitize_excel_text_columns(df_merged)
df_merged <- sanitized_export$data

if (sanitized_export$cleaned_cells > 0) {
  cat(sprintf(
    "   ℹ️  Se sanearon %s celdas con caracteres no válidos para XML antes de exportar\n",
    format(sanitized_export$cleaned_cells, big.mark = ",")
  ))
}

writeData(wb, "Datos", df_merged)

# Aplicar colores por COINCIDENCIA
if (PROCESSING_MODE == "complex" && !is.na(match_col) && length(match_col) > 0) {
  style_green  <- createStyle(fgFill = "#C6EFCE")                         # VERDADERO
  style_orange <- createStyle(fgFill = "#FFC7CE")                         # FALSO
  style_gray   <- createStyle(fgFill = "#D3D3D3", fontColour = "#808080") # FALTA OBSERVACIÓN

  last_row <- nrow(df_merged) + 1  # +1 por header

  cat("      ⏳ Aplicando estilos...")

  # Gris base para toda la columna
  addStyle(wb, "Datos", style_gray, rows = 2:last_row, cols = match_col, gridExpand = TRUE)

  if (length(idx_verde) > 0) {
    addStyle(wb, "Datos", style_green,  rows = idx_verde,   cols = match_col, gridExpand = FALSE)
  }
  if (length(idx_naranja) > 0) {
    addStyle(wb, "Datos", style_orange, rows = idx_naranja, cols = match_col, gridExpand = FALSE)
  }

  cat(" ✓ Completado\n")
}

# Guardar workbook
saveWorkbook(wb, output_file, overwrite = TRUE)
save_time <- as.numeric(difftime(Sys.time(), save_start, units = "secs"))

cat(sprintf("   ✓ Guardado en %s\n", format_time(save_time)))

# ============================================================================
# RESUMEN FINAL
# ============================================================================

total_time <- as.numeric(difftime(Sys.time(), start_time, units = "secs"))

cat("\n")
cat(strrep("=", 80), "\n")
cat("✅ PROCESO COMPLETADO\n")
cat(strrep("=", 80), "\n")
cat(sprintf("📄 Archivo generado: %s\n", basename(output_file)))
cat(sprintf("📁 Ubicación: %s\n", OUTPUT_FOLDER))
if (PROCESSING_MODE == "complex" && exists("variant_report")) {
  cat(sprintf("🧭 Columnas variantes: %s\n", variant_report$summary_line))
}
cat(sprintf("⏱️  Tiempo total: %s\n", format_time(total_time)))
cat(strrep("=", 80), "\n\n")
# Línea especial para que Python capture la carpeta de entrega creada
cat(sprintf("OUTPUT_FOLDER: %s\n", OUTPUT_FOLDER))

