"""
Google Maps Lead Generator - Configuration File
"""

import os

# ==========================================
# FILE PATHS & DIRECTORIES
# ==========================================
INPUT_DIR = os.getenv("SCRAPER_INPUT_DIR", "")
CATEGORIES_FILE = os.path.join(INPUT_DIR, "categories.txt")
LOCATIONS_FILE = os.path.join(INPUT_DIR, "locations.txt")

CACHE_DIR = "cache"
SCREENSHOTS_DIR = "screenshots"
BACKUPS_DIR = "backups"
OUTPUTS_DIR = "outputs"

PROGRESS_FILE = "progress.json"

EXCEL_ALL = os.path.join(OUTPUTS_DIR, "all_leads.xlsx")
EXCEL_FAILED = os.path.join(OUTPUTS_DIR, "failed_leads.xlsx")
EXCEL_DUPLICATES = os.path.join(OUTPUTS_DIR, "duplicates.xlsx")
EXCEL_SUMMARY = os.path.join(OUTPUTS_DIR, "summary.xlsx")
TXT_LEADS = os.path.join(OUTPUTS_DIR, "leads.txt")

# Ensure required directories exist
for folder in [CACHE_DIR, SCREENSHOTS_DIR, BACKUPS_DIR, OUTPUTS_DIR]:
    os.makedirs(folder, exist_ok=True)

# ==========================================
# SCRAPER SETTINGS
# ==========================================
MAX_LEADS_PER_LOCATION = 200
HEADLESS = os.getenv("SCRAPER_HEADLESS", "false").lower() == "true"

# ==========================================
# WORKER POOL & MULTITHREADING
# ==========================================
MAX_WORKERS = min(4, os.cpu_count() or 4)
PROXY_ENABLED = os.getenv("PROXY_ENABLED", "").lower() in {"true", "1", "yes"}
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "1800"))
CATEGORY_BATCH_SIZE = 5  # Process N items per category before round-robin switching

# ==========================================
# TIMED SESSION & CHECKPOINT SETTINGS
# ==========================================
RUN_MODE = "timed"  # Options: "timed" or "continuous"
MAX_RUNTIME_MINUTES = 45  # Run in controlled sessions of 45 minutes

RANDOM_DELAY_MIN = 1.0
RANDOM_DELAY_MAX = 2.5
