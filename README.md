# moodle-sync

Lädt mehrmals täglich Übungsblätter aus Moodle in einen lokalen Spiegel-Ordner, der die Goodnotes-Ordnerstruktur 1:1 nachbildet. Optional erzeugt der Sync zusätzlich eine iCloud-Import-Queue, die ein iPad-Kurzbefehl per „Open In“ an Goodnotes übergeben kann.

> **Warum nicht direkt in Goodnotes?** Goodnotes hat keinen offiziellen Watch-Folder und keine robuste Hintergrund-Import-API. Die neue Goodnotes-Queue automatisiert alles bis zur iPadOS/Goodnotes-Grenze; falls Goodnotes eine Zielauswahl erzwingt, bleibt dieser letzte Schritt ein Ein-Tap-Fallback.

> **Unofficial project:** `moodle-sync` ist ein unabhängiges Open-Source-Projekt und nicht mit Moodle, Goodnotes oder deren Anbietern verbunden.

## Was es tut

- Authentifiziert per Moodle Web Service Token (im macOS Keychain).
- Listet pro konfiguriertem Kurs die Inhalte (`core_course_get_contents`).
- Filtert: alle PDFs / Filename-Patterns / Sektion-Patterns / kombiniert.
- Lädt nur neue oder aktualisierte Dateien (State-Tracking via `timemodified`).
- Schreibt unter `~/Library/Mobile Documents/com~apple~CloudDocs/Moodle Arbeitsblätter/<Semester>/<KursLabel>/<datei>.pdf`; Kurse ohne Semester landen unter `Keine Zuordnung/<KursLabel>/`.
- Archiviert ältere Versionen als `<basename>.v<oldepoch>.pdf` (toggleable).
- Sendet macOS-Notification bei neuen Dateien.
- Optional: Apple-Reminder anlegen (synct via iCloud auf iPhone + iPad → Banner-Notification dort).
- Optional: Goodnotes-Import-Queue für einen iPad-Kurzbefehl schreiben.
- Läuft nach konfigurierbarem Zeitplan als launchd User-Agent.

## Quickstart

```bash
cd moodle-sync
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
moodle-sync init                    # URL, Token und Kurse einrichten
moodle-sync sync --dry-run          # preview
moodle-sync sync                    # erster echter Lauf (Keychain-Dialog → "Always Allow")
moodle-sync install-agent           # geplanten Job aktivieren
```

Alternativ führt `./scripts/setup.sh` die venv-Erstellung, Installation und den interaktiven Init-Wizard in einem Schritt aus.

## Subcommands

| Command | Zweck |
|---|---|
| `moodle-sync init` | Interaktives Setup: URL, Token, Kurse |
| `moodle-sync discover [--toml]` | Eingeschriebene Kurse anzeigen (oder als TOML-Skelett ausgeben) |
| `moodle-sync sync [--dry-run]` | Ein Lauf — manuell oder vom launchd-Agent |
| `moodle-sync doctor` | Token + URL + Schreibrechte + verfügbare API-Funktionen prüfen |
| `moodle-sync install-agent` | launchd-Plist generieren und laden |
| `moodle-sync uninstall-agent` | launchd-Plist entfernen |
| `moodle-sync manage` | Interaktives Menü zum Kurse pflegen (anzeigen, hinzufügen, entfernen, umbenennen, Semester pflegen) |
| `moodle-sync migrate-inbox [--apply]` | Alten `Moodle-Inbox`-Ordner in den iCloud-Drive-Root migrieren |
| `moodle-sync goodnotes ...` | Goodnotes-Import-Queue, iPad-Shortcut-Status und Diagnose |

## Goodnotes CLI

Alle Goodnotes-Hilfen hängen unter einer Oberkategorie:

```bash
moodle-sync goodnotes --help
moodle-sync goodnotes queue --dry-run
moodle-sync goodnotes clear
moodle-sync goodnotes mark-imported
moodle-sync goodnotes doctor
```

`queue` zeigt pending/imported Einträge, `clear` leert Queue und Staging-Dateien, `mark-imported` übernimmt `import-results.json` vom iPad-Shortcut oder markiert pending Einträge als importiert, und `doctor` prüft Pfade + JSON-Lesbarkeit.

## Kurse pflegen

Das interaktive Kurs-Menü erreichst du mit:

```bash
moodle-sync manage
```

```
[1] Kurse anzeigen           — Tabelle mit Label, ID, PDF-Count
[2] Kurs hinzufügen          — discover, auswählen, Filter wählen
[3] Kurs entfernen           — auswählen, bestätigen (Inbox-Ordner bleibt)
[4] Kurs umbenennen          — auswählen, neues Label, Ordner wird mitgezogen
[5] Semester pflegen         — Toggle-Menü für WS25-26 bis SoSe30
[6] Sync sofort ausführen    — wie `moodle-sync sync`
[q] Beenden
```

Nach jeder Aktion zurück ins Menü. Vor jeder Schreib-Operation legt's automatisch ein Backup als `~/.config/moodle-sync/config.toml.bak` an.

Im Untermenü **Semester pflegen** wählst du ein Semester aus und hakst Kurse per Nummer ein oder aus. Zugeordnete Kurse werden in `Moodle Arbeitsblätter/<Semester>/<KursLabel>/` verschoben; unzugeordnete Kurse liegen unter `Moodle Arbeitsblätter/Keine Zuordnung/<KursLabel>/`. Leere Semesterordner werden nicht angelegt und nach dem letzten entfernten Kurs gelöscht, solange sie wirklich leer sind.

## Moodle-Token holen

1. Im Moodle-Webinterface: Profil → Einstellungen → Sicherheitsschlüssel (oder Profil → Sicherheit → Web Services Token).
2. Token für den **Mobile Web Service** kopieren (oder einen passenden Service mit `core_webservice_get_site_info`, `core_enrol_get_users_courses`, `core_course_get_contents`).
3. Beim ersten `moodle-sync init` einfügen — wird verdeckt eingelesen und in den Keychain geschrieben.

Der Token wird nicht in `config.toml` gespeichert. Die Config enthält nur URL, Keychain-Service, Keychain-Account, Kurse, Filter und lokale Pfade.

## Pfade

| Was | Wo |
|---|---|
| Config | `~/.config/moodle-sync/config.toml` |
| State | `~/Library/Application Support/moodle-sync/state.json` |
| Logs | `~/Library/Logs/moodle-sync/` |
| Inbox | `~/Library/Mobile Documents/com~apple~CloudDocs/Moodle Arbeitsblätter/<Semester oder Keine Zuordnung>/<KursLabel>/` |
| Plist | `~/Library/LaunchAgents/moodle-sync.plist` |
| Token | macOS Keychain — Service `moodle-sync` |

## Sync-Zeiten ändern

In `~/.config/moodle-sync/config.toml`:

```toml
[sync.schedule]
times = ["06:00", "12:00", "19:00", "22:00"]    # beliebig viele "HH:MM"
```

Nach Änderung **`moodle-sync install-agent`** — Plist regenerieren und neu laden.

## Job kontrollieren

```bash
# Status:
launchctl print gui/$(id -u)/moodle-sync

# Sofort triggern (Test):
launchctl kickstart -k gui/$(id -u)/moodle-sync

# Logs live:
tail -f ~/Library/Logs/moodle-sync/sync.log

# Letzten Lauf inspizieren:
jq '.last_run' ~/Library/Application\ Support/moodle-sync/state.json
```

## Notifications auf iPhone + iPad (Reminder-Trick)

Wenn du in `config.toml` setzt:

```toml
[notifications]
reminders_enabled = true
reminders_list = "Moodle Sync"
reminders_cleanup_days = 7       # 0 deaktiviert das automatische Löschen
notify_when_no_changes = false  # optional: true sendet auch leere Statusmeldungen
```

…legt der Sync bei echten Treffern Apple-Reminder an: einen für neue oder aktualisierte Arbeitsblätter und einen für datierte Abgaben, die in den nächsten 30 Tagen fällig sind. Wenn nichts Neues da ist, bleibt der Lauf standardmäßig still. Nur mit `notify_when_no_changes = true` kommen zusätzlich Statusmeldungen wie `📚 Es sind keine neuen Arbeitsblätter vorhanden. - 06.05.26 - 22:00` und `⚠️ Es sind keine neuen Abgaben vorhanden. - 06.05.26 - 22:00`. Die Reminders-App synct via iCloud auf iPhone + iPad + Apple Watch und triggert dort eine Banner-Notification.

Nach jedem echten Sync löscht `moodle-sync` automatisch Reminder aus dieser Liste, deren Fälligkeitsdatum älter als `reminders_cleanup_days` Tage ist. Standard ist `7`, also eine Woche; `sync --dry-run` löscht nichts.

**Erst-Aktivierung**: einmalig `moodle-sync sync` interaktiv im Terminal laufen lassen — beim ersten Aufruf fragt macOS "Python möchte auf Erinnerungen zugreifen", einmal "Erlauben" klicken. Danach funktioniert's auch headless via launchd.

**Was du auf iPhone/iPad siehst**: Reminder mit Titeln wie `📚 Neue Arbeitsblätter - 06.05.26 - 22:00` und `⚠️ Achtung, du hast in folgenden Kursen eine Abgabe - 06.05.26 - 22:00`. Im Reminder-Body stehen Kursname, Datei- oder Abgabenname und bei Abgaben das Fälligkeitsdatum. Antippen führt direkt in die Reminders-App, von dort kannst du die Files-App öffnen und in Goodnotes ziehen.

⚠ Der Reminder ist unabhängig von der Goodnotes-Queue. Er ist weiter nützlich als Banner-Trigger auf iPhone/iPad.

## Goodnotes Import-Queue

Aktivieren in `~/.config/moodle-sync/config.toml`:

```toml
[goodnotes_import]
enabled = true
queue_dir = "~/Library/Mobile Documents/com~apple~CloudDocs/Moodle Arbeitsblätter/.goodnotes-import"
mode = "ipad_shortcut"
destination_policy = "mirror_course_folders"
include_updates = "versioned_copy"
```

Bei neuen oder aktualisierten PDFs schreibt `moodle-sync sync` zusätzlich:

- `.goodnotes-import/queue.json` mit `pending`-Einträgen.
- `.goodnotes-import/files/...` mit stabil benannten PDF-Kopien.
- Zielpfade wie `SoSe26/<KursLabel>` oder `Keine Zuordnung/<KursLabel>`.

Der iPad-Kurzbefehl liest `queue.json`, öffnet pending PDFs per „Open In“ in Goodnotes und kann danach `import-results.json` schreiben. Mit `moodle-sync goodnotes mark-imported` werden erfolgreiche Imports lokal als erledigt markiert.

Eine konkrete Shortcut-Bauanleitung liegt in [`docs/goodnotes-shortcut.md`](docs/goodnotes-shortcut.md).

## iPad-Workflow (manuell, 5 Sek pro Session)

`~/Library/Mobile Documents/com~apple~CloudDocs/Moodle Arbeitsblätter/` synct via iCloud Drive aufs iPad. Dort:
1. Files-App → iCloud Drive → Moodle Arbeitsblätter.
2. Kursordner antippen, neue PDFs markieren.
3. In Goodnotes ziehen.

Wenn ein Kurs im CLI ein Semester-Kürzel hat, liegt er unter `Moodle Arbeitsblätter/SoSe26/<KursLabel>/` oder `Moodle Arbeitsblätter/WS25-26/<KursLabel>/`. Kurse ohne Semester liegen unter `Moodle Arbeitsblätter/Keine Zuordnung/<KursLabel>/`.

Da die Ordnerstruktur deine Goodnotes-Hierarchie spiegelt, ist das Ziehen ein 5-Sekunden-Schritt.

## Tests

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
pytest
ruff check .
```

## Entwicklung

Vor Pull Requests bitte mindestens ausführen:

```bash
ruff check .
pytest
```

Nach Änderungen an Sync-Zeiten oder launchd-relevanten Pfaden:

```bash
moodle-sync install-agent
moodle-sync doctor
```

## Bestehende Inbox migrieren

```bash
moodle-sync migrate-inbox          # Vorschau
moodle-sync migrate-inbox --apply  # verschiebt Ordner, Config und State
```

## Troubleshooting

### `ModuleNotFoundError: No module named 'moodle_sync'` nach Setup
Python 3.14 + setuptools-Editable-Install hat einen bekannten Bug: setuptools schreibt das `.pth`-File mit gesetztem macOS `UF_HIDDEN`-Flag, und Python 3.14 ignoriert dann genau diese Datei. `scripts/setup.sh` räumt das automatisch auf, aber falls es nach einem manuellen `pip install -e .` wieder auftritt:

```bash
chflags nohidden .venv/lib/python3.14/site-packages/*.pth
```

Der launchd-Plist umgeht das Problem über explizites `PYTHONPATH`, ist also unabhängig stabil.

## Was bewusst nicht abgedeckt ist

- Vollständiges Assignment-Submission-Handling jenseits von `introattachments` und Sektionen mit `mod_assign`.
- Robust-Tracking via `contenthash` (eliminiert False-Positive-Re-Downloads bei Renames).
- Multi-Moodle (mehrere Instanzen gleichzeitig).
- Web-UI / Remote-Trigger.
- Private Goodnotes-Datenbanken, Jailbreaks oder Tap-Koordinaten-Scripting.
