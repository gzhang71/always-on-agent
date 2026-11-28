"""Run the controlled monitor experiment independently of an interactive terminal."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from always_on_agent.soak import soak

if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    parser.add_argument('--seconds', type=float, default=86400)
    parser.add_argument('--interval', type=float, default=60)
    args = parser.parse_args()
    print(json.dumps(soak(args.output, args.seconds, args.interval), indent=2))
