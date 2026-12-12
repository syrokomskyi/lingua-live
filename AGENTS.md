# Managed product: lingua-live

This repository is a Forge managed product. It does not host the authoritative Forge runtime.

Stop and ask the operator to open the business folder. The business root is recorded as `C:\projects\my`; run Forge commands from that root with `--product lingua-live`.

Do not install `@warpgogol/forge` in this product, do not run a product-local Forge binary, and do not treat product-local hooks or shell strings as governance authority.

## Testing conventions

- Tests that assert on asynchronous pipeline events must synchronize on event delivery, not on storage state: workers commit to storage before emitting, so a storage-based wait can observe the commit inside the commit-to-emit window on a slow or preempted runner. Polling helpers must tolerate intermediate exceptions (empty lists, missing rows) as not-yet states and report the last error on timeout.

