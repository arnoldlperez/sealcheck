# Security

SealCheck is a course prototype that runs on synthetic data only. It is not deployed anywhere and holds no real applicant data.

## Reporting a problem

If you find a committed secret, real personal data, or a flaw that could let a letter be validated to the wrong person, open a GitHub issue without including the secret or data itself. I will remove the material and rotate any affected key.

## What the prototype does and does not protect

- **API key:** read from a git-ignored `.env`; never logged or committed.
- **Data sent off the machine:** only address-block crops of synthetic letters, and only when the Gemini engine is used live. On Google's free tier, inputs may be used to improve Google's products. A real deployment would need a paid tier with no-training terms or a locally hosted model.
- **Audit trail and corrections:** append-only, enforced by database triggers.
- **Not built:** login and authentication (roles are a checked parameter), encryption at rest, and automatic deletion of crops. See the README's *Known limitations*.
