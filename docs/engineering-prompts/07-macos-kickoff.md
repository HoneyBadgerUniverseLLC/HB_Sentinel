# HB Sentinel development kickoff for macOS

Work in the HB_Sentinel checkout on branch `development/sentinel-analyst-qa`. Read `AGENTS.md`, `HBSS.md`, the README, the roadmap, and `docs/engineering-prompts/06-independent-qa-findings.md`. Use prompts 00–05 as background and check the current code and Git status before editing.

Start with the analyst QA findings. Work in focused increments on story grouping, urgency scoring from public advisory wording, AI and silicon relevance, source-health states, and the end-to-end research and export workflow. Start with story grouping and test both headlines that should group and distinct events that should stay separate. For urgency scoring, use synthetic advisory headlines and test the classification logic. Exercise dossier exports and Continuum interchange with temporary fixtures.

Develop and run the baseline in native macOS VS Code using `.venv/bin/python`. Use Ubuntu for distribution-specific compatibility and packaging checks. Preserve Python 3.8 compatibility, existing data and configuration, local-first behavior, and optional AI. Use synthetic fixtures and temporary directories. Keep live archives, credentials, and paid model APIs out of tests.

Run `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v` and `.venv/bin/python -m ruff check .`. Run the interface and packaging checks relevant to the changes. Report exact results, files changed, and any checks that still need manual acceptance. Keep changes local pending maintainer review.
