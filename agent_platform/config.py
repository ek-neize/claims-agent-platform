"""Paths and settings in one place, overridable by environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("CLAIMS_DATA_DIR", ROOT / "data"))
STATE_DIR = Path(os.environ.get("CLAIMS_STATE_DIR", ROOT / ".state"))
AWS_REGION = os.environ.get("AWS_REGION", "ca-central-1")
KB_ID = os.environ.get("KB_ID", "")
MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-4-6")
