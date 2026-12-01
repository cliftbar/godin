"""odin's hourly run: ingest new NHC advisories, model and render each pending storm, update its site page.

    python scripts/godin_local.py                  ingest the feed, process pending advisories
    python scripts/godin_local.py --replay al092026 mark a storm's latest advisory unprocessed, then run
    python scripts/godin_local.py --year 2025       re-render a whole season (al01..al<N>), no feed

Configuration (environment):
    DATABASE_URL          odin's database (bin/rss owns the schema and migrates it first)
    ODIN_PUBLISH          1: upload to GCS and push the site pages to git. Default 0: render only (dev)
    ODIN_SITE_DIR         where the site repo is checked out for page updates (default ./site-checkout)
    ODIN_GIT_REMOTE       the site repo to clone and push (default: the Gitea repo over HTTPS)
    ODIN_GIT_SSH_KEY      private key file for an ssh:// remote (a deploy key with write access)
    ODIN_GIT_KNOWN_HOSTS  known_hosts file for that remote (pinned host key)
    GOOGLE_APPLICATION_CREDENTIALS  GCS service account (only when publishing)
"""
import argparse
import datetime
import os
import subprocess
import sys
import time

from subprocess import CompletedProcess
from typing import Any, List, Dict
from pathlib import Path

from sqlalchemy import Engine, create_engine, Connection, text, CursorResult

import qgis_layout_exporter

PUBLISH: bool = os.getenv("ODIN_PUBLISH", "0") == "1"
SITE_DIR: Path = Path(os.getenv("ODIN_SITE_DIR", "site-checkout")).absolute()
GIT_REMOTE: str = os.getenv("ODIN_GIT_REMOTE", "https://git.cliftbar.site/cliftbar/godin.git")
GIT_AUTHOR_NAME: str = os.getenv("ODIN_GIT_AUTHOR_NAME", "cliftbar")
GIT_AUTHOR_EMAIL: str = os.getenv("ODIN_GIT_AUTHOR_EMAIL", "cwbarclift@gmail.com")


def run(cmd: List[str], cwd: Path = None, env: Dict[str, str] = None) -> str:
    """Run a command, print its output, fail the run if it fails."""
    proc: CompletedProcess = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out: str = str(proc.stdout, "utf-8")
    print(out, end="" if out.endswith("\n") or not out else "\n")
    proc.check_returncode()
    return out


def git_env() -> Dict[str, str]:
    env: Dict[str, str] = dict(os.environ)
    key: str = os.getenv("ODIN_GIT_SSH_KEY", "")
    if key:
        # ssh refuses a key others can read; Secret mounts are group-readable. Use a private copy.
        private: Path = Path.home() / ".ssh" / "odin_deploy_key"
        if not private.exists():
            private.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            private.write_bytes(Path(key).read_bytes())
            private.chmod(0o600)
        key = str(private)
        known: str = os.getenv("ODIN_GIT_KNOWN_HOSTS", "")
        hosts: str = f"-o UserKnownHostsFile={known} -o StrictHostKeyChecking=yes" if known else "-o StrictHostKeyChecking=accept-new"
        env["GIT_SSH_COMMAND"] = f"ssh -i {key} -o IdentitiesOnly=yes {hosts}"
    env.update(GIT_AUTHOR_NAME=GIT_AUTHOR_NAME, GIT_AUTHOR_EMAIL=GIT_AUTHOR_EMAIL,
               GIT_COMMITTER_NAME=GIT_AUTHOR_NAME, GIT_COMMITTER_EMAIL=GIT_AUTHOR_EMAIL)
    return env


def engine_from_env() -> Engine:
    url: str = os.getenv("DATABASE_URL", "")
    if not url:
        sys.exit("DATABASE_URL is not set")
    return create_engine(url.replace("postgresql://", "postgresql+psycopg2://", 1))


## Git
def git_setup():
    """Fresh shallow clone of the site repo (with the Hugo theme) into SITE_DIR."""
    if (SITE_DIR / ".git").exists():
        run(["git", "fetch", "--depth", "1", "origin", "main"], cwd=SITE_DIR, env=git_env())
        run(["git", "reset", "--hard", "origin/main"], cwd=SITE_DIR, env=git_env())
        run(["git", "submodule", "update", "--init", "--depth", "1"], cwd=SITE_DIR, env=git_env())
        return
    run(["git", "clone", "--depth", "1", "--branch", "main", "--recurse-submodules", "--shallow-submodules",
         GIT_REMOTE, str(SITE_DIR)], env=git_env())


def git_push(storms: List[str]):
    """Commit changed pages and push. Fails the run (before advisories are marked processed) on error."""
    run(["git", "add", "ssg/content"], cwd=SITE_DIR)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=SITE_DIR).returncode == 0:
        print("no page changes to push")
        return
    run(["git", "commit", "-q", "-m", f"auto build of {', '.join(storms)}"], cwd=SITE_DIR, env=git_env())
    run(["git", "push", "origin", "HEAD:main"], cwd=SITE_DIR, env=git_env())


# Hugo
def create_update_ssg(storm_id: str, storm_name: str, storm_year: int, res: int, file_ts: str, draft: bool = True, ssg_data: Dict = None):
    storm_ssg_name: str = f"{storm_id}_{storm_name.lower()}{storm_year}.md"
    post_path: Path = SITE_DIR / "ssg" / "content" / "hurricane" / str(storm_year) / storm_ssg_name
    ssg_data = {} if ssg_data is None else ssg_data

    if not post_path.exists():
        current_env = dict(os.environ)
        current_env["HUGO_HURRICANE_RES"] = str(res)
        current_env["HUGO_HURRICANE_TS"] = file_ts
        current_env["HUGO_HURRICANE_ADV_NUM"] = str(ssg_data.get("adv_number", "-1"))
        current_env["HUGO_HURRICANE_DISCUSSION"] = ssg_data.get("discussion", "No Discussion")
        current_env["HUGO_HURRICANE_SOURCES"] = ";".join(ssg_data.get("sources", ["None"]))
        current_env["HUGO_HURRICANE_STORM_ID"] = storm_id
        current_env["HUGO_HURRICANE_STORM_NAME"] = storm_name.lower()
        current_env["HUGO_HURRICANE_STORM_YEAR"] = str(storm_year)

        hugo_proc: CompletedProcess[Any] = subprocess.run(
            ["hugo", "new", "-v", f"hurricane/{storm_year}/{storm_ssg_name}"],
            cwd=SITE_DIR / "ssg", env=current_env,
            stdout=subprocess.PIPE
        )
        print(f"hugo stdout: {hugo_proc.stdout}")
        print(f"hugo stderr: {hugo_proc.stderr}")
        hugo_proc.check_returncode()
        # print("Hugo post created")

        if not draft:
            lines_out: List[str] = []
            with post_path.open("r") as p:
                post_text: List[str] = p.readlines()
                for line in post_text:
                    if not draft and line.startswith("draft:"):
                        line = f"draft: {str(draft).lower()}\n"

                    lines_out.append(line)

            with post_path.open("w") as p:
                p.writelines(lines_out)
    else:
        lines_out: List[str] = []
        with post_path.open("r") as p:
            post_text: List[str] = p.readlines()
            lines_subbed: List[str] = []
            for line in post_text:
                if line.startswith("resolution:"):
                    line = f"resolution: {res}\n"
                elif line.startswith("hurricane_timestamp:"):
                    line = f"hurricane_timestamp: {file_ts}\n"
                elif line.startswith("adv_number:"):
                    line = f"adv_number: {ssg_data.get('adv_number', '-1')}\n"
                elif line.startswith("adv_sources:"):
                    line = f"adv_sources: {';'.join(ssg_data.get('sources', ['None']))}\n"
                elif line.startswith("last_updated:"):
                    line = f"last_updated: {datetime.datetime.now(tz=datetime.timezone.utc).replace(microsecond=0).isoformat()}\n"
                elif line.startswith("draft:") and not draft:
                    line = f"draft: {str(draft).lower()}\n"
                elif line.startswith("title:"):
                    line = f"title: {storm_name.title()} {storm_year}\n"
                elif line.startswith("storm_name:"):
                    line = f"storm_name: {storm_name.lower()}\n"

                lines_subbed.append(line)

            for line in lines_subbed:
                if str.strip(line) == "## Official Advisory Discussion":
                    lines_out.append(line)
                    lines_out.append(ssg_data.get("discussion", "No Discussion"))
                    break
                else:
                    lines_out.append(line)

        with post_path.open("w") as p:
            p.writelines(lines_out)


# Go Code
def run_model(storm_id: str, resolution: int, include_forecasts: bool = False) -> str:
    godin_binary: Path = Path(".", "bin", "godin")
    start_time: float = time.time()
    model_proc: CompletedProcess[Any] = subprocess.run(["./"+str(godin_binary), "-res", str(resolution), storm_id],
                                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(f"model stdout: {model_proc.stdout}")
    print(f"model stderr: {model_proc.stderr}")
    model_proc.check_returncode()
    end_time: float = time.time()
    model_proc_out: str = str(model_proc.stdout, "utf-8")
    # print(model_proc_out)
    print(f"model {storm_id} took {end_time - start_time}s")
    output_lines: List[str] = model_proc_out.splitlines()
    storm_name: str = [li for li in output_lines if li.startswith("Name:")][0].split(":")[1].strip()

    # print(f"model run for {storm_name} finished")
    return storm_name


# Single Storm Coordination
def godin_storm(storm_id: str, resolution: int = 100, include_forecasts: bool = False, ssg_draft: bool = True, ssg_data: Dict = None) -> str:
    print(f"running {storm_id}")
    year: int = int(storm_id[-4:])

    name: str = run_model(storm_id, resolution, include_forecasts)

    raster_start: float = time.time()
    hurricane_base: str = f"{name.upper()}_{year}_{resolution}x{resolution}"
    # importlib.reload(qgis_layout_exporter)
    # print("qgis reloaded")

    smol = False
    if smol:
        print("1: " + qgis_layout_exporter.smol_run(hurricane_base, include_forecasts))
        print("2: " + qgis_layout_exporter.smol_run(hurricane_base, include_forecasts))
        return name
    hurricane_raster: str = qgis_layout_exporter.export_qgis_layout_png(hurricane_base, include_forecasts)

    model_proc: CompletedProcess[Any] = subprocess.run(["python", "./scripts/qgis_layout_exporter.py", hurricane_base, str(include_forecasts)],
                                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(f"model stdout: {model_proc.stdout}")
    print(f"model stderr: {model_proc.stderr}")
    model_proc.check_returncode()
    # hurricane_raster: str = str(model_proc.stdout, "utf-8")
    print("qgis done")
    # print(ssg_data)
    # year: int = int(storm_id[-4:])
    # name = ssg_data['name'].lower()
    # data_path: str = f"{os.getcwd()}/data/{name}{year}"
    # hurricane_raster: str = Path(
    #     f"{data_path}/{name}{year}_{resolution}_{ts.isoformat().replace(':', '')}.jpeg"
    # )

    hurricane_raster_path: Path = Path(hurricane_raster)
    hurricane_raster_ts: str = hurricane_raster_path.stem.split("_")[-1]
    print(f"Raster completed: {time.time() - raster_start}s")

    if PUBLISH:
        from event_uploader import upload_event  # google-cloud-storage, only needed when publishing
        upload_start: float = time.time()
        upload_event(hurricane_raster_path.name)
        print(f"Upload completed: {time.time() - upload_start}s")
    else:
        print("ODIN_PUBLISH is off: not uploading to GCS")

    ssg_start: float = time.time()
    create_update_ssg(storm_id, name, year, resolution, hurricane_raster_ts, ssg_draft, ssg_data)
    print(f"SSG completed: {time.time() - ssg_start}s")

    # print("godin storm finished\n")
    return name


# Multi Storm Coordination
def godin_year(year: int, storm_count: int):
    """Re-render a whole season (al01<year> .. al<storm_count><year>) and push the pages."""
    git_setup()
    storms: list = []
    resolution: int = 100
    for i in range(1, storm_count + 1):
        storm: str = f"al{i:02d}{year}"
        storms.append(storm)
        godin_storm(storm, resolution, include_forecasts=False, ssg_draft=False)
        print(f"{storm} finished, {i} out of {storm_count} for year {year}")

    if PUBLISH:
        git_push([str(year)])


def nhc_adv_rss(migrate_only: bool = False):
    """bin/rss migrates the schema, then (unless migrate_only) ingests the feed."""
    start_time: float = time.time()
    run(["./bin/rss"] + (["migrate"] if migrate_only else []))
    print(f"rss took {time.time() - start_time}s")


PENDING_SQL = """
WITH g AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY storm_id ORDER BY adv_num DESC) AS rn FROM odin.nhc_rss)
SELECT * FROM g WHERE NOT processed AND rn = 1
"""


def replay(engine: Engine, storm_id: str):
    """Mark a storm's latest advisory unprocessed, so this run processes it again (dev, off-season)."""
    with engine.begin() as conn:
        res = conn.execute(text("""
            UPDATE odin.nhc_rss SET processed = FALSE
            WHERE id = (SELECT id FROM odin.nhc_rss WHERE storm_id = :storm_id ORDER BY adv_num DESC LIMIT 1)
        """), {"storm_id": storm_id.lower()})
    if res.rowcount != 1:
        sys.exit(f"no advisories for {storm_id} in odin.nhc_rss")
    print(f"replaying {storm_id}")


def generate_pending_adv(do_rss: bool = True, replay_storm: str = None):
    cloud_run_start: float = time.time()

    nhc_adv_rss(migrate_only=not do_rss)

    engine: Engine = engine_from_env()
    if replay_storm:
        replay(engine, replay_storm)

    pending_storms_start: float = time.time()
    conn: Connection
    with engine.begin() as conn:
        res: CursorResult[Any] = conn.execute(text(PENDING_SQL))
        pending_storms = {r["storm_id"]: r["parsed"] for r in res.mappings().all()}
    print(f"{len(pending_storms)} pending storm(s): {time.time() - pending_storms_start}s")
    if not pending_storms:
        return

    git_setup()

    for storm_id, storm in pending_storms.items():
        godin_storm_start: float = time.time()
        godin_storm(storm["storm_id"], 100, include_forecasts=True, ssg_draft=False, ssg_data=storm)
        print(f"godin_storm for {storm_id} completed: {time.time() - godin_storm_start}s")

    if PUBLISH:
        git_push_start: float = time.time()
        git_push([v["name"] for k, v in pending_storms.items()])
        print(f"git_push completed: {time.time() - git_push_start}s")
    else:
        print(f"ODIN_PUBLISH is off: pages updated in {SITE_DIR}, not pushed")

    with engine.begin() as conn:
        for storm_id, storm in pending_storms.items():
            conn.execute(text("UPDATE odin.nhc_rss SET processed = TRUE WHERE storm_id = :storm_id AND adv_num = :adv_num"),
                         {"storm_id": storm["storm_id"], "adv_num": storm["adv_number"]})
    print(f"marked {len(pending_storms)} advisory(ies) processed")

    print(f"adv gen completed: {time.time() - cloud_run_start}s")


def main():
    parser = argparse.ArgumentParser(description="odin: ingest NHC advisories, model, render, update the site")
    parser.add_argument("--replay", metavar="STORM_ID", help="reprocess this storm's latest advisory (e.g. al092026)")
    parser.add_argument("--no-rss", action="store_true", help="don't read the feed (still migrates)")
    parser.add_argument("--year", type=int, help="re-render a whole season instead of pending advisories")
    parser.add_argument("--storm-count", type=int, default=10, help="with --year: storms al01..alN")
    args = parser.parse_args()

    print(f"odin: publish={'on' if PUBLISH else 'off'}, site checkout {SITE_DIR}")
    if args.year:
        godin_year(args.year, args.storm_count)
    else:
        generate_pending_adv(do_rss=not args.no_rss and not args.replay, replay_storm=args.replay)


if __name__ == "__main__":
    main()
