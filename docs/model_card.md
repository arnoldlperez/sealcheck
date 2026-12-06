# Model card: SealCheck address-block extraction

## What the model does

SealCheck reads the addressee's name, street line, and ZIP code from an address-block crop: the part of a folded letter that shows through an envelope window. The reading is a *candidate* only. A deterministic rule set (R1–R5, report §7.3) decides whether it validates against exactly one unaccounted-for recipient on the batch's list. No model confidence decides a match, and no model output can change a batch's status or dispatch.

| | OCR | Vision LLM |
|---|---|---|
| Engine | Tesseract 5.4.0 (`--psm 6`) | Gemini `gemini-3.5-flash-lite`, Google AI Studio free tier |
| Engine ID recorded (NFR-17) | `tesseract / 5.4.0.20240606 / psm6` | `gemini / gemini-3.5-flash-lite / addr-v1` |
| Output | Words per line, with confidence | JSON matching a fixed schema: name, street, city, state, zip, legible |
| Legibility (R1) | Weakest field's mean word confidence ≥ 80 | Schema-valid output with `legible: true` |

Selected configuration: **OCR first, Gemini only when OCR's reading fails the rules** ([eval_results.md](eval_results.md)).

## Prompt (version `addr-v1`)

> The image is the address block of a letter, seen through an envelope window. Transcribe exactly what is printed: the addressee's name, the street line, the city, the two-letter state, and the ZIP code. Do not correct, complete, or guess anything. Set legible to false if any of these fields is not clearly readable.

Temperature 0, structured output (`response_json_schema`). Source: [`src/sealcheck/adapters/engines.py`](../src/sealcheck/adapters/engines.py).

## Evaluation

The evaluation set is 30 synthetic recipients in 4 capture conditions (clean, skew, fold-offset, glare): 120 crops, frozen with their hashes. Each configuration runs a 30-letter batch per condition through the real station and reconciliation, with one letter hidden behind another.

| Configuration | Exception rate | Clean | Degraded | Wrong recipient | Hidden letter named | Crops sent to Gemini |
|---|---|---|---|---|---|---|
| OCR only | 44.8% | 3.4% | 58.6% | 0 | 4/4 | 0 |
| Gemini only | 4.3% | 3.4% | 4.6% | 0 | 4/4 | 116 |
| OCR, Gemini fallback | 4.3% | 3.4% | 4.6% | 0 | 4/4 | 52 |

One exception per batch is a letter whose name the test renderer could not draw (a missing "é" glyph); both engines refused it rather than guessing. The only other Gemini exception is one fold-offset crop whose recorded call took 12.99 s, over the 4 s share, so it is an `ENGINE_TIMEOUT` (NFR-12). Without the renderer defect, both Gemini configurations are at 0.9%. Full tables and the NFR-18 decision: [eval_results.md](eval_results.md).

## Guardrails

- **No silent pass.** A reading is accepted only if R1–R5 all hold. A misread would have to reproduce another unaccounted-for applicant's name, street number, and ZIP code to validate wrongly. On this set: 0 wrong-recipient validations in 348 captures (NFR-27).
- **Time budget (NFR-12).** A reading slower than its engine's share (OCR 1 s, Gemini 4 s) is an `ENGINE_TIMEOUT` exception, never a pass.
- **Approved engines only (R4, NFR-17).** A reading from any other engine, model, or prompt version is an exception.
- **Missing reading = exception.** A crop with no recorded response, and no key to fetch one, is unreadable. It is never validated.
- **Crops only (NFR-26).** Only the address block is stored or sent. The letter's body never reaches the model.
- **Every call is recorded** with engine, version, prompt version, crop hash, and response time, under `data/responses/`.

## Limits

- **Synthetic data only.** On the free tier, Google may use inputs to improve its products. That is acceptable only because every name and address is generated. A real deployment needs a paid tier with no-training terms, or a local model.
- **Clean, printed text in one font.** Real letters vary in printer, paper, and folding. The set has no handwriting, no smudges, and no camera blur.
- **Response time** was measured once, while recording (median 1.37 s, worst 12.99 s for Gemini; 1 of 120 calls over the 4 s budget, which the evaluation counts as a timeout). Timing at a real station was not tested.
- **One renderer defect** (the "é" glyph) remains in the frozen set and is reported, not hidden.
