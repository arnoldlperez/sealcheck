# AI-Assisted Development Record

This log records material AI assistance on the prototype. Each entry says what the assistant produced, what I decided or wrote myself, what I rejected or revised, and how I checked the result. Generated code is treated as a candidate: it is reviewed, run, and tested before it is committed.

**Tool:** Claude Code (Anthropic), used in VS Code.

**My boundaries.** I own the control logic and the decisions behind it: rules R1–R5, the sequence-gap, disturbed-order and suspect rules, the dispatch gate, and every threshold. I review AI-drafted code for these line by line against report §7.3, and the tests for them encode values I chose. The AI assistant does not commit or push without my approval. It never sees real applicant data, because the prototype uses synthetic data only.

| Date | Area | AI assistance | My decisions and changes | Validation |
|---|---|---|---|---|
| 2026-11-29 | Planning | Summarized the brief against the A2 report; proposed a scope cut, a model choice, and options for the disturbed-order, fallback, and locator rules | Chose the scope (S1–S5, slim UI), Gemini 3.5 Flash Lite after checking my own AI Studio quotas, and the slip tolerance k=2, w=3, segment-scoped suspects, and bundles of 25 with a window check. Declined the optional proof of demand | Checked the free-tier limits in AI Studio myself |
| 2026-11-29 | Repo skeleton | Generated the project layout, tooling config, CI workflow, enums and transition tables from report Figures 3–4 | <!-- your review notes --> | `ruff`, `mypy --strict`, `pytest` pass locally and in CI |
