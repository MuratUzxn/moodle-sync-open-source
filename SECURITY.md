# Security Policy

## Supported Versions

Dieses Projekt ist noch in einer fruehen `0.x`-Phase. Sicherheitsfixes werden
fuer die aktuelle Hauptversion gepflegt.

## Reporting a Vulnerability

Bitte melde Sicherheitsprobleme nicht mit echten Tokens oder privaten Moodle-URLs
in einem oeffentlichen Issue.

Wenn noch kein privater Meldekanal im Repository konfiguriert ist, oeffne ein
knappes Issue ohne sensible Details und bitte um einen sicheren Kontaktweg.

## Handling Secrets

`moodle-sync` speichert Moodle Web Service Tokens im macOS Keychain. Die TOML-
Config enthaelt nur Moodle-URL, Keychain-Service, Keychain-Account, Kurs-IDs,
Filter und lokale Pfade.
