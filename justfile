[windows]
set shell := ["pwsh.exe", "-NoLogo", "-NoProfile", "-Command"]

set dotenv-load := true

# --- Quality ---

# Lint with ruff
[group('quality')]
lint:
    uv run ruff check .

# Auto-fix lint issues with ruff
[group('quality')]
lint-fix:
    uv run ruff check --fix .

# Format the codebase with ruff
[group('quality')]
format:
    uv run ruff format .

# Check formatting without writing
[group('quality')]
format-check:
    uv run ruff format --check .

# Type-check with ty
[group('quality')]
typecheck:
    uv run ty check