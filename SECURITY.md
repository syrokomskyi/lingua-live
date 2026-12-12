# Security policy

LinguaLive is currently an unpublished release candidate. Do not disclose vulnerabilities publicly.

## Reporting

Until a public project security contact is approved by the owner, report suspected vulnerabilities privately to the repository owner through the private communication channel used for this project. Include reproduction steps, affected version/commit, whether authentication or user interaction is required, and sanitized logs. Never include API keys, private transcript text, personal audio, or other secrets.

## Scope boundaries

- Azure keys belong to each user and must never be committed, logged, or transmitted anywhere except the fixed Azure Translator endpoint.
- Audio is local-only; recognized text leaves the device only after explicit consent.
- The application does not implement DRM circumvention and must not be modified or documented for that purpose.
- Windows Credential Manager protects keys at rest only within the normal security boundaries of the signed-in Windows user.

## Supported versions

No public supported release exists yet. Security response and supported-version policy must be finalized before first publication.
