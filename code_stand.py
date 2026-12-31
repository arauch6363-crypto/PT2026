"""Kennung einer Berechnung: Prüfsumme über genau den Code, von dem ihr Ergebnis abhängt.

    code_stand.kennung(["power_modell.merkmale", "vorgriff.historie"])

Ausgehend von den genannten Funktionen wird im Quelltext verfolgt, welche Funktionen, Klassen und Konstanten des Repos sie
benutzen, auch über andere Dateien hinweg. Änderungen an allem anderen – Training, Vergleich, Ausgabe – lassen die Kennung
gleich. Im Zweifel zählt etwas mit (gleicher Name, Kommentar in einer benutzten Funktion): lieber einmal zu oft neu rechnen.

Nicht erkannt werden Zugriffe über Zeichenketten (getattr, globals); die Merkmal-Berechnung nutzt keine. Ein Test vergleicht
die Liste mit den Funktionen, die beim Rechnen wirklich laufen."""
from __future__ import annotations

import ast
import hashlib
import symtable
from pathlib import Path

HIER = Path(__file__).resolve().parent


class _Datei:
    """Eine Quelldatei, zerlegt in ihre Definitionen auf oberster Ebene."""

    def __init__(self, pfad: Path):
        self.text = pfad.read_text(encoding="utf-8")
        self.zeilen = self.text.splitlines()
        self.teile: dict[str, list[ast.stmt]] = {}        # Name -> Anweisungen, die ihn festlegen
        self.immer: list[ast.stmt] = []                   # läuft beim Import und legt keinen Namen fest
        for k in ast.parse(self.text).body:
            if isinstance(k, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                namen = {k.name}
            elif isinstance(k, (ast.Import, ast.ImportFrom)):
                namen = {(a.asname or a.name).split(".")[0] for a in k.names}
            elif isinstance(k, ast.Expr) and isinstance(k.value, ast.Constant):
                continue                                  # Beschreibung der Datei
            else:
                namen = {n.id for n in ast.walk(k) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            for n in namen:
                self.teile.setdefault(n, []).append(k)
            if not namen:
                self.immer.append(k)

    def quelltext(self, k: ast.stmt) -> str:
        ab = min([k.lineno, *(d.lineno for d in getattr(k, "decorator_list", []))])
        return "\n".join(self.zeilen[ab - 1:k.end_lineno])


def abhaengig(wurzeln, ordner: Path = HIER) -> dict[str, str]:
    """Alles, wovon die wurzeln („datei.name“) abhängen: {„datei.name“: Quelltext}, dazu genannte Datendateien des Repos."""
    dateien: dict[str, _Datei | None] = {}

    def datei(modul: str) -> _Datei | None:
        if modul not in dateien:
            pfad = ordner / f"{modul}.py"
            dateien[modul] = _Datei(pfad) if pfad.is_file() else None
        return dateien[modul]

    aus: dict[str, str] = {}
    offen = [tuple(w.split(".")) for w in wurzeln]
    for modul, name in offen:
        if datei(modul) is None or name not in datei(modul).teile:
            raise ValueError(f"{modul}.{name} gibt es nicht")
    while offen:
        modul, name = offen.pop()
        d = datei(modul)
        schluessel = f"{modul}.{name}"
        if d is None or schluessel in aus or (name != "*" and name not in d.teile):
            continue
        knoten = d.immer if name == "*" else d.teile[name]
        aus[schluessel] = "\n".join(d.quelltext(k) for k in knoten)
        offen += [(modul, "*"), *((modul, n) for k in knoten for n in _globale(d.quelltext(k)))]
        for k in (k for wurzel in knoten for k in ast.walk(wurzel)):
            if isinstance(k, ast.Import):
                offen += [(a.name.split(".")[0], "*") for a in k.names]
            elif isinstance(k, ast.ImportFrom) and k.module:
                offen += [(k.module, a.name) for a in k.names]
            elif isinstance(k, ast.Attribute) and isinstance(k.value, ast.Name):
                offen += [(m, k.attr) for m in _module(d, k.value.id)]
            elif isinstance(k, ast.Constant) and isinstance(k.value, str) and 0 < len(k.value) < 100:
                f = ordner / k.value
                if "." in k.value and f.parent == ordner and f.suffix != ".py" and f.is_file():
                    aus[k.value] = hashlib.sha256(f.read_bytes()).hexdigest()
    return aus


def _globale(quelltext: str) -> set[str]:
    """Namen, die eine Anweisung auf oberster Ebene von dort benutzt; gleichnamige lokale Variablen zählen nicht."""
    aus, offen = set(), [symtable.symtable(quelltext, "?", "exec")]
    while offen:
        t = offen.pop()
        aus |= {s.get_name() for s in t.get_symbols() if s.is_global() or t.get_type() == "module"}
        offen += t.get_children()
    return aus


def _module(d: _Datei, name: str) -> set[str]:
    """Module, für die `name` irgendwo in der Datei steht (import x as name)."""
    if not hasattr(d, "importe"):
        d.importe = {}
        for k in ast.walk(ast.parse(d.text)):
            if isinstance(k, ast.Import):
                for a in k.names:
                    d.importe.setdefault(a.asname or a.name, set()).add(a.name)
    return d.importe.get(name, set())


def kennung(wurzeln, ordner: Path = HIER) -> str:
    teile = abhaengig(wurzeln, ordner)
    return hashlib.sha256("\0".join(f"{k}\0{teile[k]}" for k in sorted(teile)).encode()).hexdigest()[:12]
