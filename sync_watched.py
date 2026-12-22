#!/usr/bin/env python3
"""
Guarda en watched.json las películas que tienes marcadas como vistas en Letterboxd (letterboxd.com/<usuario>/films/),
para que el launcher las oculte de las secciones que recomiendan (Explorar, Películas y géneros).

Va junto a sync.py en el mismo repositorio y reutiliza sus funciones. Cada entrada tiene solo letterboxd_slug y tmdb_id.
No necesita la clave de TMDB: el id sale de la ficha de Letterboxd.

Variables de entorno:
  LETTERBOXD_USER   (obligatoria)  tu usuario de Letterboxd (el mismo secreto que usa sync.py)
  WATCHED_FILE      (opcional)     ruta del JSON, por defecto watched.json
  TIME_BUDGET_MIN   (opcional)     minutos máximos pidiendo fichas nuevas, por defecto 240
  ALLOW_EMPTY       (opcional)     "1" para permitir que una lista vacía borre todo el JSON

Reglas:
  - Una película que ya está en el JSON con su tmdb_id se reutiliza sin pedir nada a Letterboxd.
  - La primera vez hay que abrir la ficha de cada película (1 segundo cada una): puede tardar un buen rato. Si se acaba el
    tiempo o Letterboxd bloquea, se guarda lo que haya y el resto se completa en la siguiente ejecución.
  - Lo que ya no está en tu lista de vistas se elimina del JSON.
  - Si no se puede leer la lista completa, el script falla SIN tocar el JSON.
"""
import json
import os
import sys
import time
from pathlib import Path

import requests

import sync as base          # sync.py, el que ya usa tu watchlist

OUT = Path(os.environ.get("WATCHED_FILE", "watched.json"))
BUDGET = float(os.environ.get("TIME_BUDGET_MIN", "240") or "240") * 60
ALLOW_EMPTY = os.environ.get("ALLOW_EMPTY", "") == "1"


def read_watched(session):
    """[(slug, titulo, año)] de todas las páginas de /films/. Lanza excepción si no se puede leer completa."""
    films, seen = [], set()
    for page in range(1, base.MAX_PAGES + 1):
        url = f"{base.BASE}/{base.USER}/films/page/{page}/"
        try:
            r = base.letterboxd_get(session, url)
        except base.NotFound:
            if page == 1:
                raise RuntimeError(f"No existe {url}: ¿el usuario es correcto y el perfil es público?")
            break
        new = [f for f in base.parse_watchlist_page(r.text) if f[0] not in seen]
        if not new:
            if page == 1:
                print("La página 1 de películas vistas no tiene películas.", flush=True)
            break
        for f in new:
            seen.add(f[0])
        films.extend(new)
        print(f"  página {page}: {len(new)} películas", flush=True)
    else:
        raise RuntimeError(f"Se superó el tope de {base.MAX_PAGES} páginas")
    return films


def load_cache():
    if not OUT.exists():
        return {}
    try:
        data = json.loads(OUT.read_text(encoding="utf-8"))
        return {e["letterboxd_slug"]: e for e in data if isinstance(e, dict) and e.get("letterboxd_slug") and e.get("tmdb_id")}
    except (ValueError, OSError) as e:
        base.warn(f"No se pudo leer {OUT} como caché ({e}); se empieza de cero.")
        return {}


def main():
    if not base.USER:
        base.error("Falta la variable de entorno LETTERBOXD_USER.")
        return 2
    started = time.monotonic()
    cache = load_cache()
    print(f"Caché: {len(cache)} películas en {OUT}", flush=True)

    lb = requests.Session()
    lb.headers.update(base.BROWSER_HEADERS)

    print(f"Leyendo las películas vistas de {base.USER}…", flush=True)
    try:
        wanted = read_watched(lb)
    except base.Blocked as e:
        base.error(f"Letterboxd bloqueó la lectura de la lista ({e}). No se modifica {OUT}.")
        return 1
    except Exception as e:
        base.error(f"No se pudo leer la lista completa: {e}. No se modifica {OUT}.")
        return 1

    if not wanted and cache and not ALLOW_EMPTY:
        base.error("La lista salió vacía pero el JSON tenía películas: se descarta por seguridad "
                   "(si de verdad no tienes ninguna vista, ejecuta con ALLOW_EMPTY=1).")
        return 1

    result, added, skipped, blocked_in_row = [], 0, 0, 0
    stop = False
    for slug, _title, _year in wanted:
        old = cache.get(slug)
        if old:                                                 # ya resuelta: no se pide nada
            result.append({"letterboxd_slug": slug, "tmdb_id": old["tmdb_id"]})
            continue
        if stop or time.monotonic() - started > BUDGET:
            stop = True
            skipped += 1
            continue
        try:
            r = base.letterboxd_get(lb, f"{base.BASE}/film/{slug}/")
            blocked_in_row = 0
        except base.Blocked:
            blocked_in_row += 1
            base.warn(f"Letterboxd bloqueó la ficha de {slug}; se reintentará en la próxima ejecución.")
            skipped += 1
            if blocked_in_row >= base.MAX_BLOCKED:
                base.warn("Demasiados bloqueos seguidos: no se piden más fichas en esta ejecución.")
                stop = True
            continue
        except Exception as e:
            base.warn(f"No se pudo leer la ficha de {slug}: {e}")
            skipped += 1
            continue
        tmdb_id, kind = base.tmdb_id_from_film_page(r.text)
        if not tmdb_id or kind != "movie":
            base.warn(f"{slug}: sin id de película de TMDB (kind={kind}); se omite.")
            skipped += 1
            continue
        result.append({"letterboxd_slug": slug, "tmdb_id": tmdb_id})
        added += 1

    removed = len(set(cache) - {w[0] for w in wanted})
    print(f"Resumen: {len(result)} en el JSON · {added} nuevas · {removed} eliminadas · {skipped} pendientes", flush=True)

    text = base.render(result)
    if OUT.exists() and OUT.read_text(encoding="utf-8") == text:
        print("Sin cambios.", flush=True)
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"Escrito {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
