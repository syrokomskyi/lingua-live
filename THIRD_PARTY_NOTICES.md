# Third-party notices

This file inventories third-party software and model artifacts used by LinguaLive. It is a release-candidate compliance artifact, not legal advice. Before public source or binary publication, the owner must verify each license text, copyright statement, notice requirement, and redistribution obligation against the exact locked artifacts.

LinguaLive itself is distributed as source and installs dependencies from the Python Package Index. It does not currently ship a bundled binary. Model artifacts are downloaded directly from their upstream sources by `scripts/download_models.py`; they are not committed to this repository.

## Key obligations that require owner review

- **PySide6 / Qt / shiboken6**: LGPL/GPL family. Dynamic use and unmodified upstream wheels are intended, but publication must preserve notices, license text, source-offer/replacement information where applicable, and must not statically link or bundle without a completed LGPL review.

- **soxr**: LGPL-2.1-or-later. The same review discipline applies to redistribution of the binary wheel.

- **PyAV / bundled FFmpeg native libraries**: the Python package metadata does not by itself prove the license/configuration of bundled native codecs. Inspect the exact Windows wheel before any binary redistribution.

- **certifi and tqdm**: MPL-2.0 obligations may apply to covered files if redistributed.

- **Silero VAD ONNX artifact**: upstream MIT license per `models.lock.json`; preserve license and copyright information in the installed model directory/notice bundle.

- **faster-whisper model artifacts**: upstream model repositories marked MIT in `models.lock.json`; exact model licensing and any data/output restrictions must be verified before release.

- **Fixtures**: repository fixtures are self-generated and documented in `fixtures/manifest.json`; no third-party media is included.

## Locked Python environment inventory

Generated from installed distribution metadata in the frozen environment. “Runtime” means needed by the application or its runtime dependency closure; “Development” means test/build tooling and is not required by end users. License metadata is summarized; verify the full license text in each locked distribution before publication.

| Package | Version | License metadata | Use | Upstream |
|---|---:|---|---|---|
| anyio | 4.16.0 | MIT | Runtime | https://anyio.readthedocs.io/en/latest/ |
| av | 19.0.2 | BSD-3-Clause | Runtime | https://github.com/PyAV-Org/PyAV/issues |
| certifi | 2026.11.20 | MPL-2.0 | Runtime | https://github.com/certifi/python-certifi |
| cffi | 2.1.1 | MIT-0 | Runtime (non-Windows lock entry) | https://pypi.org/project/cffi/ |
| click | 8.5.1 | BSD-3-Clause | Runtime | https://click.palletsprojects.com/page/changes/ |
| colorama | 0.4.6 | BSD License | Runtime | https://github.com/tartley/colorama |
| coloredlogs | 15.0.1 | MIT | Runtime | https://coloredlogs.readthedocs.io |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | Runtime (non-Windows lock entry) | https://pypi.org/project/cryptography/ |
| ctranslate2 | 4.9.2 | MIT | Runtime | https://opennmt.net |
| faster-whisper | 1.2.1 | MIT | Runtime | https://github.com/SYSTRAN/faster-whisper |
| filelock | 4.5.1 | MIT | Runtime | https://py-filelock.readthedocs.io/en/latest/changelog.html |
| flatbuffers | 25.12.19 | Apache 2.0 | Runtime | https://google.github.io/flatbuffers/ |
| fsspec | 2026.9.0 | BSD-3-Clause | Runtime | https://filesystem-spec.readthedocs.io/en/latest/changelog.html |
| h11 | 0.16.0 | MIT | Runtime | https://github.com/python-hyper/h11 |
| hf-xet | 1.8.2 | Apache-2.0 | Runtime | https://huggingface.co/docs/hub/xet/index |
| httpcore | 1.0.9 | BSD-3-Clause | Runtime | https://www.encode.io/httpcore |
| httpcore2 | 2.18.1 | BSD-3-Clause | Runtime | https://github.com/pydantic/httpx2/blob/main/src/httpcore2/CHANGELOG.md |
| httpx | 0.28.1 | BSD-3-Clause | Runtime | https://github.com/encode/httpx/blob/master/CHANGELOG.md |
| httpx2 | 2.18.1 | BSD-3-Clause | Runtime | https://github.com/pydantic/httpx2/blob/main/src/httpx2/CHANGELOG.md |
| httpx2-jsfetch | 1.0 | BSD-3-Clause | Runtime (js-only lock entry) | https://pypi.org/project/httpx2-jsfetch/ |
| huggingface_hub | 2.7.0 | Apache-2.0 | Runtime | https://github.com/huggingface/huggingface_hub |
| humanfriendly | 10.1 | MIT | Runtime | https://humanfriendly.readthedocs.io |
| idna | 3.22 | BSD-3-Clause | Runtime | https://github.com/kjd/idna/blob/master/HISTORY.md |
| iniconfig | 2.3.1 | MIT | Development | https://github.com/pytest-dev/iniconfig |
| jaraco.classes | 3.4.0 | MIT License | Runtime | https://github.com/jaraco/jaraco.classes |
| jaraco.context | 6.1.2 | MIT | Runtime | https://github.com/jaraco/jaraco.context |
| jaraco.functools | 4.6.0 | MIT | Runtime | https://github.com/jaraco/jaraco.functools |
| jeepney | 0.9.0 | MIT | Runtime (non-Windows lock entry) | https://pypi.org/project/jeepney/ |
| keyring | 25.6.0 | MIT License | Runtime | https://github.com/jaraco/keyring |
| lingualive | 1.1.0 | MIT | This project |  |
| more-itertools | 11.2.1 | MIT | Runtime | https://more-itertools.readthedocs.io/en/stable/ |
| mpmath | 1.3.0 | BSD | Runtime | http://mpmath.org/ |
| numpy | 2.3.5 | Copyright (c) 2005-2025, NumPy Developers. All rights reserved. Redistribution and use in source and binary forms, wi... | Runtime | https://numpy.org |
| onnxruntime | 1.23.2 | MIT License | Runtime | https://onnxruntime.ai |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | Runtime | https://packaging.pypa.io/ |
| pluggy | 1.7.0 | MIT | Development | https://github.com/pytest-dev/pluggy |
| protobuf | 7.37.0 | BSD-3-Clause | Runtime | https://developers.google.com/protocol-buffers/ |
| psutil | 7.1.3 | BSD-3-Clause | Runtime | https://github.com/giampaolo/psutil |
| PyAudioWPatch | 0.2.12.9 | Apache-2.0 license | Runtime | https://github.com/s0d3s/PyAudioWPatch/ |
| pycparser | 3.12 | BSD-3-Clause | Runtime (non-Windows lock entry) | https://pypi.org/project/pycparser/ |
| Pygments | 2.21.0 | BSD-2-Clause | Runtime | https://pygments.org |
| pyreadline3 | 3.5.6 | BSD | Development | https://github.com/pyreadline3/pyreadline3 |
| PySide6 | 6.9.3 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | Runtime | https://pyside.org |
| PySide6_Addons | 6.9.3 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | Runtime | https://pyside.org |
| PySide6_Essentials | 6.9.3 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | Runtime | https://pyside.org |
| pytest | 8.4.2 | MIT | Development | https://docs.pytest.org/en/stable/changelog.html |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause | Runtime | https://github.com/enthought/pywin32-ctypes |
| PyYAML | 6.0.4 | MIT | Development | https://pyyaml.org/ |
| ruff | 0.14.13 | MIT License | Development | https://docs.astral.sh/ruff |
| secretstorage | 3.5.0 | BSD-3-Clause | Runtime (non-Windows lock entry) | https://pypi.org/project/SecretStorage/ |
| shiboken6 | 6.9.3 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | Runtime | https://pyside.org |
| soxr | 1.1.0 | LGPL-2.1-or-later | Runtime | https://github.com/dofuuz/python-soxr |
| sympy | 1.14.0 | BSD | Runtime | https://sympy.org |
| tokenizers | 0.23.3 | Apache Software License | Runtime | https://github.com/huggingface/tokenizers |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | Runtime | https://tqdm.github.io |
| truststore | 0.10.5 | MIT | Runtime | https://truststore.readthedocs.io |
| typing_extensions | 4.16.0 | PSF-2.0 | Runtime | https://github.com/python/typing_extensions/issues |

## Model artifact inventory

Exact immutable URLs, revisions, sizes, and SHA-256 hashes are in `models.lock.json`.

| Artifact | Revision | License metadata | Source |
|---|---|---|---|
| faster-whisper-base | `ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66` | MIT | https://huggingface.co/Systran/faster-whisper-base |
| faster-whisper-small | `536b0662742c02347bc0e980a01041f333bce120` | MIT | https://huggingface.co/Systran/faster-whisper-small |
| silero-vad | `57053ec6ef95ab4704d380e3ff5b98c2f093586c` | MIT | https://github.com/snakers4/silero-vad |

## Publication status

This inventory is machine-assisted and must be human/owner-verified before public release. Until that verification is complete, open-source gate G17 is **BLOCKED**, not passed.
