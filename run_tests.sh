# empty
#!/bin/bash
source .venv/bin/activate
python -m pytest "${@:-tests/test_store.py}" -v