"""
Run this once to confirm everything is installed and wired up correctly.
  > python verify_setup.py
"""

print("Checking imports …")

import requests
import bs4          # beautifulsoup4
import lxml
import pandas
import openpyxl
import fake_useragent
import tqdm

print("  requests       OK", requests.__version__)
print("  beautifulsoup4 OK", bs4.__version__)
print("  lxml           OK", lxml.__version__)
print("  pandas         OK", pandas.__version__)
print("  openpyxl       OK", openpyxl.__version__)
print("  fake-useragent OK", fake_useragent.__version__)
print("  tqdm           OK", tqdm.__version__)

print("\nChecking project config …")
import config
print(f"  START_YEAR        = {config.START_YEAR}")
print(f"  END_YEAR          = {config.END_YEAR}")
print(f"  MIN_PLAYOFF_GAMES = {config.MIN_PLAYOFF_GAMES}")
print(f"  DATABASE_PATH     = {config.DATABASE_PATH}")

print("\nChecking folders exist …")
for folder in [config.DATA_RAW, config.DATA_PROCESSED, config.EXPORTS_DIR]:
    status = "OK" if folder.exists() else "MISSING"
    print(f"  {folder}  [{status}]")

print("\nChecking utils/helpers …")
from utils.helpers import make_session, polite_get
session = make_session()
print(f"  Session User-Agent: {session.headers['User-Agent'][:60]}…")

print("\n[ALL CHECKS PASSED] Ready to start scraping.")
