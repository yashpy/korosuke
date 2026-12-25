# Contributing

Thanks for helping. Only the maintainer pushes to `main`. Everyone else works through pull requests:

1. Fork the repo and create a branch.
2. Make your change. Keep the existing style and folder layout.
3. Add or update tests in `tests/` and run `python -m pytest -q`.
4. Open a pull request with what changed and why.

Rules:
- Never commit personal data (real names, phone numbers, emails, contacts). Use fakes like `+91 90000 00001` or `someone@example.com`.
- Never commit secrets: `.env`, Google `credentials.json` / tokens, API keys.
- Anything that sends a message or email must still ask "send?" first.
