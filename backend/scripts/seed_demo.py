"""Carrega coordenadas APROXIMADAS (centro do bairro) dos endereços do romaneio de exemplo
no cache de geocodificação, para a demonstração funcionar mesmo sem internet.

Uso:  python -m scripts.seed_demo
"""
from pathlib import Path

from app import db
from app.parsing import chave, interpretar_texto, preparar_item

BAIRROS = {
    "funcionarios": (-19.9333, -43.9300), "cidade nova": (-19.8920, -43.9260),
    "padre eustaquio": (-19.9130, -43.9790), "centro": (-19.9191, -43.9386),
    "santo agostinho": (-19.9330, -43.9500), "gameleira": (-19.9420, -43.9910),
    "buritis": (-19.9750, -43.9670), "castelo": (-19.8840, -44.0080),
    "pampulha": (-19.8520, -43.9780), "venda nova": (-19.8150, -43.9550),
    "savassi": (-19.9380, -43.9350), "sion": (-19.9530, -43.9330),
    "barreiro": (-19.9770, -44.0240), "eldorado": (-19.9390, -44.0400),
    "santa efigenia": (-19.9230, -43.9200), "floresta": (-19.9140, -43.9310),
    "planalto": (-19.8320, -43.9480), "sagrada familia": (-19.9000, -43.9200),
    "santa tereza": (-19.9160, -43.9170), "coracao eucaristico": (-19.9220, -43.9930),
    "diamante": (-19.9930, -44.0060), "justinopolis": (-19.7700, -44.0300),
}


def main():
    texto = (Path(__file__).resolve().parent.parent / "exemplos" / "romaneio_exemplo.txt").read_text()
    n = 0
    for i, it in enumerate(interpretar_texto(texto)):
        preparar_item(it)
        b = chave(it.get("bairro", ""))
        if b in BAIRROS:
            lat, lng = BAIRROS[b]
            # pequeno deslocamento para itens do mesmo bairro não ficarem sobrepostos
            lat += (i % 3 - 1) * 0.0015
            lng += (i % 2) * 0.0015
            db.geocache_put(chave(it["endereco"]), lat, lng, "demo", "aproximado", it["endereco"])
            n += 1
    print(f"{n} endereços de exemplo carregados no cache.")


if __name__ == "__main__":
    main()
