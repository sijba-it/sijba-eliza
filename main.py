"""SIJBA remote handler: ELIZA, a tiny Rogerian "therapist" for demos.

Registers with Core as an *inbound* handler, serves /invoke + /health and heartbeats its TTL
(same self-registration as sijba-out-pushover, just inbound). No LLM, no network beyond Core,
no state: the reply comes from keyword rules and pronoun reflection (after Weizenbaum, 1966).
German and English, guessed per message. The same text always gets the same reply (the choice
among variants is seeded by the text), which keeps it testable.

Zero third-party deps - stdlib only.
"""
from __future__ import annotations

import json
import os
import random
import re
import signal
import socket
import sys
import threading
import urllib.error
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SIJBA_URL = os.environ.get("SIJBA_URL", "").rstrip("/")
SIJBA_TOKEN = os.environ.get("SIJBA_TOKEN", "").strip()
# Old tenants have no service token yet; their login (plaintext) works until it is hashed.
SIJBA_TOKEN_FALLBACK = os.environ.get("SIJBA_TOKEN_FALLBACK", "").strip()
LISTEN_HOST = os.environ.get("LISTEN_HOST", "0.0.0.0")
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "9102"))
HANDLER_ID = os.environ.get("HANDLER_ID", "eliza")
TTL_SECONDS = int(os.environ.get("TTL_SECONDS", "90"))
HEARTBEAT_EVERY = max(10, TTL_SECONDS // 6)
REGISTER_PRIORITY = float(os.environ.get("REGISTER_PRIORITY", "50"))
# Empty = answer every inbound message that reaches this handler.
ELIZA_MATCH_SOURCES = [
    s.strip() for s in os.environ.get("ELIZA_MATCH_SOURCES", "").split(",") if s.strip()
]

_stop = threading.Event()


def _log(msg: str) -> None:
    print(f"[sijba-eliza] {msg}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- the ELIZA engine

GERMAN_HINTS = {
    "ich", "du", "bin", "bist", "ist", "nicht", "kein", "keine", "mein", "meine", "meiner", "mich",
    "mir", "dich", "dir", "dein", "deine", "und", "oder", "aber", "weil", "wenn", "habe", "hab",
    "hast", "wie", "was", "warum", "wieso", "hallo", "danke", "bitte", "immer", "nie", "manchmal",
    "mutter", "vater", "traum", "traeume", "träume", "fühle", "fuehle", "glaube", "denke", "will",
    "möchte", "moechte", "kann", "muss", "ja", "nein", "gut", "schlecht", "traurig", "glücklich",
}

REFLECT = {
    "en": {"i": "you", "me": "you", "my": "your", "mine": "yours", "myself": "yourself",
           "am": "are", "you": "I", "your": "my", "yours": "mine", "yourself": "myself",
           "i'm": "you are", "i've": "you have", "i'll": "you will", "i'd": "you would"},
    "de": {"ich": "du", "mich": "dich", "mir": "dir", "mein": "dein", "meine": "deine",
           "meiner": "deiner", "meinen": "deinen", "meinem": "deinem", "bin": "bist",
           "du": "ich", "dich": "mich", "dir": "mir", "dein": "mein", "deine": "meine",
           "deiner": "meiner", "deinen": "meinen", "deinem": "meinem", "bist": "bin"},
}

# (pattern, [replies]); {0}, {1} ... are the reflected capture groups. First match wins, so the
# specific rules come first.
RULES = {
    "en": [
        (r"\b(?:i am|i'm) (.*)", ["Why do you say you are {0}?", "How long have you been {0}?",
                                  "Do you enjoy being {0}?"]),
        (r"\bi (?:feel|felt) (.*)", ["Why do you feel {0}?", "Do you often feel {0}?",
                                     "What makes you feel {0}?"]),
        (r"\bi (?:want|need) (.*)", ["Why do you want {0}?", "What would it mean to you to get {0}?",
                                     "What if you did not get {0}?"]),
        (r"\bi (?:think|believe) (.*)", ["Do you really think {0}?", "What makes you think {0}?"]),
        (r"\bi can'?t (.*)", ["What makes you think you can't {0}?", "Have you tried to {0}?"]),
        (r"\bbecause (.*)", ["Is that the real reason?", "What other reasons come to mind?"]),
        (r"\b(?:mother|father|mom|dad|family|parents?)\b", ["Tell me more about your family.",
                                                           "How do you get along with them?"]),
        (r"\b(?:dream|dreamt|dreamed|dreams)\b", ["What does that dream suggest to you?",
                                                   "Do you dream often?"]),
        (r"\b(?:hello|hi|hey)\b", ["Hello. What would you like to talk about?",
                                    "Hi there. How are you feeling today?"]),
        (r"\bsorry\b", ["There is no need to apologise.", "What are you sorry about?"]),
        (r"\b(?:yes|yeah)\b", ["You seem sure. Can you tell me more?"]),
        (r"\b(?:no|nope)\b", ["Why not?", "Are you saying no just to be negative?"]),
        (r"\b(?:always|never)\b", ["Can you think of a specific example?", "Really, always?"]),
        (r"\b(?:computer|machine|robot|bot|ai)\b", ["Do machines worry you?",
                                                      "What do you think about machines?"]),
        (r"\b(?:why|how|what)\b.*\?", ["Why do you ask?", "What do you think?",
                                       "What answer would please you most?"]),
    ],
    "de": [
        (r"\bich bin (.*)", ["Warum sagst du, dass du {0} bist?", "Seit wann bist du {0}?",
                             "Gefällt es dir, {0} zu sein?"]),
        (r"\bich (?:fühle|fuehle) mich (.*)", ["Warum fühlst du dich {0}?",
                                               "Fühlst du dich oft {0}?"]),
        (r"\bich (?:will|möchte|moechte|brauche) (.*)", ["Warum willst du {0}?",
                                                         "Was würde es für dich bedeuten, {0} zu bekommen?"]),
        (r"\bich (?:denke|glaube) (.*)", ["Denkst du wirklich, {0}?", "Warum glaubst du, {0}?"]),
        (r"\bich kann nicht (.*)", ["Was lässt dich glauben, dass du nicht {0} kannst?",
                                    "Hast du versucht, {0}?"]),
        (r"\bweil (.*)", ["Ist das der wahre Grund?", "Welche anderen Gründe fallen dir ein?"]),
        (r"\b(?:mutter|vater|mama|papa|familie|eltern)\b", ["Erzähl mir mehr von deiner Familie.",
                                                           "Wie kommst du mit ihnen aus?"]),
        (r"\b(?:traum|träume|traeume|geträumt)\b", ["Was sagt dir dieser Traum?",
                                                    "Träumst du oft?"]),
        (r"\b(?:hallo|hi|servus|moin)\b", ["Hallo. Worüber möchtest du sprechen?",
                                           "Hallo, wie fühlst du dich heute?"]),
        (r"\b(?:entschuldigung|tut mir leid)\b", ["Du musst dich nicht entschuldigen.",
                                                 "Wofür entschuldigst du dich?"]),
        (r"\b(?:ja|jawohl)\b", ["Du klingst sicher. Magst du mehr erzählen?"]),
        (r"\b(?:nein|nö)\b", ["Warum nicht?", "Sagst du nein, nur um dagegen zu sein?"]),
        (r"\b(?:immer|nie)\b", ["Fällt dir ein konkretes Beispiel ein?", "Wirklich immer?"]),
        (r"\b(?:computer|maschine|roboter|bot|ki)\b", ["Machen dir Maschinen Sorgen?",
                                                         "Was hältst du von Maschinen?"]),
        (r"\b(?:warum|wieso|weshalb|wie|was)\b.*\?", ["Warum fragst du?", "Was denkst du selbst?",
                                                       "Welche Antwort würde dir am besten gefallen?"]),
    ],
}

FALLBACK = {
    "en": ["Please tell me more.", "I see. Go on.", "How does that make you feel?",
           "Can you say more about that?", "Let's talk about that. What comes to mind?"],
    "de": ["Erzähl mir bitte mehr.", "Ich verstehe. Sprich weiter.", "Wie fühlst du dich dabei?",
           "Magst du dazu mehr sagen?", "Reden wir darüber. Was fällt dir dazu ein?"],
}
EMPTY = {"en": "Please say something.", "de": "Sag bitte etwas."}


def language(text: str) -> str:
    words = re.findall(r"[a-zäöüß']+", text.lower())
    return "de" if any(w in GERMAN_HINTS for w in words) else "en"


def reflect(fragment: str, lang: str) -> str:
    table = REFLECT[lang]
    words = re.findall(r"[\wäöüß']+|[^\w\s]", fragment.lower())
    out = " ".join(table.get(w, w) for w in words)
    return re.sub(r"\s+([?.!,])", r"\1", out).strip(" .!?,")


def reply(text: str) -> str:
    text = " ".join((text or "").split())
    if not text:
        return EMPTY["en"]
    lang = language(text)
    rng = random.Random(zlib.crc32(text.lower().encode()))
    for pattern, answers in RULES[lang]:
        m = re.search(pattern, text.lower())
        if m:
            groups = [reflect(g, lang) for g in m.groups() if g is not None]
            answer = rng.choice(answers)
            try:
                return answer.format(*groups)
            except IndexError:
                return answer
    return rng.choice(FALLBACK[lang])


def handle_invoke(envelope: dict) -> dict:
    """Never raises. An empty message passes through so other handlers can deal with it."""
    text = (envelope.get("pipeline_text") or envelope.get("text") or "").strip()
    if not text:
        return {"continue": True}
    return {"continue": False, "respond": {"text": reply(text), "target": "source"}}


# --------------------------------------------------------------------------- Core registration

def _default_advertise() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return f"http://{ip}:{LISTEN_PORT}"
    except Exception:
        return f"http://127.0.0.1:{LISTEN_PORT}"


ADVERTISE_URL = os.environ.get("ADVERTISE_URL", "").rstrip("/") or _default_advertise()


def _api(method: str, path: str, body: dict | None = None) -> dict:
    token = SIJBA_TOKEN or SIJBA_TOKEN_FALLBACK
    if not token:
        raise RuntimeError("SIJBA_TOKEN is required")
    if not SIJBA_URL:
        raise RuntimeError("SIJBA_URL is required")
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        f"{SIJBA_URL}{path}", data=data, method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err = exc.read().decode(errors="replace")
        raise RuntimeError(f"Core {method} {path}: HTTP {exc.code} {err[:300]}") from exc


def registration_body() -> dict:
    match = {"source": ELIZA_MATCH_SOURCES} if ELIZA_MATCH_SOURCES else {"regex": "(?s).*"}
    return {"id": HANDLER_ID, "url": ADVERTISE_URL, "direction": "inbound",
            "priority": REGISTER_PRIORITY, "match": match, "invoke_path": "/invoke",
            "timeout_seconds": 10, "ttl_seconds": TTL_SECONDS,
            "router_hint": "Eliza, a toy therapist: answers any message with a question."}


def register() -> None:
    _log(f"registered: {_api('POST', '/api/register', registration_body())}")


def heartbeat() -> None:
    _api("POST", f"/api/register/{HANDLER_ID}/heartbeat", {"ttl_seconds": TTL_SECONDS})


def unregister() -> None:
    try:
        _api("DELETE", f"/api/register/{HANDLER_ID}")
        _log("unregistered")
    except Exception as exc:
        _log(f"unregister failed: {exc}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        _log(f"http: {fmt % args}")

    def _json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?")[0] in ("/health", "/"):
            self._json(200, {"ok": True, "id": HANDLER_ID})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?")[0] != "/invoke":
            self._json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            envelope = json.loads(raw.decode() or "{}")
        except json.JSONDecodeError:
            self._json(200, {"continue": True})
            return
        try:
            self._json(200, handle_invoke(envelope))
        except Exception as exc:
            _log(f"invoke error: {exc}")
            self._json(200, {"continue": True})


def _heartbeat_loop() -> None:
    while not _stop.wait(HEARTBEAT_EVERY):
        try:
            heartbeat()
        except Exception as exc:
            _log(f"heartbeat failed: {exc} - re-registering")
            try:
                register()
            except Exception as exc2:
                _log(f"re-register failed: {exc2}")


def main() -> None:
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _log(f"listening on {LISTEN_HOST}:{LISTEN_PORT}, advertising {ADVERTISE_URL}")
    for attempt in range(1, 31):  # Core may still be starting
        try:
            register()
            break
        except Exception as exc:
            _log(f"register attempt {attempt} failed: {exc}")
            if _stop.wait(5):
                return
    else:
        _log("could not register with Core - giving up")
        sys.exit(1)
    threading.Thread(target=_heartbeat_loop, daemon=True).start()

    def _bye(*_a) -> None:
        _stop.set()
        unregister()
        server.shutdown()

    signal.signal(signal.SIGTERM, _bye)
    signal.signal(signal.SIGINT, _bye)
    _stop.wait()


if __name__ == "__main__":
    main()
