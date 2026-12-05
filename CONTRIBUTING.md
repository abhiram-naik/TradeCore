# Contributing to TradeCore

Thanks for taking a look. TradeCore is a portfolio project, but issues and pull requests are welcome.

## Ground rules

* **Matching logic lives in C++** (`engine/`). Python only orchestrates: validation, transactions, APIs.
* **No floating point for money.** Prices and balances are integer cents; quantities are whole shares.
* **Every behaviour change needs a test** at the layer it touches (GoogleTest, pytest or Vitest).
* **Never commit secrets.** Use `.env` (git-ignored); `.env.example` documents every variable.
* Benchmark claims must come from `tradecore_bench` or `loadtest/run_load.py` output, with the machine described.

## Development setup

Prerequisites: a C++20 compiler (GCC 11+ or Clang 14+), CMake 3.20+, Python 3.11+, Node 20+, Docker.

```bash
# 1. Database
docker compose up -d db

# 2. Engine: unit tests + benchmarks
sudo apt-get install -y libgtest-dev   # or let CMake fetch GoogleTest
cmake -S engine -B engine/build -DCMAKE_BUILD_TYPE=Release && cmake --build engine/build
ctest --test-dir engine/build --output-on-failure

# 3. Backend (builds the pybind11 module into your virtualenv)
python -m venv .venv && source .venv/bin/activate
pip install ./engine -r backend/requirements-dev.txt
cd backend && alembic upgrade head && uvicorn app.main:app --reload --port 8000

# 4. Frontend (proxies /api and /ws to :8000)
cd frontend && npm ci && npm run dev
```

## Before opening a pull request

```bash
ctest --test-dir engine/build                       # C++
cmake -S engine -B engine/build-tsan -DTRADECORE_SANITIZE=thread -DCMAKE_BUILD_TYPE=Debug \
  && cmake --build engine/build-tsan && ctest --test-dir engine/build-tsan   # data races
cd backend && ruff check . && pytest                # needs Postgres (TEST_DATABASE_URL)
cd frontend && npm run typecheck && npm test && npm run build
```

CI runs all of the above plus a Docker build and smoke test on every push.

## Commit style

Short imperative subject (`Add IOC support to limit orders`), a body explaining *why* when it is not obvious.
