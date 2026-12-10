"""
Entry point of the prototype: runs the scrapers, saves everything in one CSV
in the SQLite database (calls + run statistics) and in the team database
(utils/aap_db.py: tables appels and stats_scraping).

Examples:
    python main.py                               # all sources, everything
    python main.py --max-items 5                 # quick demo: 5 calls per source
    python main.py --sources anr horizon         # only some sources
    python main.py --no-pdf                      # skip PDF download (much faster)
    python main.py --no-db                       # CSV only, do not touch the databases
"""
import os
import sys
import time
import argparse
import logging
from datetime import datetime

import config
from scrapers import SCRAPERS
from utils import http_client
from utils import aap_db
from utils.database import Database
from utils.storage import save_to_csv
from utils.report import print_fill_report

log = logging.getLogger("main")


def setup_logging(run_id):
    """Show the logs in the terminal and also save them in logs/run_<run_id>.log."""
    os.makedirs(config.LOG_DIR, exist_ok=True)
    log_file = os.path.join(config.LOG_DIR, "run_" + run_id + ".log")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_file, encoding="utf-8")],
    )
    # trafilatura and pdfminer are very talkative, we only keep their warnings
    logging.getLogger("trafilatura").setLevel(logging.WARNING)
    logging.getLogger("pdfminer").setLevel(logging.WARNING)


def parse_arguments():
    """Read the command line options: which sources, how many calls, with or without PDFs."""
    parser = argparse.ArgumentParser(description="Collect calls for proposals (prototype PI2 ESILV).")
    parser.add_argument("--sources", nargs="+", choices=list(SCRAPERS), default=list(SCRAPERS),
                        help="sources to scrape (default: all)")
    parser.add_argument("--max-items", type=int, default=None,
                        help="max number of calls per source (useful for tests)")
    parser.add_argument("--no-pdf", action="store_true",
                        help="do not download nor read the PDFs")
    parser.add_argument("--no-db", action="store_true",
                        help="do not save into the SQLite databases (CSV only)")
    return parser.parse_args()


def run_source(name, args):
    """Run one scraper and return (rows, statistics). One broken source never stops the others."""
    scraper_module = sys.modules[SCRAPERS[name].__module__]
    http_client.request_count = 0
    start = time.time()
    error = ""
    try:
        records = SCRAPERS[name](max_items=args.max_items, with_pdfs=not args.no_pdf)
    except http_client.Blocked as blocked:
        log.error("%s refused us (%s): source stopped", name, blocked)
        records = []
        error = "Blocked: " + str(blocked)
    except Exception as crash:
        log.exception("The %s scraper crashed, moving on to the next source", name)
        records = []
        error = type(crash).__name__ + ": " + str(crash)
    error = error or getattr(scraper_module, "last_error", "")
    stats = {
        "fetched": getattr(scraper_module, "last_fetched", len(records)),
        "kept": len(records),
        "requests": http_client.request_count,
        "duration_s": round(time.time() - start, 1),
        "error": error or None,
    }
    log.info("%s: %d read, %d kept, %d requests, %.1fs%s", name, stats["fetched"], stats["kept"],
             stats["requests"], stats["duration_s"], "  " + error if error else "")
    return records, stats


def print_summary(run_number, status, rows, database):
    print()
    print("=" * 86)
    print("Run", run_number, ":", status)
    print("source".ljust(12) + "read".rjust(7) + "kept".rjust(7) + "new".rjust(6) + "upd".rjust(6)
          + "same".rjust(6) + "req".rjust(6) + "sec".rjust(7) + "  error")
    for name, stats in rows:
        print(name.ljust(12) + str(stats["fetched"]).rjust(7) + str(stats["kept"]).rjust(7)
              + str(stats.get("inserted", "-")).rjust(6) + str(stats.get("updated", "-")).rjust(6)
              + str(stats.get("unchanged", "-")).rjust(6) + str(stats["requests"]).rjust(6)
              + str(stats["duration_s"]).rjust(7) + "  " + (stats["error"] or ""))
    if database is not None:
        states = {row["state"]: row["n"] for row in database.count_by("state")}
        print("Calls in the database by state:", states)
    print("=" * 86)


def main():
    """Run each selected scraper, gather all the rows, save them in one CSV file and in SQLite."""
    # Date and time down to the second: two runs never write the same CSV or log file
    run_id = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    setup_logging(run_id)
    args = parse_arguments()
    if not config.CONTACT_EMAIL:
        log.warning("No contact email in the User-Agent: set AAP_CONTACT_EMAIL before running every week")

    database = None
    db_run = None
    team_db = None
    run_time = datetime.now().isoformat(timespec="seconds")
    if not args.no_db:
        database = Database(config.DB_PATH)
        db_run = database.start_run()
        team_db = aap_db.init_db(config.AAP_DB_PATH)

    all_records = []
    rows = []
    failures = 0
    for name in args.sources:
        log.info("===== %s =====", name)
        records, stats = run_source(name, args)
        if stats["error"] and not stats["error"].startswith("skipped"):
            failures += 1
        if database is not None:
            stats.update(database.upsert_calls(records, db_run))
            database.save_stats(db_run, name, stats)
        if team_db is not None:
            aap_db.sauver_appels(team_db, records)
            aap_db.sauver_stats(team_db, name, stats, run_time)
        rows.append((name, stats))
        all_records.extend(records)

    status = "ok"
    if failures:
        status = "failed" if failures == len(args.sources) else "partial"

    csv_path = os.path.join(config.OUTPUT_DIR, "aap_" + run_id + ".csv")
    save_to_csv(all_records, csv_path)
    print_fill_report(all_records)
    if database is not None:
        database.finish_run(db_run, status)
    print_summary(db_run if db_run else run_id, status, rows, database)
    if database is not None:
        database.close()
        print("Database:", config.DB_PATH)
    if team_db is not None:
        team_db.close()
        print("Team database:", config.AAP_DB_PATH)
    print("CSV file:", csv_path)
    return 1 if status == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
