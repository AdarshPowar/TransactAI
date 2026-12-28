"""Run native inbox selection and the real Flutter sync against synthetic data."""
import shutil
import sqlite3
import subprocess
from unittest.mock import Mock

import pytest

from backend.tests.test_phase2_mobile import live_api, MOBILE

pytestmark = pytest.mark.usefixtures("postgres_cluster")


def test_native_bank_alert_selection(tmp_path):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not java or not javac:
        pytest.skip("A JDK is required for the Android query check")
    query = MOBILE / "android/app/src/main/java/com/transactai/app/BankAlertQuery.java"
    harness = tmp_path / "InboxCheck.java"
    harness.write_text("""
package com.transactai.app;
import java.util.Arrays;
public class InboxCheck {
    static void emit(BankAlertQuery q) {
        System.out.println(q.where.replace("₹", "RUPEE_SYMBOL"));
        System.out.println(q.order);
        System.out.println(String.join(",", q.args));
    }
    public static void main(String[] args) {
        BankAlertQuery first = new BankAlertQuery(10, 12);
        first.after(10, 0);
        emit(first);
        BankAlertQuery second = new BankAlertQuery(10, 12);
        second.after(11, 100);
        emit(second);
        BankAlertQuery review = new BankAlertQuery(10, 12);
        review.pending(Arrays.asList(1, 150, 151, 152));
        emit(review);
        String paid = "A/c debited INR 150 at Amazon.";
        assert BankAlertQuery.withoutCodes(paid + " Never share OTP.").equals(paid);
        assert BankAlertQuery.withoutCodes(paid + " Never share your PIN.").equals(paid);
        assert BankAlertQuery.withoutCodes("OTP 123456. " + paid + " Never share OTP.").isEmpty();
        assert BankAlertQuery.withoutCodes(paid + " Never share your OTP 123456.").isEmpty();
    }
}
""", encoding="utf-8")
    subprocess.run([javac, "-encoding", "UTF-8", "-d", tmp_path, query, harness], check=True, timeout=45)
    probe = subprocess.run([java, "-ea", "-cp", tmp_path, "com.transactai.app.InboxCheck"],
                           capture_output=True, text=True, timeout=20)
    assert probe.returncode == 0, probe.stderr
    lines = probe.stdout.replace("RUPEE_SYMBOL", "₹").splitlines()
    # Android's inbox provider uses SQLite. Execute the actual Java selection
    # on an in-memory provider fixture. The API uses only Docker PostgreSQL.
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE inbox (_id INTEGER PRIMARY KEY, date INTEGER, body TEXT)")
        db.executemany("INSERT INTO inbox VALUES (?,?,?)", [
            *((i, 11, "A/c debited INR 150. Never share OTP.") for i in range(1, 151)),
            (151, 10, "INR 100 paid before consent"),
            (152, 13, "Future INR 100"),
            (153, 12, "OTP 123456 for payment INR 100"),
            (154, 12, "unrelated message"),
            (155, 12, "Card charged ₹150. Payment due date is 15 Jan."),
        ])

        def select(offset):
            where, order, params = lines[offset:offset + 3]
            rows = db.execute(f"SELECT _id FROM inbox WHERE {where} ORDER BY {order}", params.split(","))
            return [row[0] for row in rows.fetchmany(100)]

        assert select(0) == list(range(1, 101))
        assert select(3) == [*range(101, 151), 155]
        assert select(6) == [150, 1]
    finally:
        db.close()


def test_flutter_backlog_through_live_api(live_api, isolated_api, monkeypatch):
    flutter = shutil.which("flutter.bat") or shutil.which("flutter")
    if not flutter or not (MOBILE / ".dart_tool/package_config.json").is_file():
        pytest.skip("Flutter with resolved dependencies is required")
    http, _, requests = live_api
    app = isolated_api[0].app
    model = Mock(spec=["predict"])
    model.predict.return_value = {"category": "Food", "confidence": 0.99}
    monkeypatch.setattr(app.state, "classifier", model)
    result = subprocess.run([
        flutter, "--no-version-check", "test", "--no-pub", "--reporter", "expanded",
        f"--dart-define=PHASE12_TEST_PORT={http.base_url.port}", "test/probes/phase12_postgres.dart",
    ], cwd=MOBILE, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2200:]
    assert requests.count(("POST", "/classify", 200, True)) == 151
    assert model.predict.call_count == 150
