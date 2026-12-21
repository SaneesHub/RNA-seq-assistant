# Source from the checkout root in Bash.
export RNA_HOME="${RNA_HOME:-$HOME/.local/share/pet-test-m2}"
export UV_CACHE_DIR="$RNA_HOME/cache"
export UV_PROJECT_ENVIRONMENT="$RNA_HOME/venv"
export UV_PYTHON_DOWNLOADS=never
export UV_NO_PROGRESS=1
export UV_HTTP_RETRIES=3
export PATH="$UV_PROJECT_ENVIRONMENT/bin:$RNA_HOME/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
export MYPY_CACHE_DIR="$RNA_HOME/mypy"
export RUFF_CACHE_DIR="$RNA_HOME/ruff"
export XDG_CACHE_HOME="$RNA_HOME/xdg"
