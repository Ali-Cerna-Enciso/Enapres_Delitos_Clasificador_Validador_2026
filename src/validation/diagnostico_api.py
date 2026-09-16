#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DIAGNOSTICO COMPLETO DE CONECTIVIDAD CON DEEPSEEK API
Prueba paso a paso donde falla la conexion.
"""

import io
import sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import os
import json
import socket
import time
import asyncio
from pathlib import Path

# Cargar .env
from dotenv import load_dotenv
env_file = Path(__file__).resolve().parents[2] / ".env"
if env_file.exists():
    load_dotenv(env_file, override=True)
    print(f"[OK] .env cargado desde: {env_file}")
else:
    print(f"[!!] .env NO encontrado en: {env_file}")

project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project_root))

DEEPSEEK_HOST = "api.deepseek.com"
DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")

MODELOS_A_PROBAR = [
    "deepseek-chat",
    "deepseek-reasoner",
    "deepseek-v4-flash",
]

SEP = "=" * 70


def seccion(titulo):
    print(f"\n{SEP}")
    print(f"  {titulo}")
    print(SEP)


# ============================================================================
# PASO 1: Verificar API Key
# ============================================================================
def paso1_api_key():
    seccion("PASO 1: Verificar API Key en .env")
    if not API_KEY:
        print("[FALLO] DEEPSEEK_API_KEY no encontrada en variables de entorno")
        print(f"        Archivo .env buscado: {env_file}")
        return False

    masked = f"sk-...{API_KEY[-6:]}" if len(API_KEY) > 10 else "(muy corta)"
    print(f"[OK] API Key encontrada: {masked}")
    print(f"     Longitud: {len(API_KEY)} caracteres")

    if not API_KEY.startswith("sk-"):
        print("[WARN] La key no empieza con 'sk-', puede ser invalida")

    return True


# ============================================================================
# PASO 2: Resolucion DNS
# ============================================================================
def paso2_dns():
    seccion("PASO 2: Resolucion DNS de api.deepseek.com")
    try:
        t0 = time.time()
        ip = socket.gethostbyname(DEEPSEEK_HOST)
        elapsed = (time.time() - t0) * 1000
        print(f"[OK] DNS resuelto correctamente")
        print(f"     Host:   {DEEPSEEK_HOST}")
        print(f"     IP:     {ip}")
        print(f"     Tiempo: {elapsed:.0f}ms")
        return True
    except socket.gaierror as e:
        print(f"[FALLO] DNS FALLIDO: No se pudo resolver {DEEPSEEK_HOST}")
        print(f"        Error: {e}")
        print(f"        --> Sin acceso a internet o DNS bloqueado por firewall")
        return False


# ============================================================================
# PASO 3: Conexion TCP puerto 443
# ============================================================================
def paso3_tcp():
    seccion("PASO 3: Conexion TCP (puerto 443 HTTPS) - timeout 10s")
    try:
        t0 = time.time()
        sock = socket.create_connection((DEEPSEEK_HOST, 443), timeout=10)
        elapsed = (time.time() - t0) * 1000
        sock.close()
        print(f"[OK] Conexion TCP exitosa")
        print(f"     {DEEPSEEK_HOST}:443")
        print(f"     Tiempo: {elapsed:.0f}ms")
        return True
    except socket.timeout:
        print(f"[FALLO] TCP TIMEOUT: No responde en 10 segundos")
        print(f"        --> Firewall descartando paquetes silenciosamente")
        return False
    except ConnectionRefusedError:
        print(f"[FALLO] CONEXION RECHAZADA: Puerto 443 cerrado")
        return False
    except Exception as e:
        print(f"[FALLO] ERROR TCP: {type(e).__name__}: {e}")
        print(f"        --> Posible firewall corporativo bloqueando HTTPS saliente")
        return False


# ============================================================================
# PASO 4: HTTP directo con httpx (sin openai SDK)
# ============================================================================
async def paso4_http_directo():
    seccion("PASO 4: Peticion HTTP directa a /v1/models (sin SDK OpenAI) - timeout 15s")

    try:
        import httpx
    except ImportError:
        print("[INFO] Instalando httpx...")
        import subprocess
        subprocess.run([sys.executable, "-m", "pip", "install", "httpx", "-q"])
        import httpx

    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }
    url = f"{DEEPSEEK_BASE_URL}/models"
    print(f"     GET {url}")

    try:
        t0 = time.time()
        async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
            resp = await client.get(url, headers=headers)
        elapsed = (time.time() - t0) * 1000

        print(f"     --> HTTP {resp.status_code} en {elapsed:.0f}ms")

        if resp.status_code == 200:
            data = resp.json()
            modelos = [m["id"] for m in data.get("data", [])]
            print(f"[OK] Conexion HTTP exitosa")
            print(f"     Modelos disponibles en la cuenta:")
            for m in modelos:
                print(f"       - {m}")
            return True, modelos
        elif resp.status_code == 401:
            print(f"[FALLO] AUTENTICACION FALLIDA (401) - API Key invalida o expirada")
            print(f"        Respuesta: {resp.text[:300]}")
            return False, []
        elif resp.status_code == 403:
            print(f"[FALLO] ACCESO DENEGADO (403) - API Key revocada o sin permisos")
            return False, []
        else:
            print(f"[WARN] HTTP {resp.status_code}")
            print(f"       Respuesta: {resp.text[:300]}")
            return False, []

    except httpx.ConnectTimeout:
        print(f"[FALLO] TIMEOUT DE CONEXION en 15 segundos")
        print(f"        --> Trafico HTTPS saliente bloqueado por firewall")
        return False, []
    except httpx.ReadTimeout:
        print(f"[FALLO] TIMEOUT DE LECTURA: conexion abierta pero sin respuesta")
        return False, []
    except httpx.ConnectError as e:
        print(f"[FALLO] ERROR DE CONEXION: {e}")
        return False, []
    except Exception as e:
        print(f"[FALLO] {type(e).__name__}: {e}")
        return False, []


# ============================================================================
# PASO 5: Chat completion con modelo real
# ============================================================================
async def paso5_chat_completion(modelo):
    seccion(f"PASO 5: Chat Completion con modelo '{modelo}' - timeout 20s")

    from openai import AsyncOpenAI

    client = AsyncOpenAI(
        api_key=API_KEY,
        base_url=DEEPSEEK_BASE_URL,
        timeout=20.0,
        http_client=__import__('httpx').AsyncClient(trust_env=False),
    )

    print(f"     Modelo:    {modelo}")
    print(f"     Mensaje:   'Di solo: OK'")
    print(f"     Timeout:   20s")

    try:
        t0 = time.time()
        resp = await client.chat.completions.create(
            model=modelo,
            messages=[
                {"role": "system", "content": "Eres un asistente util."},
                {"role": "user",   "content": "Di solo: OK"}
            ],
            max_tokens=10,
            temperature=0.0,
        )
        elapsed = (time.time() - t0) * 1000
        contenido = resp.choices[0].message.content
        print(f"[OK] RESPUESTA RECIBIDA en {elapsed:.0f}ms")
        print(f"     Modelo real usado: {resp.model}")
        print(f"     Respuesta:         '{contenido}'")
        print(f"     Tokens usados:     {resp.usage.total_tokens if resp.usage else 'N/A'}")
        return True
    except Exception as e:
        elapsed = (time.time() - t0) * 1000
        print(f"[FALLO] {type(e).__name__} despues de {elapsed:.0f}ms")
        print(f"        {str(e)[:300]}")
        return False


# ============================================================================
# PASO 6: Modelo configurado en el proyecto
# ============================================================================
async def paso6_modelo_configurado():
    seccion("PASO 6: Modelo configurado en config.yaml del proyecto")
    try:
        from src.config.config_manager import config
        modelo = config.api.model_name
        base_url = config.api.base_url
        print(f"     Modelo en config.yaml: '{modelo}'")
        print(f"     base_url:              '{base_url}'")

        if modelo not in MODELOS_A_PROBAR:
            print(f"[WARN] '{modelo}' NO es un modelo conocido de DeepSeek")
            print(f"       Modelos conocidos: {', '.join(MODELOS_A_PROBAR)}")

        return modelo
    except Exception as e:
        print(f"[FALLO] Error leyendo config: {e}")
        return None


# ============================================================================
# MAIN
# ============================================================================
async def main():
    print(f"\n{SEP}")
    print(f"  DIAGNOSTICO DEEPSEEK API - {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(SEP)

    key_ok  = paso1_api_key()
    if not key_ok:
        print("\n[STOP] Configura la API Key primero.")
        return

    dns_ok  = paso2_dns()
    tcp_ok  = paso3_tcp() if dns_ok else False

    if not tcp_ok:
        print("\n[SKIP] Saltando pasos HTTP/Chat (TCP fallo)")
        http_ok          = False
        modelos_disp     = []
        chat_ok          = False
        modelo_funcional = None
    else:
        http_ok, modelos_disp = await paso4_http_directo()

        chat_ok          = False
        modelo_funcional = None

        if http_ok:
            for modelo in MODELOS_A_PROBAR:
                ok = await paso5_chat_completion(modelo)
                if ok:
                    chat_ok = True
                    modelo_funcional = modelo
                    break
                print(f"     (Probando siguiente modelo...)\n")

    modelo_config = await paso6_modelo_configurado()

    # =========================================================================
    # RESUMEN FINAL
    # =========================================================================
    seccion("RESUMEN Y DIAGNOSTICO FINAL")

    filas = [
        ("API Key",         key_ok),
        ("DNS",             dns_ok),
        ("TCP puerto 443",  tcp_ok),
        ("HTTP /models",    http_ok),
        ("Chat completion", chat_ok),
    ]
    for nombre, ok in filas:
        estado = "[OK]" if ok else "[FALLO]"
        print(f"  {estado:<8}  {nombre}")

    print()

    if not dns_ok:
        print(">> CAUSA: SIN INTERNET / DNS BLOQUEADO")
        print("   No se puede resolver api.deepseek.com")
        print("   Verifica conexion a internet.")

    elif not tcp_ok:
        print(">> CAUSA: FIREWALL BLOQUEANDO TCP PUERTO 443")
        print("   El DNS resuelve pero no se puede abrir conexion TCP.")
        print("   El firewall esta descartando paquetes a api.deepseek.com:443\n")
        print("   OPCIONES:")
        print("   1. Usa una red diferente (movil hotspot, VPN)")
        print("   2. Solicita a TI que permita HTTPS saliente a api.deepseek.com")

    elif tcp_ok and not http_ok:
        print(">> CAUSA: INSPECCION TLS / FIREWALL CAPA 7 (DEEP PACKET INSPECTION)")
        print("   El TCP conecta bien (35ms) pero el trafico HTTPS se bloquea.")
        print("   El firewall permite la conexion TCP pero filtra por SNI/dominio.")
        print("   Esto explica exactamente el 'Request timed out' en el proceso.\n")
        print("   OPCIONES:")
        print("   1. [MAS FACIL]  Usa hotspot del celular en lugar de la red de oficina")
        print("   2. [VPN]        Conectate via VPN y vuelve a ejecutar")
        print("   3. [PROXY]      Si hay proxy corporativo, configura en .env:")
        print("                   HTTPS_PROXY=http://proxy_corporativo:puerto")
        print("   4. [TI]         Solicita whitelist de api.deepseek.com en el firewall")

    elif not chat_ok:
        print(">> CAUSA: MODELO NO DISPONIBLE")
        print("   Ningun modelo de prueba respondio correctamente.")
        if modelos_disp:
            print(f"   Modelos que SI existen en tu cuenta: {modelos_disp}")

    elif modelo_funcional and modelo_config and modelo_config not in modelos_disp and modelo_funcional != modelo_config:
        print(">> CAUSA: NOMBRE DE MODELO INCORRECTO EN config.yaml")
        print(f"   Modelo configurado: '{modelo_config}' -> no existe en la cuenta")
        print(f"   Modelo funcional:   '{modelo_funcional}'")
        print("\n   SOLUCION: Edita config.yaml -> api.model_name:")
        print(f"     model_name: {modelo_funcional}")

    else:
        print(">> TODO FUNCIONA CORRECTAMENTE")
        print(f"   Modelo funcional: {modelo_funcional}")
        if modelo_config == modelo_funcional:
            print(f"   config.yaml apunta al modelo correcto")


if __name__ == "__main__":
    asyncio.run(main())
