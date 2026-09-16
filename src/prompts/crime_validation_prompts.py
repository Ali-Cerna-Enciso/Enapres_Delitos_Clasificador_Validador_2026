"""Prompts de validacion."""

def build_system_prompt() -> str:
    """Prompt de sistema."""
    return """Eres un experto analista de datos especializado en clasificación de textos.
Tu tarea es analizar descripciones proporcionadas por usuarios y determinar si constituyen un evento de interés (ej. un delito).

REGLAS:
1. Responde ÚNICAMENTE en formato JSON válido.
2. No agregues texto adicional fuera del JSON.
3. Evalúa cuidadosamente el contexto.
"""

def build_user_prompt(text: str) -> str:
    """Prompt de usuario."""
    return f"""Analiza la siguiente descripción:

"{text}"

Devuelve un JSON con la siguiente estructura exacta:
{{
    "decision": 1, // 1 si es el evento de interés, 2 si no lo es
    "razon": "Breve explicación de por qué tomaste esta decisión, citando elementos del texto"
}}
"""
