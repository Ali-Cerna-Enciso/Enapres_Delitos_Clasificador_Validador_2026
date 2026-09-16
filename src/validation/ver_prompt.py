#!/usr/bin/env python3
"""
Script para visualizar el prompt completo que se envía a la API
"""

import sys
from pathlib import Path

# Agregar el directorio raíz al path
project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

from src.prompts.crime_validation_prompts import get_knowledge_base
from src.config.config_manager import config

def main():
    # Crear instancia de la base de conocimiento desde config
    prompt_version = config.get_prompts_version()
    kb = get_knowledge_base(version=prompt_version)
    
    # Ejemplo de observación (puedes cambiarla)
    observacion_ejemplo = "ROBO DE CELULAR EN LA CALLE. INFORMANTE MENCIONA QUE LE ROBARON SU MOCHILA CON LAPTOP EN AGOSTO."
    
    # Obtener los prompts
    system_prompt, user_prompt = kb.get_validation_prompt(observacion_ejemplo)
    
    # CONSOLA: Mostrar solo lo que ve la IA
    print("[SYSTEM]")
    print(system_prompt)
    print("\n")
    print("[USER]")
    print(user_prompt)
    
    # ARCHIVO: Guardar solo lo que ve la IA
    output_file = Path("prompt_completo.txt")
    with open(output_file, 'w', encoding='utf-8') as f:
        f.write("[SYSTEM]\n")
        f.write(system_prompt)
        f.write("\n\n")
        f.write("[USER]\n")
        f.write(user_prompt)
    
    print(f"\n✓ Guardado en: {output_file}")

if __name__ == "__main__":
    main()

