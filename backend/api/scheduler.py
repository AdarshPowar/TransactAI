# api/scheduler.py

import threading
import time
from datetime import datetime, timedelta
import pandas as pd

try:
    from backend.training.train_model import train_with_feedback
except ModuleNotFoundError:  # pragma: no cover - legacy import fallback
    from training.train_model import train_with_feedback
from api.db import SessionLocal
from api.ledger import training_records


def run_nightly_retrain(app, hour=3, minute=0):
    """
    Runs every day at the specified hour/minute.
    Default time: 3:00 AM IST
    """
    def scheduler_thread():
        while True:
            now = datetime.now()

            # next run = tomorrow at 3:00 AM
            next_run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if now >= next_run:
                next_run = next_run + timedelta(days=1)

            wait_seconds = (next_run - now).total_seconds()
            print(f"[SCHEDULER] Next retrain scheduled at {next_run} (in {wait_seconds} seconds)")

            time.sleep(wait_seconds)

            # ---- RUN TRAINING ----
            try:
                print("[SCHEDULER] Nightly retrain started...")

                # DB session
                with SessionLocal() as db:
                    records = training_records(db)

                if not records:
                    print("[SCHEDULER] No feedback rows found. Training skipped.")
                    continue

                # Prepare feedback DF
                feedback_df = pd.DataFrame.from_records(records)

                # Train
                result = train_with_feedback(feedback_df)
                print(f"[SCHEDULER] Training complete: {result}")

                # Reload classifier in API
                from api.main import _load_classifier
                from api.health import model_loaded
                new_classifier = _load_classifier()
                if not model_loaded(new_classifier):
                    raise RuntimeError("Failed to reload the trained classifier")
                app.state.classifier = new_classifier

                print("[SCHEDULER] New model reloaded successfully.")

            except Exception:
                print("[SCHEDULER] Nightly training or classifier reload failed")

    # Background thread (daemon)
    thread = threading.Thread(target=scheduler_thread, daemon=True)
    thread.start()
    print("✅ Nightly Retraining Scheduler Started")
