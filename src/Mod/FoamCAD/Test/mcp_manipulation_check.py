"""Exercise explicit Pull policies through real MCP, durable retries and reopen."""
import sys
from mcp_plan_check import run
from foamcad.agent.examples import direct_manipulation_corpus

if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    from _native import check_output_root  # BUG-3289
    sys.exit(0 if run(check_output_root() / 'direct-manipulation',
                      direct_manipulation_corpus()) else 1)
