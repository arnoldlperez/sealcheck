# Data

Everything here is **synthetic**. The applicants, addresses and letters are fictitious and were made by the SealCheck generator.

| Folder | Committed | Contents |
|---|---|---|
| `evalset/` | yes | The frozen evaluation set: 120 address-block crops (30 synthetic recipients x clean, skew, fold-offset and glare) and `manifest.json` with each crop's ground truth and SHA-256. Made once by `sealcheck generate-evalset`; loading it rejects any changed file. It is frozen so image hashes stay the same on every machine. |
| `responses/` | yes | Recorded raw engine readings, one JSON file per crop under `<engine>/<version>/<prompt version>/<sha256>.json`, for Tesseract and for Gemini, each with its response time. The demo and the evaluation replay from here, so they run without Tesseract or an API key. `sealcheck record` fetches any missing readings. |
| `scratch/` | no | Ad-hoc generator output while experimenting. |

A crop with no recorded reading, and no engine available to fetch one, becomes an unreadable reading: the item is an exception for a person to resolve, never a silent pass (report §7.6).

Known defect: the renderer's font has no glyph for "é", so letter 20 ("José Lindqvist") shows an empty box in its four crops. The set was kept and the defect is reported in [docs/eval_results.md](../docs/eval_results.md).
