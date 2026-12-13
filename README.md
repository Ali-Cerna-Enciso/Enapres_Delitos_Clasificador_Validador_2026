# Clasificador y Validador de Delitos en Texto Libre

> **Nota / Note:** versión pública temprana, hoy **desactualizada**. La versión que se usa en la práctica evolucionó bastante y no es pública. Early public version, now **outdated**; the version in actual use has moved on and is not public. Proyecto activo / active project: [INEI_WEB_ENAPRES-](https://github.com/Ali-Cerna-Enciso/INEI_WEB_ENAPRES-).

Valida consistencia entre respuestas categóricas y observaciones de texto libre en encuestas de seguridad ciudadana. Pre-procesamiento con LLMs para analistas de datos.

---

## Características Principales

*   **Limpieza:** normalización de texto y eliminación de patrones irrelevantes.
*   **Filtro local:** regex por longitud/palabras clave antes de llamar a la API.
*   **Validación con LLM:** compara el texto libre con el código categórico.
*   **Justificaciones:** cada decisión sale con su justificación exportable.
*   **SPSS/Excel:** lee `.sav` (con metadatos) y exporta `.xlsx` para revisión.

> Pre-procesamiento: todo resultado requiere revisión del analista.

---

## Arquitectura del Proyecto
```text
ENAPRES-DELITOS-VALIDATOR/
├── data/                    # (Ignorado en Git) Directorios de datos
│   ├── raw/                 # Archivos originales (.sav, .xlsx)
│   ├── processed/           # Archivos temporales de limpieza 
│   └── results/             # Resultados tabulares finales
├── src/                     # Código fuente
│   ├── pipeline/            # Scripts secuenciales de transformación
│   ├── config/              # Gestores de configuración
│   ├── prompts/             # Plantillas de prompts
│   └── utils/               # Funciones auxiliares y parsing
├── config.example.yaml      # Plantilla de configuración general del flujo
├── .env.example             # Plantilla para credenciales de API
├── requirements.txt         # Dependencias Python
├── requirements.R           # Dependencias R (lectura/escritura .sav)
└── SETUP.md                 # Guía de instalación y entorno
```

## Pipeline
1.  **Ingesta:** lectura del `.sav`.
2.  **Limpieza:** normalización y stopwords.
3.  **Filtro local:** regex antes de la API.
4.  **Validación LLM:** llamadas por lotes.
5.  **Reconstrucción:** justificaciones al dataframe original.
6.  **Exportación:** `.xlsx` final.

---

## Configuración y Ejecución Rápida

Instalación: **[SETUP.md](SETUP.md)**.

### Uso:

1. **Credenciales:**
   ```bash
   cp .env.example .env
   ```
   Agrega tu API key en `.env`.
2. `cp config.example.yaml config.yaml` y ajusta parámetros.

3. ```bash
   python -m src.main
   ```
Salida: `data/results/`.



## Licencia

Licencia Apache 2.0. Ver [LICENSE](LICENSE).
