"""Expense-settlement discovery engine: collect -> corpus -> read/tag -> build."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE_DIR = ROOT / "data" / "engine"
RAW_DIR = ENGINE_DIR / "raw"
LEGACY_RAW_DIR = ROOT / "data" / "raw"
TAG_DIR = ENGINE_DIR / "tags"
BATCH_DIR = ENGINE_DIR / "batches"
CORPUS = ENGINE_DIR / "corpus.jsonl"
