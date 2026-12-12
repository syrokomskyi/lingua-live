# Privacy notes

## Data categories

- **Audio**: captured only from a selected Windows render endpoint and processed locally. It is never uploaded by LinguaLive.
- **Pending PCM**: stored temporarily in the local SQLite database only while needed for ASR or ASR failure recovery. It is cleared after successful terminal ASR handling. Deleting a SQLite blob does not guarantee physical erasure of old database pages.
- **Recognized source text and translations**: stored in the local SQLite database and exported transcript files.
- **Azure key**: stored through Windows Credential Manager. It is not written to `config.json`, logs, diagnostics, exports, or the SQLite database.
- **Diagnostics**: include sanitized statuses and byte counts, not keys, transcript text, audio, provider payloads, URLs with embedded secrets, or arbitrary exception messages.

## Network behavior

After explicit setup and consent, recognized text is sent over HTTPS to one fixed Microsoft Azure Translator host:

- `api.cognitive.microsofttranslator.com`, or
- `api-eur.cognitive.microsofttranslator.com` when the European endpoint is selected.

Redirects are disabled. Source/target language and request/response metadata are not sent to any service controlled by LinguaLive because no such service exists. There is no telemetry, crash upload, account system, or update check in v1.1.

Model downloads happen only during install/model download and only from the exact URLs in `models.lock.json`. Runtime inference does not download models.

## User controls

- Cloud consent can be revoked in Settings. No new cloud request starts after revocation.
- Individual sessions can be deleted, which deletes locally stored segments and events through SQLite operations.
- Export files can be deleted manually or through the operating system.
- Uninstall preserves user data by default; explicit deletion steps are documented in `docs/uninstall.md`.

## Third-party services

Microsoft Azure Translator is operated by Microsoft under Microsoft's terms and privacy commitments. LinguaLive cannot guarantee Azure retention, regional processing, GDPR compliance, or free-tier billing. Users must review current Microsoft documentation and configure their own resource.
