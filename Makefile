.PHONY: lint test check

lint:
	@for s in scripts/*.sh; do bash -n "$$s"; done
	@python3 -m py_compile scripts/*.py
	@python3 -c "import json; [e['fields'] for e in json.load(open('references/data/example-ledger.json'))]"
	@if command -v shellcheck >/dev/null 2>&1; then shellcheck --severity=error scripts/*.sh; else echo "skip shellcheck (not installed)"; fi

test:
	@python3 -m unittest discover -s tests -p 'test_*.py' -v

check: lint test
