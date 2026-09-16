#!/usr/bin/env python3
"""Valida que OBS_400A del Excel final coincida exactamente con el SAV fuente."""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pyreadstat

project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

from src.config.config_manager import config

preparer_path = project_root / "src" / "pipeline" / "1a_excel_preparer.py"
preparer_spec = importlib.util.spec_from_file_location("excel_preparer", preparer_path)
preparer_module = importlib.util.module_from_spec(preparer_spec)
assert preparer_spec and preparer_spec.loader
preparer_spec.loader.exec_module(preparer_module)

DICCIONARIO_PERSONAL = preparer_module.DICCIONARIO_PERSONAL
ROW_ORDER_COLUMN = preparer_module.ROW_ORDER_COLUMN
VETERANO_P424_IDS = preparer_module.VETERANO_P424_IDS


def _get_column_config() -> dict:
    """Lee nombres de columnas desde config.yaml vía config_manager."""
    proc_cfg = config.get_processing_config()
    return {
        'id_components': proc_cfg.get('id_components', ['HOGAR', 'P201', 'ID', 'P424_ID']),
        'code_column': proc_cfg.get('code_column', 'P424_ID'),
        'crime_indicator_column': proc_cfg.get('crime_indicator_column', 'P424'),
        'crime_indicator_value': proc_cfg.get('crime_indicator_value', 1),
        'text_column': proc_cfg.get('text_column', 'OBS_400A'),
    }


def _normalize_prepared_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    col_cfg = _get_column_config()
    code_col = col_cfg['code_column']
    crime_ind_col = col_cfg['crime_indicator_column']
    crime_ind_val = col_cfg['crime_indicator_value']

    prepared = df.copy()

    if "P400A_C" in prepared.columns:
        prepared["P400A_C"] = pd.to_numeric(prepared["P400A_C"], errors="coerce")
        prepared = prepared[prepared["P400A_C"] != 99].copy()

    if "C15_1A" in prepared.columns:
        dni_numeric = pd.to_numeric(prepared["C15_1A"], errors="coerce")
        prepared["_dni_str"] = dni_numeric.apply(
            lambda value: str(int(value)).zfill(8) if pd.notna(value) else ""
        )
        personal_lookup = prepared["_dni_str"].map(DICCIONARIO_PERSONAL)
        prepared["PERSONAL_NUEVO"] = personal_lookup.fillna(1).astype(int)
        prepared = prepared.drop(columns=["_dni_str"])
    else:
        prepared["PERSONAL_NUEVO"] = 0

    if code_col in prepared.columns and crime_ind_col in prepared.columns:
        prepared[code_col] = pd.to_numeric(prepared[code_col], errors="coerce")
        prepared[crime_ind_col] = pd.to_numeric(prepared[crime_ind_col], errors="coerce")

        cond_veterano = (
            prepared[code_col].isin(VETERANO_P424_IDS)
            & (prepared[crime_ind_col] == crime_ind_val)
            & (prepared["PERSONAL_NUEVO"] == 0)
        )
        cond_nuevo = (
            prepared[code_col].between(1, 28)
            & (prepared[crime_ind_col] == crime_ind_val)
            & (prepared["PERSONAL_NUEVO"] == 1)
        )
        prepared = prepared[cond_veterano | cond_nuevo].copy()

    prepared[ROW_ORDER_COLUMN] = pd.RangeIndex(start=1, stop=len(prepared) + 1, step=1).astype(str)
    return prepared.reset_index(drop=True)


def _build_id_delito_ia(df: pd.DataFrame, row_order_column: str = ROW_ORDER_COLUMN) -> pd.Series:
    id_components = _get_column_config()['id_components']
    work = df.copy()
    for column in id_components:
        work[column] = pd.to_numeric(work[column], errors="coerce").astype("Int64").astype(str)

    if row_order_column in work.columns:
        work[row_order_column] = pd.to_numeric(work[row_order_column], errors="coerce").astype("Int64").astype(str)
    else:
        work[row_order_column] = pd.RangeIndex(start=1, stop=len(work) + 1, step=1).astype(str)

    return work[id_components + [row_order_column]].apply(
        lambda row: "-".join(row.replace("<NA>", "NULO")),
        axis=1,
    )


def _load_sav_dataframe(sav_path: Path) -> pd.DataFrame:
    df, _meta = pyreadstat.read_sav(str(sav_path))
    return df


def validate_obs400a(sav_path: Path, final_excel_path: Path) -> int:
    text_col = _get_column_config()['text_column']

    sav_df = _load_sav_dataframe(sav_path)
    prepared_df = _normalize_prepared_dataframe(sav_df)
    final_df = pd.read_excel(final_excel_path, dtype=str)

    if text_col not in prepared_df.columns:
        print(f"ERROR: El SAV no contiene la columna {text_col}")
        return 1

    if text_col not in final_df.columns:
        print(f"ERROR: El Excel final no contiene la columna {text_col}")
        return 1

    prepared_df = prepared_df.copy()
    prepared_df["ID_DELITO_IA"] = _build_id_delito_ia(prepared_df)

    final_df = final_df.copy()
    final_df["ID_DELITO_IA"] = _build_id_delito_ia(final_df)

    print(f"SAV fuente: {sav_path}")
    print(f"Excel final: {final_excel_path}")
    print(f"Filas tras filtros del pipeline: {len(prepared_df)}")
    print(f"Filas en Excel final: {len(final_df)}")

    if len(prepared_df) != len(final_df):
        print("ERROR: La cantidad de filas no coincide entre la base preparada y el Excel final")
        return 1

    prepared_obs = prepared_df[text_col].fillna("").astype(str).reset_index(drop=True)
    final_obs = final_df[text_col].fillna("").astype(str).reset_index(drop=True)
    positional_match = prepared_obs == final_obs
    positional_diff_count = int((~positional_match).sum())

    print(f"Coincidencia posicional de {text_col}: {int(positional_match.sum())}/{len(positional_match)}")

    merged = final_df[["ID_DELITO_IA", text_col]].merge(
        prepared_df[["ID_DELITO_IA", text_col]],
        on="ID_DELITO_IA",
        how="outer",
        suffixes=("_final", "_sav"),
        indicator=True,
        sort=False,
    )

    missing_in_final = int(merged["_merge"].eq("right_only").sum())
    extra_in_final = int(merged["_merge"].eq("left_only").sum())
    both = merged[merged["_merge"].eq("both")].copy()
    id_match = both[f"{text_col}_final"].fillna("") == both[f"{text_col}_sav"].fillna("")
    id_diff_count = int((~id_match).sum())

    print(f"IDs faltantes en final: {missing_in_final}")
    print(f"IDs extra en final: {extra_in_final}")
    print(f"Coincidencia por ID_DELITO_IA de {text_col}: {int(id_match.sum())}/{len(id_match)}")

    if positional_diff_count == 0 and missing_in_final == 0 and extra_in_final == 0 and id_diff_count == 0:
        print(
            f"VALIDACION OK: {text_col} del Excel final coincide exactamente con el SAV fuente "
            "tras aplicar los filtros del pipeline."
        )
        return 0

    print(f"VALIDACION FALLIDA: Se detectaron diferencias en {text_col} o en la alineación de filas.")

    if positional_diff_count > 0:
        print("Muestras de diferencia posicional:")
        mismatch_indices = positional_match[~positional_match].index.tolist()[:5]
        for idx in mismatch_indices:
            print(f"  fila={idx + 2}")
            print(f"    SAV  : {prepared_obs.iloc[idx][:220]}")
            print(f"    FINAL: {final_obs.iloc[idx][:220]}")

    if missing_in_final > 0 or extra_in_final > 0 or id_diff_count > 0:
        print("Muestras de diferencia por ID_DELITO_IA:")
        sample = both.loc[
            ~id_match,
            ["ID_DELITO_IA", f"{text_col}_final", f"{text_col}_sav"],
        ].head(5)
        for _, row in sample.iterrows():
            print(f"  ID={row['ID_DELITO_IA']}")
            print(f"    SAV  : {(row[f'{text_col}_sav'] or '')[:220]}")
            print(f"    FINAL: {(row[f'{text_col}_final'] or '')[:220]}")

    return 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Valida que OBS_400A del Excel final provenga exactamente del SAV fuente."
    )
    parser.add_argument("--sav", required=True, help="Ruta al archivo SAV exacto usado en la corrida")
    parser.add_argument("--final-excel", required=True, help="Ruta al Excel final validado")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    return validate_obs400a(Path(args.sav).resolve(), Path(args.final_excel).resolve())


if __name__ == "__main__":
    raise SystemExit(main())
