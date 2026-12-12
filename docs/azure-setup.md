# Azure Translator setup for LinguaLive

LinguaLive never includes or shares a translation key. Each user creates and controls their own Microsoft Azure Translator resource.

## 1. Create the resource

1. Sign in to the Azure portal with your own subscription.
2. Create a standalone **Translator** resource. Do not use a shared multi-service resource unless you understand its different endpoint and regional behavior.
3. Choose the free **F0** pricing tier if you intend to stay within the free quota.
4. Choose a resource region and record it exactly as shown by Azure, normally lowercase such as `westeurope` or `westus`.

The application cannot prove the selected SKU from an API key. You must verify the SKU in the portal yourself.

## 2. Choose the endpoint

- **Global**: `api.cognitive.microsofttranslator.com`
- **European**: `api-eur.cognitive.microsofttranslator.com`

The European endpoint is intended for processing within the EU Data Boundary. It does not by itself create a universal GDPR compliance claim. Read Microsoft's current Translator, privacy, data-boundary, and service terms before use.

If firewall or private-network restrictions are enabled on the Azure resource, Microsoft may require a resource-specific endpoint instead of the shared geographic endpoint. LinguaLive v1.1 intentionally supports only the documented shared global/European hosts.

## 3. Enter the key in LinguaLive

On first launch:

1. Select the output audio device or keep the system default.
2. Choose the speech language mode (`auto`, `ru`, `uk`, `en`, or `de`).
3. Choose the subtitle target language. It is fixed for each session.
4. Select the endpoint and enter the exact resource region.
5. Enter one key. It is stored only through Windows Credential Manager, not in `config.json`.
6. Confirm the standalone-resource/F0 acknowledgement.
7. Explicitly consent to sending recognized text to Microsoft Azure Translator.

Capture does not start if setup is cancelled. No recognized personal text is uploaded before this setup.

## 4. Fixed demo test

The setup dialog offers a fixed public test sentence: `We will find a way.`

This test is optional and explicit. It passes through the same consent and quota ledger as normal operation and consumes a small amount of characters. It checks whether the endpoint, region, and key are accepted. It does not prove that the resource is F0, that all future use is free, or that translation quality is adequate.

## 5. Quota behavior

LinguaLive keeps a conservative installation-wide local ledger:

- rolling 31 days;
- maximum local cap 1.8 million characters;
- reservation before each network attempt;
- no refund for failed, ambiguous, retried, crashed, deleted, or reinstalled usage;
- no reset on key rotation;
- stop at the local cap;
- global stop after Azure quota exhaustion code `403001`;
- `429 Retry-After` is honored.

Azure's own accounting is authoritative. The local ledger is a protective approximation and may count more than Azure in ambiguous cases. It never counts identity translations because those do not use the network.

## 6. Revoking use

You can disable cloud consent in Settings at any time. New network calls stop; local capture, recognition, persistence, history, and export remain available. An HTTP request already in progress cannot be recalled, but no new request is started after revocation.

Deleting sessions or exports does not delete the quota ledger. Uninstall documentation is in `docs/uninstall.md`.
