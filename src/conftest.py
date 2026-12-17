import sys

# The ml_service tests put src/ml_service on sys.path, where the `profile` package shadows the standard
# library's profile module that cProfile needs (torch imports cProfile for the Tier 2 tests). Load cProfile
# with the standard module first, then forget the module so that ml_service still imports its own package.
import cProfile  # noqa: E402, F401

del sys.modules["profile"]
