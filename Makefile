ifeq ($(OS),Windows_NT)
DEMO_PYTHON ?= py
PYTHON := venv\Scripts\python.exe
else
DEMO_PYTHON ?= python3
PYTHON := venv/bin/python
endif

.PHONY: demo evaluate stability test test-full lint typecheck benchmark docker-build

demo:
	$(DEMO_PYTHON) scripts/demo.py

evaluate:
	$(PYTHON) scripts/evaluate.py

stability:
	$(PYTHON) scripts/check_stability.py --runs 10

test:
	$(PYTHON) -m pytest -q

test-full:
	$(PYTHON) -c "import os, subprocess, sys; env=os.environ.copy(); env['YUBI_HYPOTHESIS_PROFILE']='full'; sys.exit(subprocess.call([sys.executable, '-m', 'pytest', 'tests/test_quantlib_and_properties.py', '-q'], env=env))"

lint:
	$(PYTHON) -m ruff check src tests scripts benchmarks

typecheck:
	$(PYTHON) -m mypy src

benchmark:
	$(PYTHON) benchmarks/benchmark.py

docker-build:
	docker build -t yubi-bond-pricing-engine:local .
