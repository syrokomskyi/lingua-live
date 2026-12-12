# LinguaLive Schnellstart

LinguaLive ist eine Windows-Desktopanwendung für Live-Untertitelübersetzung. Sie nimmt nur den Ton auf, der bereits über ein Windows-Ausgabegerät wiedergegeben wird. Sprache wird lokal auf der CPU erkannt. Nur erkannter Text wird nach ausdrücklicher Zustimmung an Microsoft Azure Translator gesendet.

## Voraussetzungen

- Windows 10/11 x64
- Python 3.12 x64 und `uv`
- Eine eigene Microsoft-Azure-Translator-Ressource und ein Schlüssel
- Etwa 700 MB freier Speicher für die lokalen Sprachmodelle

## Installation

PowerShell im Repository ausführen:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

Der Installer lädt nur die in `models.lock.json` festgelegten Modelle herunter und prüft Größe und SHA-256 jeder Datei. Bestehende Daten in `%LOCALAPPDATA%\LinguaLive` bleiben erhalten.

## Azure einrichten

1. Erstellen Sie im Azure-Portal eine eigenständige **Translator**-Ressource.
2. Wählen Sie nach Wunsch den kostenlosen Tarif **F0** und prüfen Sie den Tarif selbst im Portal. Die Anwendung kann den Tarif nicht anhand des Schlüssels beweisen.
3. Notieren Sie Region und Schlüssel.
4. Beim ersten Start Region und Schlüssel eingeben, den globalen oder europäischen Endpunkt wählen, den F0-Hinweis bestätigen und der Übertragung erkannten Texts ausdrücklich zustimmen.

## Starten

Nutzen Sie den erstellten Startmenü- oder Desktop-Verknüpfung oder:

```powershell
scripts\start.ps1
```

## Datenschutz

Audio wird niemals hochgeladen. Erkannter Text kann private oder urheberrechtlich geschützte Inhalte enthalten und wird nur nach Zustimmung an den konfigurierten Azure-Translator-Endpunkt gesendet. Es gibt keine Telemetrie, keine Konten und keine eigene Serverinfrastruktur.

Weitere Details stehen in der englischen `README.md` und in `docs/azure-setup.md`.
