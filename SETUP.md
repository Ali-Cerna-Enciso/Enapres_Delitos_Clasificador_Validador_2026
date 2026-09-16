# Setup

Python 3.9+, R 4.2+ (archivos `.sav`), Git.

## R

```bash
Rscript requirements.R
```

## Python

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
```

## Config

```bash
cp .env.example .env        # agrega tu API key
cp config.example.yaml config.yaml
```

## Run

```bash
python src/main.py
```
Salida en `data/results/`.