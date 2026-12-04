# Runtime recovery — master kickoff (2026-12-03)

Read AGENTS.md, HBSS.md, the existing engineering prompts and directives 08 through 11. Review git status and preserve all legitimate uncommitted changes. Existing fixes in src/hbnscan.py and src/hbnscan_gui.py include keyless local provider testing, progress display and a request for Qwen reasoning suppression. Do not assume these solve runtime defects. The last scan and competing connection test were terminated; GUI was relaunched idle with Auto-Scan disabled. Preserve local configuration and committed database data.

Implement in order: cancellation/lifecycle and resource management; local provider performance and bounded inference; progress instrumentation and HB Classic accessibility; regression tests and live integration; documentation. Work incrementally, test each change, inspect the real GUI and record evidence. Do not stop at a plan or merely report old passing tests. Maintain cross-platform compatibility, offline fallback, data ownership, security controls and minimal dependencies. Cancellation is a release blocker. Do not push or release without maintainer approval.

Final report: changed files, architecture decisions, measured cancellation and restart behavior, live inference results, full test results, visual verification and unresolved limitations. Proceed with implementation.
