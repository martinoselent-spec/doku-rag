"""OpenAI-kompatibler Endpunkt für LLM und Embeddings (Ollama, llama.cpp, vLLM, Colibri …).
Adresse und Modellname stehen in config.toml [modul3]; ein Modellwechsel ist nur eine Konfigurationsänderung."""

import json
import math
import os
import urllib.error
import urllib.request


class LlmFehler(RuntimeError):
    pass


class AntwortZuLang(LlmFehler):
    """Antwort an max_tokens abgeschnitten; bei temperature 0 bringt ein neuer Versuch dasselbe."""


class NichtErreichbar(LlmFehler):
    """Server weg (Verbindung abgelehnt, Zeitüberschreitung): Lauf abbrechen statt jedes Dokument scheitern lassen."""


def _post(url: str, body: dict, timeout: int, api_key: str = "") -> dict:
    kopf = {"Content-Type": "application/json"}
    if api_key:
        kopf["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, json.dumps(body).encode(), kopf)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise LlmFehler(f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise NichtErreichbar(str(e)) from e


def _schluessel(c: dict, name: str) -> str:
    return c.get(name) or os.environ.get(c.get(name + "_env") or "", "")


class Llm:
    def __init__(self, c: dict):
        self.url = c["llm_url"].rstrip("/")
        self.modell = c["llm_modell"]
        self.max_tokens = c.get("llm_max_tokens", 2000)
        self.timeout = c.get("llm_timeout", 900)
        self.api_key = _schluessel(c, "llm_api_key")

    def json(self, prompt: str, schema: dict) -> tuple[dict, dict]:
        """(Antwort als dict, usage). Wirft LlmFehler bei ungültigem JSON."""
        body = {"model": self.modell, "temperature": 0, "max_tokens": self.max_tokens,
                "messages": [{"role": "user", "content": prompt}],
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "antwort", "schema": schema, "strict": True}}}
        r = _post(self.url + "/chat/completions", body, self.timeout, self.api_key)
        try:
            inhalt = r["choices"][0]["message"]["content"]
            return json.loads(inhalt), r.get("usage") or {}
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
            grund = (r.get("choices") or [{}])[0].get("finish_reason")
            art = AntwortZuLang if grund == "length" else LlmFehler
            raise art(f"kein gültiges JSON (finish_reason={grund})") from e


class Einbetter:
    def __init__(self, c: dict):
        self.url = c["embed_url"].rstrip("/")
        self.modell = c["embed_modell"]
        self.dim = c.get("embed_dim", 1024)
        self.timeout = c.get("embed_timeout", 300)
        self.api_key = _schluessel(c, "embed_api_key")

    def vektoren(self, texte: list[str]) -> list[list[float]]:
        r = _post(self.url + "/embeddings", {"model": self.modell, "input": texte}, self.timeout, self.api_key)
        daten = sorted(r.get("data") or [], key=lambda x: x.get("index", 0))
        vs = [d["embedding"] for d in daten]
        if len(vs) != len(texte):
            raise LlmFehler(f"Embedding-Server lieferte {len(vs)} statt {len(texte)} Vektoren")
        for v in vs:
            if len(v) != self.dim or not all(math.isfinite(x) for x in v):
                raise LlmFehler(f"Embedding unbrauchbar: Dimension {len(v)} statt {self.dim}")
        return vs
