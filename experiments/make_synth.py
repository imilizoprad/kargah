import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tests"))
import importlib.util
spec = importlib.util.spec_from_file_location("rr", os.path.join(os.path.dirname(__file__), "..", "tests", "run_regression.py"))
rr = importlib.util.module_from_spec(spec)
# run_regression executes test functions at import? check: it defines main at bottom
spec.loader.exec_module(rr)
