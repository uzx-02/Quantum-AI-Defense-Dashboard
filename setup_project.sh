#!/bin/bash
set -e
cd "$(dirname "$0")"

echo "Setting up Quantum-AI Hybrid Defense Dashboard Environment..."

if ! command -v python3 >/dev/null 2>&1; then
    echo "[ERROR] python3 is not installed or not in PATH. Please install Python 3.10+ and retry."
    exit 1
fi

if [ ! -x "quantum_env/bin/python" ]; then
    echo "Creating virtual environment in quantum_env..."
    python3 -m venv quantum_env
else
    echo "Using existing virtual environment: quantum_env"
fi

echo "Installing pinned dependencies..."
./quantum_env/bin/python -m pip install -r requirements.txt

echo ""
echo "Setup Complete! To run the app:"
echo "  source quantum_env/bin/activate"
echo "  python -m streamlit run app.py"
echo ""
echo "Default Login - Username: admin  Password: quantum_secure"
