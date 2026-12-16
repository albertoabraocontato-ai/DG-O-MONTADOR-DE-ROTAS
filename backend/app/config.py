"""Configuração central (lida do ambiente / arquivo .env)."""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # pragma: no cover
    pass


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
# Gemini (Google AI Studio) – tem cota gratuita. Alias "flash-latest" acompanha o Flash mais novo.
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
# reservas (separadas por vírgula), usadas no chat e na leitura quando o principal está sobrecarregado;
# um modelo que não existir (404) é pulado
GEMINI_MODEL_RESERVA = os.getenv("GEMINI_MODEL_RESERVA", "gemini-flash-lite-latest,gemini-3.5-flash")
# auto | claude | gemini  (auto = usa a chave que estiver preenchida; Claude tem prioridade)
IA_PROVEDOR = os.getenv("IA_PROVEDOR", "auto").lower()


def provedor_ia():
    """Retorna 'claude', 'gemini' ou None (sem IA configurada)."""
    if IA_PROVEDOR == "gemini" and GEMINI_API_KEY:
        return "gemini"
    if IA_PROVEDOR == "claude" and ANTHROPIC_API_KEY:
        return "claude"
    if IA_PROVEDOR == "auto":
        if ANTHROPIC_API_KEY:
            return "claude"
        if GEMINI_API_KEY:
            return "gemini"
    return None

ROUTING_PROVIDER = os.getenv("ROUTING_PROVIDER", "auto").lower()  # auto = Google (se houver chave e cota), senão OSRM
OSRM_URL = os.getenv("OSRM_URL", "https://router.project-osrm.org").rstrip("/")
GEOCODER = os.getenv("GEOCODER", "auto").lower()  # auto = Google se houver chave, senão Nominatim
GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "")
# Limites mensais para ficar dentro da cota grátis do Google (10.000 por SKU/mês). Passou disso: usa o grátis.
GOOGLE_GEO_LIMITE_MES = int(os.getenv("GOOGLE_GEO_LIMITE_MES", "9000"))
GOOGLE_MATRIZ_LIMITE_MES = int(os.getenv("GOOGLE_MATRIZ_LIMITE_MES", "9000"))

ORIGEM_ENDERECO = os.getenv(
    "ORIGEM_ENDERECO", "Rua Manoel Lopes Coelho, 174 - Itapoã, Belo Horizonte - MG"
)
ORIGEM_LAT = _f("ORIGEM_LAT", -19.8376)
ORIGEM_LNG = _f("ORIGEM_LNG", -43.9604)

TURNOS = {
    "06:00": "Turno 1 (Manhã)",
    "13:30": "Turno 2 (Tarde)",
    "16:30": "Turno 3 (Fim de tarde / Noite)",
}

TEMPO_SERVICO_MIN = _f("TEMPO_SERVICO_MIN", 5)
MAX_MINUTOS_ROTA = _f("MAX_MINUTOS_ROTA", 240)
VELOCIDADE_MEDIA_KMH = _f("VELOCIDADE_MEDIA_KMH", 24)
DB_PATH = os.getenv("DB_PATH", str(Path(__file__).resolve().parent.parent / "dg_rotas.db"))

# Bounding box aproximada da Grande BH (usada para viés de geocodificação)
BH_VIEWBOX = (-44.25, -19.60, -43.70, -20.15)  # lng_min, lat_max, lng_max, lat_min

# Acesso pela internet: se definido, só entra quem abrir o link com ?chave=<ACESSO_CHAVE> uma vez
# (o navegador guarda o acesso por 1 ano). Vazio = sem restrição (uso local).
ACESSO_CHAVE = os.getenv("ACESSO_CHAVE", "")
