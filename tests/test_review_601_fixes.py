"""Regressions for the review of the Android alpha branch: quote errors, races, restore, packaging, installer."""
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from tests.support.web import WebEnv
from tools import make_release
from wifiyar import backup, db, util
from wifiyar.services import accounts, food

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "deploy" / "install-server.sh"


class Base(unittest.TestCase):
    def setUp(self):
        self.e = WebEnv(gateway=True)
        self.addCleanup(self.e.close)


class QuoteRefusals(Base):
    def test_policy_refusals_are_answers_not_server_errors(self):
        now = util.iso()
        self.e.conn.execute(
            "INSERT INTO resources(name,capacity,price_per_hour,per_person,code,created_at,updated_at) "
            "VALUES('mid',13,100000,1,'s7',?,?)", (now, now)
        )
        local = util.now().astimezone(ZoneInfo(self.e.cfg.TIMEZONE)).replace(second=0, microsecond=0)
        soon = local + timedelta(minutes=30 - local.minute % 30)
        tomorrow = (local + timedelta(days=1)).replace(hour=12, minute=0)
        cases = ({"start": soon}, {"start": tomorrow, "seats": "1"})
        for case in cases:
            query = {"resource": "s7", "minutes": 60, "people": 13,
                     "seats": ",".join(map(str, range(1, 14))), **case}
            if "seats" in case:
                query["people"] = 1
            query["start"] = case["start"].strftime("%Y-%m-%dT%H:%M")
            r = self.e.client().get("/api/v1/public/quote", query_string=query)
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            self.assertFalse(r.get_json()["data"]["valid"])
            self.assertTrue(r.get_json()["data"]["reason"])


class Races(Base):
    def race(self, work):
        """Run `work(conn)` twice at once; each thread pauses at its first util call until both arrived."""
        barrier, seen, results = threading.Barrier(2), threading.local(), []

        def pausing(real):
            def inner(*a, **kw):
                if not getattr(seen, "done", False):
                    seen.done = True
                    try:
                        barrier.wait(1)
                    except threading.BrokenBarrierError:
                        pass                      # the other one is (correctly) waiting for the write lock
                return real(*a, **kw)
            return inner

        def run():
            conn = db.connect(self.e.cfg.DB_PATH, ensure_wal=False)
            try:
                results.append(work(conn))
            except Exception as ex:               # reported by the assertion below
                results.append(ex)
            finally:
                conn.close()

        with mock.patch.object(util, "iso", pausing(util.iso)):
            threads = [threading.Thread(target=run) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        return results

    def test_two_tills_adding_one_phone_get_one_account(self):
        out = self.race(lambda c: accounts.create_walkin(c, "a", "09121112222"))
        self.assertEqual(sorted(new for _, new in out), [False, True], out)
        self.assertEqual(len({aid for aid, _ in out}), 1)

    def test_identical_food_orders_replay_instead_of_failing(self):
        now = util.iso()
        item = self.e.conn.execute(
            "INSERT INTO menu_items(name,category,price,created_at,updated_at) VALUES('x','y',90000,?,?)",
            (now, now)
        ).lastrowid
        out = self.race(lambda c: food.create(
            c, self.e.cfg, name="a", items=[{"menu_id": item, "qty": 1}], idem_key="same"
        )[1])
        self.assertEqual(sorted(out), [False, True], out)


class Restore(Base):
    def test_incomplete_database_is_refused_and_live_data_is_untouched(self):
        self.e.conn.execute("INSERT INTO accounts(kind,phone,name,created_at) VALUES('registered','0912','k',?)",
                            (util.iso(),))
        bad = os.path.join(tempfile.mkdtemp(), "bad.db")
        self.addCleanup(shutil.rmtree, os.path.dirname(bad), True)
        rows = self.e.conn.execute(
            "SELECT version,name,checksum,applied_at FROM schema_migrations"
        ).fetchall()
        c = sqlite3.connect(bad)
        c.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, name TEXT, checksum TEXT, "
                  "applied_at TEXT)")
        c.executemany("INSERT INTO schema_migrations VALUES(?,?,?,?)", [tuple(r) for r in rows])
        c.commit()
        c.close()
        with self.assertRaisesRegex(backup.BackupError, "incomplete schema"):
            backup.restore(self.e.cfg, bad)
        self.assertEqual(self.e.conn.execute("SELECT COUNT(*) n FROM accounts").fetchone()["n"], 1)

    def test_a_real_backup_still_restores(self):
        info = backup.create(self.e.cfg)
        out = backup.restore(self.e.cfg, os.path.join(self.e.cfg.BACKUP_DIR, info["filename"]))
        self.assertTrue(out["safety_backup"])


class Packaging(unittest.TestCase):
    def test_every_env_file_but_the_examples_is_left_out(self):
        for name in (".env", ".env.local", ".env.production", "deploy/wifiyar.env"):
            self.assertTrue(make_release.forbidden(name), name)
        for name in ("deploy/.env.example", ".env.local.example", "wifiyar/env.py"):
            self.assertFalse(make_release.forbidden(name), name)


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "needs bash")
class Installer(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def bash(self, script, **env):
        return subprocess.run(["bash", "-c", 'source "$1" && ' + script, "t", str(INSTALLER)],
                              env={**os.environ, **env}, capture_output=True, text=True)

    def test_public_mode_is_saved_only_after_the_2fa_gate(self):
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('check_public_staff_2fa; configure_admin_access_env', text)
        self.assertNotIn("write_env; configure_admin_access_env", text)
        env_file = os.path.join(self.dir, "env")
        r = self.bash('chown(){ :; }; APP_DIR="$D"; mkdir -p "$D/venv/bin"; '
                      'printf "#!/bin/sh\\necho key\\n" > "$D/venv/bin/python"; chmod +x "$D/venv/bin/python"; '
                      'write_env', D=self.dir, ENV_FILE=env_file, ADMIN_ACCESS_MODE="public")
        self.assertEqual(r.returncode, 0, r.stderr)
        written = Path(env_file).read_text()
        self.assertIn("\nADMIN_ACCESS_MODE=allowlist\n", written)
        self.assertIn("\nREQUIRE_TOTP_ENROLLED_LOGIN=0\n", written)

    def test_units_follow_custom_paths_and_user(self):
        r = self.bash('render_units "$D"', D=self.dir, APP_DIR="/srv/a", DATA_DIR="/opt/wifiyar/data",
                      ENV_FILE="/srv/conf/x.env", SVC_USER="cafe")
        self.assertEqual(r.returncode, 0, r.stderr)
        for name in ("wifiyar-web.service", "wifiyar-worker.service"):
            unit = Path(self.dir, name).read_text()
            for line in ("User=cafe", "WorkingDirectory=/srv/a", "EnvironmentFile=/srv/conf/x.env",
                         "ReadWritePaths=/opt/wifiyar/data"):
                self.assertIn("\n" + line + "\n", unit)

    def test_missing_certificate_or_dead_service_is_a_failure(self):
        for cert, health, code in ((1, 1, 0), (0, 1, 1), (1, 0, 1)):
            r = self.bash(f"CERT_OK={cert}; HEALTH_OK={health}; exit_status")
            self.assertEqual(r.returncode, code, r.stderr)


if __name__ == "__main__":
    unittest.main()
