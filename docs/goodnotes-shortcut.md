# Goodnotes iPad-Kurzbefehl

Dieser Kurzbefehl ist die letzte Meile der Goodnotes-Import-Queue. Er liest die von `moodle-sync` erzeugte `queue.json`, öffnet pending PDFs über iPadOS in Goodnotes und schreibt danach optional `import-results.json`.

## Voraussetzung

- `moodle-sync` läuft auf dem Mac mit:
  ```toml
  [goodnotes_import]
  enabled = true
  queue_dir = "~/Library/Mobile Documents/com~apple~CloudDocs/Moodle Arbeitsblätter/.goodnotes-import"
  mode = "ipad_shortcut"
  destination_policy = "mirror_course_folders"
  include_updates = "versioned_copy"
  ```
- iCloud Drive ist auf Mac und iPad aktiv.
- Die Goodnotes-Zielordner existieren bereits, z.B. `SoSe26/Analysis`.

## Kurzbefehl-Logik

1. Datei abrufen:
   `iCloud Drive/Moodle Arbeitsblätter/.goodnotes-import/queue.json`
2. JSON dekodieren.
3. `items` filtern, sodass nur Einträge mit `status = pending` übrig bleiben.
4. Für jeden Eintrag:
   - Datei aus `staging_path` abrufen.
   - Datei mit „Öffnen in“ an Goodnotes übergeben.
   - Wenn Goodnotes den Import bestätigt, die `id` in eine Ergebnisliste aufnehmen.
5. `import-results.json` schreiben:
   ```json
   {
     "imported": ["QUEUE_ITEM_ID"]
   }
   ```
6. Auf dem Mac ausführen:
   ```bash
   moodle-sync goodnotes mark-imported
   ```

## Automation

Lege auf dem iPad eine persönliche Automation mit festen Uhrzeiten an, jeweils wenige Minuten nach den `moodle-sync`-Zeiten aus `[sync.schedule]`. Falls Goodnotes während „Öffnen in“ eine Zielauswahl erzwingt, ist das die Plattformgrenze: dann bleibt der Kurzbefehl ein Ein-Tap-Importhelfer statt eines vollständig unbeaufsichtigten Imports.
