# Contributing

Danke fuer dein Interesse an `moodle-sync`.

## Entwicklung

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
ruff check .
pytest
```

Bitte halte Pull Requests klein und beschreibe kurz:

- welches Problem geloest wird,
- wie du die Aenderung getestet hast,
- ob sich CLI-Verhalten, Config oder Pfade aendern.

## Sicherheit und private Daten

Bitte keine echten Moodle-Tokens, Kursdaten, Logs mit privaten URLs oder lokale
Config-Dateien committen. Fuer Beispiele reichen Platzhalter wie
`https://moodle.example.edu` und synthetische Kurs-IDs.

## Stil

- Python-Code soll mit `ruff check .` sauber bleiben.
- Neue Logik bekommt fokussierte Tests.
- Oeffentliche CLI- und Config-Aenderungen sollten im README und in
  `examples/config.example.toml` dokumentiert werden.
