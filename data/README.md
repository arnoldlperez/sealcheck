# Data

Everything here is **synthetic**. The applicants, addresses and letters are fictitious and were made by the SealCheck generator.

| Folder | Committed | Contents |
|---|---|---|
| `evalset/` | yes | The frozen image set used by the demo scenarios and the evaluation: address-block crops (PNG), ground truth, and the recipient lists. It is frozen so that image hashes stay stable across machines; regenerating it on another OS could render text slightly differently. |
| `responses/` | yes | Recorded vision-model responses, one JSON file per (image SHA-256, model, prompt version). The LLM engine replays from here, so tests, the demo and the evaluation run without an API key. With a key and `--live`, missing responses are fetched and recorded. |
| `scratch/` | no | Ad-hoc generator output while experimenting. |

A capture with no recorded response and no API key cannot use the vision-model path. That item becomes an exception for a person to resolve; it is never validated silently (report §7.6, "provider unavailable").
