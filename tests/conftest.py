"""Gemeinsame Test-Hilfen: Ersatz für den LLM-/Embedding-Server, damit kein Test Ollama braucht."""

import hashlib
import re

import pytest

from doku import llm

DIM = 1024


def vektor(text: str) -> list[float]:
    """Wortbeutel mit Hash-Positionen: ähnliche Texte bekommen ähnliche Vektoren."""
    v = [0.0] * DIM
    for w in re.findall(r"\w+", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
    return v


class FalscherServer:
    def __init__(self):
        self.chat_aufrufe = 0
        self.antwort = None  # fest vorgegebene LLM-Antwort (dict) oder None = Standard
        self.weg = False

    def post(self, url, body, timeout, api_key=""):
        if self.weg:
            raise llm.NichtErreichbar("Verbindung abgelehnt")
        if url.endswith("/embeddings"):
            return {"data": [{"index": i, "embedding": vektor(t)} for i, t in enumerate(body["input"])]}
        self.chat_aufrufe += 1
        import json
        if self.antwort is not None:
            inhalt = self.antwort
        else:
            text = body["messages"][0]["content"]
            bez = []
            if "Bescheid" in text:
                bez = [{"subjekt": "Finanzamt Musterstadt", "relation": "sendet_an", "objekt": "Max Muster",
                        "beleg": "anbei erhalten Sie den Bescheid"},
                       {"subjekt": "Finanzamt Musterstadt", "relation": "setzt_frist", "objekt": "30.04.2026",
                        "beleg": "Zahlen Sie bitte bis Ende April"}]  # steht so nicht im Text
            inhalt = {"beziehungen": bez}
        return {"choices": [{"message": {"content": inhalt if isinstance(inhalt, str) else json.dumps(inhalt)},
                             "finish_reason": "stop"}], "usage": {}}


@pytest.fixture(autouse=True)
def server(monkeypatch):
    s = FalscherServer()
    monkeypatch.setattr(llm, "_post", s.post)
    return s
