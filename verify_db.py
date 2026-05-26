import logging
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
from database.db import init_db, query

init_db()

tables  = query("SELECT name FROM sqlite_master WHERE type='table'  ORDER BY name")
views   = query("SELECT name FROM sqlite_master WHERE type='view'   ORDER BY name")
indexes = query("SELECT name FROM sqlite_master WHERE type='index'  ORDER BY name")

print("Tables: ",  [r["name"] for r in tables])
print("Views:  ",  [r["name"] for r in views])
print("Indexes:", [r["name"] for r in indexes])
