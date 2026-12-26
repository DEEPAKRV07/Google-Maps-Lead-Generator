"""Single-flight headless scraper. Do not pass API or sender secrets into Chromium."""
import logging
import os
import subprocess
import sys
from pathlib import Path

import portalocker
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from database.upgrade import database_path
from lead_store import connect, team
from migrate_and_filter import REPO_ROOT, run_prefilter

router = APIRouter(prefix="/scraper", dependencies=[Depends(team)])
log = logging.getLogger(__name__)


def enabled() -> bool:
    return os.getenv("AUTO_SCRAPE_ENABLED", "false").strip().lower() == "true"


def run_job(job_id: int, lock: portalocker.Lock, work: Path) -> None:
    state = "FAILED"
    try:
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "HOME", "PATH", "TEMP", "TMP", "SYSTEMROOT", "LOCALAPPDATA", "USERPROFILE",
            "BRAND_PROFILE_PATH", "COMPANY_NAME", "SENDER_NAME", "WEBSITE_URL",
            "LANG", "PLAYWRIGHT_BROWSERS_PATH", "CACHE_TTL_SECONDS", "PROXY_ENABLED"}}
        env.update(SCRAPER_HEADLESS="true", SCRAPER_INPUT_DIR=str(REPO_ROOT),
                   DATABASE_URL="sqlite:///" + str(database_path()))
        result = subprocess.run([sys.executable, str(REPO_ROOT / "lead_generator.py")],
                                cwd=work, env=env, timeout=3600, check=False,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with connect() as db:
            counts = run_prefilter(db)
        state = {0: "COMPLETED", 2: "PAUSED"}.get(result.returncode, "FAILED")
        log.info("Scrape %s %s %s", job_id, state, counts)
    except Exception as exc:
        log.error("Scrape %s failed (%s)", job_id, type(exc).__name__)
    finally:
        try:
            with connect(write=True) as db:
                db.execute("UPDATE scrape_jobs SET status=?,finished_at=CURRENT_TIMESTAMP WHERE id=?",
                           (state, job_id))
        finally:
            lock.release()


@router.post("/run", status_code=202)
def start(background: BackgroundTasks):
    if not enabled():
        raise HTTPException(403, "Automatic scraping is disabled")
    for name in ("categories.txt", "locations.txt"):
        path = REPO_ROOT / name
        if not path.is_file() or not any(line.strip() and not line.lstrip().startswith("#")
                                         for line in path.read_text(encoding="utf8").splitlines()):
            raise HTTPException(422, f"Configure {name} first")
    work = database_path().parent / "scraper"
    work.mkdir(exist_ok=True)
    lock = portalocker.Lock(work / "scrape.lock", mode="a", timeout=0, fail_when_locked=True)
    try:
        lock.acquire()
    except portalocker.exceptions.LockException:
        raise HTTPException(409, "Scrape already in progress") from None
    try:
        with connect(write=True) as db:
            # A released OS lock with a RUNNING row indicates a crashed process.
            db.execute("UPDATE scrape_jobs SET status='INTERRUPTED',finished_at=CURRENT_TIMESTAMP WHERE status='RUNNING'")
            job_id = db.execute("INSERT INTO scrape_jobs(status) VALUES ('RUNNING')").lastrowid
        background.add_task(run_job, job_id, lock, work)
    except Exception:
        lock.release()
        raise
    return {"job_id": job_id, "status": "RUNNING"}


@router.get("/jobs/{job_id}")
def job_status(job_id: int):
    with connect() as db:
        row = db.execute("SELECT id AS job_id,status,started_at,finished_at FROM scrape_jobs WHERE id=?",
                         (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Scrape not found")
        return dict(row)
