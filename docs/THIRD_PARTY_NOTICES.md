# Third-party software and models

## Included in the release zip
| Part | License | Where |
|---|---|---|
| Python (embeddable) | PSF License | `runtime/python/` |
| FastAPI, Starlette, Pydantic | MIT | `runtime/python/Lib/site-packages/` |
| Uvicorn | BSD-3-Clause | same |
| NumPy | BSD-3-Clause | same |
| three.js r147 + GLTFLoader | MIT | `web/vendor/` (see `LICENSE.three.txt`) |
| llama.cpp (Vulkan build) | MIT | `bin/llama/` |

Each package keeps its own license file inside its folder.

## Downloaded on your computer by Get-Models.bat (not in the zip)
| Part | License | Notes |
|---|---|---|
| Gemma 3 1B / 4B (GGUF from ggml-org) | Gemma Terms of Use | You accept Google's terms when you download it. |
| Kokoro-82M model and voices | Apache-2.0 | from the kokoro-onnx model release |
| kokoro-onnx | MIT | Python package |
| phonemizer, espeak-ng (via espeakng-loader) | GPL-3.0 | Installed by pip on your computer; not distributed with HoloPet. |
| ONNX Runtime | MIT | Python package |

Voices in the browser fallback (Microsoft Edge "Natural" voices, Windows voices) belong to Microsoft and are used through your browser; they are not distributed with HoloPet.
