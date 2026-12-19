"""Geocodificação, matriz de distâncias/tempos e links do Google Maps.

Provedores plugáveis:
  geocodificação: google | nominatim   (+ cache + correções manuais no banco)
  matriz:         osrm | google | haversine (fallback offline sempre disponível)
"""
from __future__ import annotations

import math
import time
import urllib.parse

import httpx

from . import config, db
from .parsing import chave

USER_AGENT = "dg-montador-rota/0.1 (prototipo)"
_ultimo_nominatim = [0.0]


# ------------------------------------------------------------- geocodificação

def geocodificar(endereco: str, forcar=False):
    """Retorna dict {lat,lng,fonte,precisao,endereco_formatado} ou None."""
    k = chave(endereco)
    if not forcar:
        c = db.geocache_get(k)
        if c:
            return c
    res = None
    # Google primeiro quando há chave (GEOCODER=google ou só GOOGLE_MAPS_API_KEY); Nominatim é a reserva.
    if config.GOOGLE_MAPS_API_KEY and config.GEOCODER in ("auto", "google") \
            and db.uso_get(_mes("google_geo")) < config.GOOGLE_GEO_LIMITE_MES:
        try:
            db.uso_add(_mes("google_geo"), 1)
            res = _geo_google(endereco)
        except httpx.HTTPError:
            res = None
    if not res:
        for variante in _variantes(endereco):
            try:
                res = _geo_nominatim(variante)
            except httpx.HTTPError:
                res = None
            if res:
                break
    if res:
        db.geocache_put(k, res["lat"], res["lng"], res["fonte"], res.get("precisao"), res.get("endereco_formatado"))
    return res


def _mes(prefixo: str) -> str:
    return f"{prefixo}:{time.strftime('%Y-%m')}"


def _pode_google_matriz(n: int) -> bool:
    return bool(config.GOOGLE_MAPS_API_KEY) and config.ROUTING_PROVIDER in ("auto", "google") \
        and db.uso_get(_mes("google_matriz")) + n * n <= config.GOOGLE_MATRIZ_LIMITE_MES


def _variantes(endereco: str):
    """Variações para o Nominatim, que se perde com bairro grudado no número ("580 Lourdes")."""
    import re
    vs = [endereco]
    partes = [p.strip() for p in endereco.split(",") if p.strip()]
    if len(partes) >= 2:
        rua = partes[0]
        m = re.match(r"(\d{1,5})\s*(.*)", partes[1])
        if m:
            numero, resto = m.group(1), m.group(2).strip(" -–")
            vs.append(f"{rua}, {numero}, Belo Horizonte, MG")
            if resto:
                vs.append(f"{rua}, {numero}, {resto}, Belo Horizonte, MG")
            vs.append(f"{rua}, Belo Horizonte, MG")
    out = []
    for v in vs:
        if v not in out:
            out.append(v)
    return out


def corrigir_coordenada(endereco: str, lat: float, lng: float):
    """Correção manual (pino arrastado no mapa): vale para as próximas vezes."""
    db.geocache_put(chave(endereco), lat, lng, "manual", "exato", endereco)


def _geo_google(endereco):
    lng_min, lat_max, lng_max, lat_min = config.BH_VIEWBOX
    r = httpx.get(
        "https://maps.googleapis.com/maps/api/geocode/json",
        params={"address": endereco, "key": config.GOOGLE_MAPS_API_KEY, "region": "br", "language": "pt-BR",
                "bounds": f"{lat_min},{lng_min}|{lat_max},{lng_max}", "components": "country:BR"},
        timeout=15,
    )
    r.raise_for_status()
    data = r.json()
    if data.get("status") != "OK" or not data.get("results"):
        return None
    top = data["results"][0]
    loc = top["geometry"]["location"]
    tipo = top["geometry"].get("location_type", "")
    precisao = {"ROOFTOP": "exato", "RANGE_INTERPOLATED": "exato", "GEOMETRIC_CENTER": "rua"}.get(tipo, "aproximado")
    return {"lat": loc["lat"], "lng": loc["lng"], "fonte": "google", "precisao": precisao,
            "endereco_formatado": top.get("formatted_address")}


_reverso_cache: dict = {}


def reverso(lat: float, lng: float) -> str | None:
    """Endereço formatado do Google para uma coordenada (usado para achar o bairro). Conta na cota."""
    k = (round(lat, 5), round(lng, 5))
    if k in _reverso_cache:
        return _reverso_cache[k]
    fmt = None
    if config.GOOGLE_MAPS_API_KEY and db.uso_get(_mes("google_geo")) < config.GOOGLE_GEO_LIMITE_MES:
        try:
            db.uso_add(_mes("google_geo"), 1)
            r = httpx.get("https://maps.googleapis.com/maps/api/geocode/json",
                          params={"latlng": f"{lat},{lng}", "key": config.GOOGLE_MAPS_API_KEY, "language": "pt-BR",
                                  "result_type": "street_address|premise|route|sublocality"}, timeout=15)
            data = r.json()
            if data.get("status") == "OK" and data.get("results"):
                fmt = data["results"][0].get("formatted_address")
        except (httpx.HTTPError, ValueError):
            fmt = None
    _reverso_cache[k] = fmt
    return fmt


def _geo_nominatim(endereco):
    # política de uso do Nominatim: no máximo 1 requisição por segundo
    espera = 1.05 - (time.time() - _ultimo_nominatim[0])
    if espera > 0:
        time.sleep(espera)
    _ultimo_nominatim[0] = time.time()
    lng_min, lat_max, lng_max, lat_min = config.BH_VIEWBOX
    r = httpx.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": endereco, "format": "jsonv2", "limit": 1, "countrycodes": "br",
                "viewbox": f"{lng_min},{lat_max},{lng_max},{lat_min}", "bounded": 0, "addressdetails": 0},
        headers={"User-Agent": USER_AGENT, "Accept-Language": "pt-BR"},
        timeout=15,
    )
    r.raise_for_status()
    data = r.json()
    if not data:
        return None
    top = data[0]
    precisao = "exato" if top.get("addresstype") in ("building", "house", "place") or top.get("type") == "house" \
        else ("rua" if top.get("addresstype") in ("road", "street") else "aproximado")
    return {"lat": float(top["lat"]), "lng": float(top["lon"]), "fonte": "nominatim", "precisao": precisao,
            "endereco_formatado": top.get("display_name")}


# ------------------------------------------------------------- matriz

def haversine_km(a, b):
    lat1, lng1 = map(math.radians, a)
    lat2, lng2 = map(math.radians, b)
    d = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(d))


FATOR_VIARIO = 1.35  # distância em linha reta -> distância pelas ruas (aprox. urbano)


def _matriz_haversine(pontos):
    n = len(pontos)
    dist = [[0.0] * n for _ in range(n)]
    dur = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i != j:
                km = haversine_km(pontos[i], pontos[j]) * FATOR_VIARIO
                dist[i][j] = km * 1000
                dur[i][j] = km / config.VELOCIDADE_MEDIA_KMH * 3600
    return dist, dur


def _matriz_osrm(pontos):
    coords = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in pontos)
    r = httpx.get(f"{config.OSRM_URL}/table/v1/driving/{coords}",
                  params={"annotations": "duration,distance"}, timeout=30,
                  headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    data = r.json()
    if data.get("code") != "Ok":
        raise RuntimeError(data.get("message", "OSRM falhou"))
    return data["distances"], data["durations"]


def _matriz_google(pontos):
    """Google Routes API (computeRouteMatrix) – substituta da Distance Matrix (legada desde 03/2025)."""
    n = len(pontos)
    dist = [[0.0] * n for _ in range(n)]
    dur = [[0.0] * n for _ in range(n)]
    wp = [{"waypoint": {"location": {"latLng": {"latitude": la, "longitude": ln}}}} for la, ln in pontos]
    bloco = 25  # limite: 625 elementos por requisição sem trânsito
    for i0 in range(0, n, bloco):
        for j0 in range(0, n, bloco):
            r = httpx.post(
                "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix",
                json={"origins": wp[i0:i0 + bloco], "destinations": wp[j0:j0 + bloco], "travelMode": "DRIVE",
                      "routingPreference": "TRAFFIC_UNAWARE", "languageCode": "pt-BR", "regionCode": "BR"},
                headers={"X-Goog-Api-Key": config.GOOGLE_MAPS_API_KEY,
                         "X-Goog-FieldMask": "originIndex,destinationIndex,distanceMeters,duration,condition"},
                timeout=60,
            )
            r.raise_for_status()
            for el in r.json():
                a, b = i0 + el.get("originIndex", 0), j0 + el.get("destinationIndex", 0)
                if el.get("condition") == "ROUTE_EXISTS" and "duration" in el:
                    dist[a][b] = float(el.get("distanceMeters", 0))
                    dur[a][b] = float(str(el["duration"]).rstrip("s") or 0)
                elif a != b:
                    km = haversine_km(pontos[a], pontos[b]) * FATOR_VIARIO
                    dist[a][b] = km * 1000
                    dur[a][b] = km / config.VELOCIDADE_MEDIA_KMH * 3600
    return dist, dur


_cache_matriz: dict = {}


def matriz(pontos):
    """pontos: lista de (lat,lng). Retorna (dist_m, dur_s, fonte). Usa cache por conjunto de pontos."""
    k = tuple((round(a, 5), round(b, 5)) for a, b in pontos)
    if k in _cache_matriz:
        return _cache_matriz[k]
    fonte = config.ROUTING_PROVIDER
    try:
        if _pode_google_matriz(len(pontos)):
            fonte = "google"
            db.uso_add(_mes("google_matriz"), len(pontos) ** 2)
            d, t = _matriz_google(pontos)
        elif fonte in ("osrm", "auto", "google"):
            fonte = "osrm"
            d, t = _matriz_osrm(pontos)
        else:
            fonte = "haversine"
            d, t = _matriz_haversine(pontos)
    except Exception:  # cota do Google esgotada / rede fora: tenta OSRM e, por último, estima
        try:
            fonte = "osrm"
            d, t = _matriz_osrm(pontos)
        except Exception:
            fonte = "haversine"
            d, t = _matriz_haversine(pontos)
    # OSRM pode devolver None para pares sem rota
    hd, ht = None, None
    for i in range(len(pontos)):
        for j in range(len(pontos)):
            if d[i][j] is None or t[i][j] is None:
                if hd is None:
                    hd, ht = _matriz_haversine(pontos)
                d[i][j], t[i][j] = hd[i][j], ht[i][j]
    res = (d, t, fonte)
    if len(_cache_matriz) > 50:
        _cache_matriz.clear()
    _cache_matriz[k] = res
    return res


# ------------------------------------------------------------- Google Maps

MAX_WAYPOINTS_LINK = 9  # limite documentado da URL do Maps (fora do navegador mobile)


def _ponto_url(p):
    if p.get("lat") is not None and p.get("lng") is not None:
        return f"{p['lat']:.6f},{p['lng']:.6f}"
    return p.get("endereco", "")


def links_google_maps(origem: dict, paradas: list[dict], destino_final: dict | None = None):
    """Gera links de navegação. Rotas longas são quebradas em partes encadeadas
    (cada parte começa na última parada da anterior) para respeitar o limite de waypoints.
    Retorna lista de {parte, de, ate, url}."""
    seq = list(paradas) + ([destino_final] if destino_final else [])
    if not seq:
        return []
    links = []
    inicio = origem
    i = 0
    parte = 1
    while i < len(seq):
        bloco = seq[i:i + MAX_WAYPOINTS_LINK + 1]
        destino = bloco[-1]
        waypoints = bloco[:-1]
        params = {"api": "1", "origin": _ponto_url(inicio), "destination": _ponto_url(destino),
                  "travelmode": "driving"}
        if waypoints:
            params["waypoints"] = "|".join(_ponto_url(w) for w in waypoints)
        url = "https://www.google.com/maps/dir/?" + urllib.parse.urlencode(params, safe=",|")
        links.append({"parte": parte, "de": i + 1, "ate": i + len(bloco), "url": url})
        inicio = destino
        i += len(bloco)
        parte += 1
    return links
