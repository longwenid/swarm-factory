"""Assign a fresh recovery session to every coordinator attachment."""
import os
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'dispatch'))
from broker import serve

if __name__ == '__main__':
    os.environ['SWARM_BATCH_SESSION'] = uuid.uuid4().hex
    serve(*(Path(arg).resolve() for arg in sys.argv[1:]))
