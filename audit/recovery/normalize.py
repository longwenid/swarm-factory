"""Normalize workspace paths and content digests for blind comparison."""
import hashlib
import json
import re


def normalize(value, run):
    s=json.dumps(value,ensure_ascii=False).replace(str(run/'repository')+'/', '').replace(str(run),'[workspace]')
    return json.loads(re.sub(r'(?i)\b[0-9a-f]{12,64}\b',lambda m:'digest-'+hashlib.sha256(m[0].encode()).hexdigest()[:6],s))
