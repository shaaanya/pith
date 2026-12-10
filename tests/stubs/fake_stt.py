"""Stand-in for `pith.providers.stt_worker`: same arguments and JSON; `fail.wav` exits non-zero."""
import json
import sys
from pathlib import Path

if Path(sys.argv[2]).name == "fail.wav":
    sys.exit("RuntimeError: boom")
if Path(sys.argv[2]).name == "junk.wav":
    print("not json")
else:
    print(json.dumps({"segments": [[0.0, 2.5, "Hello there."], [2.5, 5.0, "General Kenobi."]]}))
