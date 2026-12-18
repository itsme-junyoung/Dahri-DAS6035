# Third-Party Notices

Dahri (`packages/dahri-core`, `packages/dahri-mac-helper`, `packages/dahri-ui`) is licensed under the MIT License.

## Inspirations & Acknowledgements (Zero Runtime Dependency)

- **Mole (`mo`, GPL-3.0):** Dahri's storage inspection UX and safe cache-cleanup concepts were inspired by Mole. As of ADR-0014, Dahri executes **zero** external `Mole` binaries at runtime and does not vendor, embed, statically link, or copy any Mole source code into this repository; all APFS accounting, bounded directory walking, ML/browser/Apple cache protection, and reversible cleanup run natively in Dahri's own Python + Swift `APFSProbe` engine.
- **DaisyDisk:** Dahri's interactive drill-down storage composition donut (`공간 구성`) was inspired by DaisyDisk's visual disk-breakdown UX.

## Python & Runtime Libraries

- `pydantic` (MIT), `fastapi` (MIT), `uvicorn` (BSD-3-Clause), `typer` (MIT), `httpx` (BSD-3-Clause), `pillow` (MIT-CMU), `pyyaml` (MIT), `sqlite-vec` (MIT / Apache-2.0), `mcp` (MIT).
- Users can connect their own local model servers (`oMLX` / `Ollama`) and weights under their respective licenses.
- Free-form chat and AI file analysis require a user-confirmed download of [Ollama 0.40.22](https://github.com/ollama/ollama/releases/tag/v0.40.22) and [Qwen3.5 4B](https://ollama.com/library/qwen3.5:4b) into Dahri’s data directory. The repository includes neither the runtime binaries nor the weights.
