# TransactAI Phase 2, iteration 6 verification

## Two-user mobile verification · 11 December 2026

**The Flutter HTTP flow failed for both users.** The live backend control passed on Docker PostgreSQL 14.20. A separate rerun passed all four refresh and twelve authentication and isolation checks. [Live mobile and backend results](phase2-mobile-client-verification.txt) · [16 regression checks](phase2-mobile-backend-checks.txt)

| Check | Result | Evidence |
|---|---|---|
| Flutter signup and login | Failed for both users | The Dart service sent `POST /signup` and `POST /login`. Both returned 404. FastAPI currently serves those routes at `/auth/auth/signup` and `/auth/auth/login`. At the registered signup route, omitting the phone returned 422. Supplying it created each account with 201, and the same credentials returned 200 at the registered login route. |
| Flutter refresh rotation | Blocked | The email flow signs in through Firebase, ignores backend auth errors and sets a local signed-in flag. The app does not retain a backend token pair or call the backend refresh endpoint. |
| Flutter transaction flow and isolation | Blocked | For both accounts the backend received no bearer token on the transaction list, summary, classification or manual correction. Every request returned 401. The Dart classify method surfaced the 401 as a 503. Neither mobile session reached its own data, so displayed-data isolation and switching users on one device remain unverified. |
| Backend refresh rotation | Passed for both users | Over live HTTP, each user's fresh token rotated with 200, replay returned 401, and the replacement rotated successfully after both users had written data. The new access tokens loaded the correct profiles. |
| Backend two-user isolation | Passed | Both users saved a purchase in the same category. After both writes and token rotations, each list contained exactly its owner's row. Alice's summary was 12.50 and Bob's was 41.00. |

The probe ran the app's unmodified Dart `ApiService` with Dart 3.12.0 and its locked HTTP dependency versions. The test transport sent all sockets to a loopback FastAPI server, preserving request paths, headers and bodies. Synthetic users and writes went only to a migrated disposable PostgreSQL database. Docker removed the container and temporary storage. No Android device or configured emulator was available. The rendered app, Firebase sign-in and device-local account switching were outside this execution. [Flutter login and signup](../../frontend/transact_ai_mobile/lib/main.dart) · [Mobile HTTP service](../../frontend/transact_ai_mobile/lib/services/api_service.dart)

To repeat with Docker running, use the project Python environment with `requirements-isolation.txt` and `uvicorn==0.22.0`. Run `flutter pub get` in `frontend/transact_ai_mobile`, then run the following from the repository root with Dart on PATH. The client check fails while the integration issues above persist. [Live HTTP checks](../../backend/tests/test_phase2_mobile.py) · [Dart probe](../../frontend/transact_ai_mobile/test/probes/phase2_http.dart)

```powershell
python -m pytest --phase2-postgres backend/tests/test_phase2_mobile.py backend/tests/test_auth.py::TestRefreshTokenRotation test_isolation.py -vs --tb=short
```

## Docker PostgreSQL 14 and legacy feedback recovery · 11 December 2026

**23 passed, 0 failed, 0 skipped** in 23.65 seconds on PostgreSQL 14.20 using Docker’s `postgres:14` image. This covers all 20 earlier checks and three new cleanup checks. The separate SQLite regression run passed all 16 rotation and isolation checks in 13.10 seconds. [Docker PostgreSQL transcript](phase2-docker-postgres14-feedback.txt)

| Check | Passed | Observed result |
|---|---:|---|
| Legacy feedback recovery | 3/3 | A constraint failure during INSERT or COMMIT returned HTTP 500. In both cases the handler closed the cursor, returned an idle connection to the pool and accepted the next write on the same PostgreSQL session. An independent session saw only the successful writes. When rollback itself was impossible, the pool discarded the broken connection and the next transaction used a fresh session. |
| Migrations | 4/4 | Upgrade, retry and rollback preserved the tested legacy data. An incompatible baseline aborted the upgrade atomically, and rollback refused to erase new ownership. |
| Refresh-token rotation | 4/4 | A fresh token rotated and replay returned HTTP 401. Its replacement worked. Concurrent refresh produced one winner, interrupted issuance preserved the original token, and a legacy token rotated once. |
| Authentication and two-user isolation | 12/12 | The API rejected missing or invalid credentials. Transactions, summaries, budgets and insights remained scoped to each user. Both feedback paths recorded the authenticated owner. |

The legacy writer now manages cursor closure, commit, rollback and pool return in one place. Its raw psycopg2 pool supports concurrent request threads. [Transaction helper](../../backend/api/database.py) · [Recovery tests](../../backend/tests/test_feedback_cleanup.py)

### Reproduce on Docker

With Docker running and `requirements-isolation.txt` installed in the project Python environment, run this from the repository root.

```powershell
python -m pytest --phase2-postgres backend/tests/test_feedback_cleanup.py backend/tests/test_phase2_migrations.py backend/tests/test_auth.py::TestRefreshTokenRotation test_isolation.py -v --tb=short
```

The harness starts a uniquely named container with a temporary in-memory data directory and a random loopback port. It checks the server version and generated database role before migrating a synthetic baseline. The container and its temporary storage were removed after the run. The deployment Compose configuration points the backend at `postgres:5432` and makes pgAdmin optional through the `admin` profile. [Compose configuration](../../docker-compose.yml)

All requested backend checks passed. Applying the migrations to the existing database and verifying the mobile end-to-end flow remain pending. This run used only disposable data.

## Disposable PostgreSQL migration verification · 10 December 2026

**20 passed on PostgreSQL 16.14** in 38.01 seconds. Four cases verified the migration, four verified refresh-token rotation and twelve verified HTTP access and ownership. The SQLite regression run also passed all 16 rotation and isolation cases. Both runs had zero failures, errors or skips. [PostgreSQL transcript](phase2-postgresql-migration-verification.txt) · [SQLite transcript](phase2-sqlite-migration-verification.txt)

The harness initialized its own password-protected cluster, checked its data directory, and migrated a synthetic reconstruction of the audited schema. Each HTTP test ran against a fresh database cloned from that migrated template. Both the SQLAlchemy engine and the raw psycopg2 pool used the private server. No rows or credentials came from the existing database. The harness stopped the server and removed its temporary directory.

| Area | Verified outcome |
|---|---|
| Upgrade and retries | The upgrade added nullable ownership to ORM feedback, per-user budget uniqueness, ownership indexes and foreign keys, the separate legacy feedback table, and refresh-token storage. It preserved seven synthetic NULL-owned transactions and three synthetic feedback rows through upgrade, repeat upgrade, rollback and reapplication. |
| Budget history | On the audited empty-budget baseline, the owner column became non-nullable. With an existing unowned budget, its ID, amount and NULL owner survived. A check constraint rejects new ownerless budgets in that variant. No user was assigned ownership by default. |
| Rollback | Rollback restored the original global budget uniqueness on an unused upgrade. It refused to discard a newly owned feedback row. An incompatible pre-existing refresh-token table caused the upgrade to abort atomically and left the original schema and data in place. |
| Refresh rotation | A fresh token rotated, replay returned 401, its replacement worked, and a second session remained usable. Two concurrent requests had exactly one winner. Interrupted issuance preserved the original token. An old-format refresh token could be consumed once. |
| Two-user isolation | Each real signup saw only its own transactions, summaries, budgets and insights, including after a same-category budget reset. Both manual feedback and legacy feedback persisted under the authenticated owner. A separate database session read the committed legacy rows after each user supplied the other user's ID in the request. |

### Migration files and rollout boundary

The scripts target the audited `public` schema. They run transactionally and record version `001_phase2_ownership` in `public.transactai_schema_migrations`. The upgrade leaves transaction ownership nullable. The rollback leaves the empty version ledger available for future migrations. It refuses to drop nonempty session or legacy-feedback tables or to erase populated feedback/budget owner columns. [Forward SQL](../../backend/migrations/001_phase2_ownership.up.sql) · [Rollback SQL](../../backend/migrations/001_phase2_ownership.down.sql)

The existing database was never contacted during this verification. Application to that database remains pending. Before a separately authorized rollout, recheck the audited baseline and row counts on the target, confirm a restorable backup, and schedule the schema locks. If Phase 2 writes have already occurred, preserve those records and use a reviewed recovery plan. The repository's Compose file specifies PostgreSQL 14. Exact-version validation on 14 and the mobile end-to-end flow remain open. The legacy feedback handler's error-path rollback and pool return also remain open from the earlier code review. Its successful persistence path is now verified.

The 10 December run used a native temporary PostgreSQL 16.14 cluster. The current harness and reproduction command are documented in [Reproduce on Docker](#reproduce-on-docker).

## Refresh-token rotation and isolation rerun · 10 December 2026

**16 passed, 0 failed, 0 skipped.** The project interpreter ran four rotation checks followed by all 12 Phase 2 isolation tests in 8.31 seconds. Pytest reported four dependency deprecation warnings. Each suite used a temporary SQLite database with PostgreSQL connections blocked. [Complete test output](phase2-refresh-rotation.txt)

| Rotation check | Observed outcome |
|---|---|
| Fresh token and replay | A signup refresh token returned HTTP 200 and a replacement pair. Presenting the consumed token again returned 401. The new access token loaded the correct user, and the replacement refresh token could itself rotate once. A separate login session remained usable. |
| Concurrent refresh | Two requests verified the same token before either could consume it. One returned 200 and one returned 401. The successful response contained a usable replacement. |
| Interrupted issuance | A simulated failure between consuming the token and issuing its replacement rolled back the transaction. A subsequent request could still rotate the original token. |
| Older session data | A signed token from the previous issuer matched two independently salted session rows. One successful exchange consumed both copies, and replay returned 401. |

Signup, login and refresh now share token-pair issuance. New refresh tokens carry the existing session row's UUID as their token ID. The backend verifies the submitted token against the stored Argon2 hash, conditionally deactivates the matching active row and commits the replacement in the same transaction. Access and refresh tokens have distinct purposes.

The 12 isolation cases passed for authentication, per-user transactions and summaries, feedback ownership, budgets and insights. The legacy feedback test checks the owner passed to the PostgreSQL driver using a test double. PostgreSQL persistence and end-to-end integration remain pending. The earlier read-only inspection found missing ownership columns in `feedback` and `budgets`, and missing `transaction_feedback` and `refresh_tokens` tables. This run made no PostgreSQL connection or schema or data change.

## Rerun after the signup and JWT fixes · 10 December 2026

**All 12 SQLite isolation tests passed in 12.99 seconds.** Pytest reported 0 failures, 0 errors, 0 skips and 3 library deprecation warnings. The project interpreter ran `python -m pytest test_isolation.py -v --tb=short` with the fixture's PostgreSQL connection guard active. [Full test output](phase2-iteration6-auth-fixes.txt)

| Passed | Cases | Evidence |
|---|---:|---|
| Missing or invalid authentication | 4 | Protected routes, feedback and budget requests returned 401 without credentials. Malformed tokens and signed tokens with an invalid UUID subject also returned 401. |
| Transactions and summary | 1 | Each signed-in user retrieved only their own classified transaction, amount and summary. The legacy NULL-owned row was excluded. The test supplied a deterministic classifier prediction. |
| Feedback | 2 | Manual-category writes persisted the correct transaction and feedback owners. Legacy feedback passed the authenticated owner to the recording database driver even when the request named the other user. |
| Budgets | 1 | Same-category budgets stayed separate. Resetting one user's budget preserved the other user's amount. |
| Insights | 4 | Monthly, weekly, daily and trend responses matched each user's own seeded data. |

Signup now requires a phone string and stores up to 15 digits, accepting an optional leading plus. The SQLite fixtures supply distinct phone numbers and verify the stored value and JWT subject. Supplemental checks covered missing, invalid and duplicate phone numbers, a 15-digit number, and required and optional authentication with valid, malformed, missing or expired claims.

**Still blocked.** An additional SQLite request using a freshly issued refresh token returned `401 Invalid refresh token`. The refresh handler now parses the UUID successfully, but its subsequent hash comparison rehashes the token with a new Argon2 salt. Refresh rotation is outside the 12 isolation cases.

PostgreSQL remained disconnected throughout these fixes and checks. The last read-only inspection, recorded below, found missing owner columns in `feedback` and `budgets` and missing `transaction_feedback` and `refresh_tokens` tables. PostgreSQL persistence and cross-user integration remain pending.

## Rerun after the SQLite fixture repairs · 10 December 2026

**12 collected, 3 passed, 1 failed, 8 setup errors, 0 skipped.** The clean Python 3.12 run took 7.24 seconds and exited with code 1. The project virtual environment produced the same outcomes. [Full rerun output](phase2-iteration6-rerun.txt)

| Outcome | Cases | Evidence |
|---|---|---|
| Passed | Unauthenticated protected routes, feedback, budgets | The real app returned HTTP 401 for each request. The test resolves the registered auth route by name, including its existing double prefix. |
| Failed | Invalid JWT | The exception handler in `get_current_user` refers to an undefined `pyjwt`. A malformed token raises `NameError` before the handler can return 401. |
| Blocked at signup | Transaction listing and summary, both feedback paths, budgets, monthly/weekly/daily/trend insights | The fixture calls the real signup endpoint. Its insert omits the required `users.phone` column. SQLite raises an integrity error before issuing the first user's token. All eight ownership cases remain unverified. |

The suite uses a fresh SQLite file, a generated signing key and the real authentication dependencies. The raw PostgreSQL pool, model loading and retraining scheduler stay disabled. A guard fails the suite on an attempted psycopg2 connection. A separate SQLite probe confirmed that two successive fixture transactions each started empty, could read their own committed row and rolled back on exit. Foreign keys were enabled.

The strengthened cases check exact rows and totals for both users, exclusion of an unowned transaction, stored feedback owners, same-category budget collisions and reset isolation. The legacy feedback case checks which owner is passed to the driver using a recording test double. PostgreSQL persistence still requires its own integration test. No PostgreSQL connection, schema inspection or data change occurred during this rerun.

A separate request with an application-issued JWT for a fully populated SQLite user returned HTTP 401 with `Invalid user identifier in token`. The dependency parses the UUID subject as an integer. This remains a blocker after signup is repaired.

To reproduce from the repository root in a fresh Python 3.12 virtual environment:

```powershell
python -m pip install -r requirements-isolation.txt
python -m pytest test_isolation.py -v --tb=short
```

## Initial verification · 10 December 2026

The sections below record the baseline before the fixture repairs. All 12 cases originally stopped at the missing `argon2` import. The baseline also includes a read-only inspection of local PostgreSQL.

## 1. Files inspected

Reviewed `test_isolation.py`, `backend/conftest.py`, both `requirements.txt` files, and these modules under `backend/api/`: `db.py`, `database.py`, `models.py`, `config.py`, `schemas.py`, `auth.py`, `dependencies.py`, `main.py`, `budget.py`, `insights.py`, and `routers/auth.py`. Checked the classifier import through `backend/core/inference.py`. Checked the presence of required settings without recording credential values. The appendix lists current route and dependency signatures.

## 2. Changes found

The working tree already had 10 modified tracked files and no staged changes. The backend diff adds transaction and feedback ownership, user and refresh-token mappings, JWT configuration and schemas, owner filters for transactions, summaries, budgets and insights, and a SQLite selection branch. The legacy feedback handler adds authentication and derives the owner from the current user. The auth modules and root isolation test file were untracked. Both dependency manifests were unchanged relative to HEAD.

Existing changes outside this verification include an Android manifest cleartext setting removal, Android API URL and logging changes, and a disabled Compose frontend service. Existing audit and debugging files were also present. This run added this report and the [pytest transcript](../phase2-iteration6-pytest.txt). It made no source, dependency or database changes.

## 3. Test results

From the project root, the CMD test invocation was:

```cmd
.venv\Scripts\python.exe -m pytest test_isolation.py -v --tb=short
```

The parent process supplied `TESTING=true`, a fresh temporary `SQLITE_DB_PATH`, offline model settings and the raw-database isolation overrides in section 6. Exit code **1**. Pytest reported **4 warnings, 12 errors in 20.68s**. Counts were 12 collected, 0 passed, 0 failed assertions, 0 skipped, 0 collection errors and 12 setup errors. Every case had the same import traceback. [Complete stdout and stderr](../phase2-iteration6-pytest.txt)

| Cases | Count | Outcome |
|---|---:|---|
| Unauthenticated access to protected routes, feedback and budgets | 3 | Setup error |
| Invalid JWT | 1 | Setup error |
| Two-user transaction listing | 1 | Setup error |
| Manual-category and legacy feedback ownership | 2 | Setup error |
| Budget isolation | 1 | Setup error |
| Monthly, weekly, daily and trends insights | 4 | Setup error |

The shared fixture imports `api.main`. That loads `api.dependencies`, then `api.auth`, which raises `ModuleNotFoundError: No module named 'argon2'` at line 8. No request was issued, neither user was created, and neither JWT was verified. The findings below come from separate probes, source inspection and read-only database queries.

## 4. SQLAlchemy verification

`configure_mappers()` succeeded. All three child relationships point back to `User`. Each child model declares a foreign key to `users.id`, and `User.refresh_tokens` resolves its string ordering expression to `refresh_tokens.created_at`.

Compiling the refresh-token table definition failed independently. `is_active` declares a default but omits the SQL type. The installed SQLAlchemy reports `NullType()`. A separate SQLite connection attempt failed before executing `SELECT 1`. The exact mapper probe and its results are in the appendix.

## 5. Dependency compatibility

Results use the root virtual environment that ran pytest, on CPython **3.12.7**.

| Package | Installed | Probe |
|---|---|---|
| NumPy | 2.5.5 | Imports. Both manifests pin 1.x versions (root 1.25.2, backend 1.26.4). |
| PyTorch | 2.3.1 | Imports. Converting a NumPy array with `torch.from_numpy` raises `RuntimeError: Numpy is not available`. |
| Transformers / Sentence Transformers | 4.41.2 / 3.3.1 | Both import. Sentence Transformers emits SciPy and PyTorch compatibility warnings. |
| Matplotlib / pandas | 3.9.2 / 2.2.3 | Both import. |
| argon2-cffi / PyJWT | Both missing | The `argon2` import fails and Python cannot locate the `jwt` module. Neither auth dependency is declared in either manifest. |
| psycopg2-binary / psycopg2 | 2.9.13 / 2.9.10 distribution metadata | The shared `psycopg2` import works and the read-only inspection succeeds. |
| SQLAlchemy / pytest | 2.0.43 / 9.2.0 | Mapper configuration and test collection succeed. |
| FastAPI / Starlette / HTTPX | 0.95.2 / 0.27.0 / 0.28.1 | Constructing `TestClient(FastAPI())` raises `TypeError: Client.__init__() got an unexpected keyword argument 'app'`. |

The classifier class imported offline through `backend.core.inference`. The installed SciPy reports that it requires NumPy below 2.3.0. PyTorch reports `_ARRAY_API not found`. Import success therefore does not establish numerical compatibility. No model was trained or inference run. The effective local configuration also lacks the `JWT_SECRET_KEY` required by `api.config`.

## 6. SQLite isolation verification

- `TESTING=true` selects SQLite for SQLAlchemy at import time. The path comes from `SQLITE_DB_PATH` or defaults to `./<DB_NAME>.db` relative to the working directory. That default can persist between runs. The isolated probe confirmed the SQLite dialect and then failed with `TypeError: 'connect_timeout' is an invalid keyword argument for Connection()`. There is no PostgreSQL retry in this branch.
- The application independently opens a raw psycopg2 pool at import using `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` and `DB_PASS`, regardless of `TESTING`. The legacy feedback handler commits through that pool. For pytest and the SQLite probes, the process overrode the host and port to `127.0.0.1:1` with dummy credentials. The suite stopped before pool creation. Test mode alone does not isolate that path.
- Importing the budget router executes PostgreSQL-oriented table and index DDL. Executing its exact table declaration on fresh in-memory SQLite produced `OperationalError: near "(": syntax error`. Startup also calls `Base.metadata.create_all()` and catches initialization errors.
- The function-scoped fixtures are `client()`, `user_a()` and `user_b()`. The user fixtures reference the decorated `client` symbol instead of requesting the fixture argument. They reuse fixed emails, with no per-test database reset or rollback. The client fixture returns `TestClient(app)` without entering its lifespan context. No authentication dependency override is present.
- The auth router and its mount both supply `/auth`, giving effective paths such as `/auth/auth/signup`; fixtures target `/auth/signup`. All four insights tests omit the mounted `/insights` prefix. Budget status calls omit required `year` and `month`.
- Transaction tests ignore the create responses and print result counts. They could accept two empty lists or a cross-user leak. The feedback tests assert status without checking the stored owner. Budget and insights tests print responses without asserting their status or contents. No case demonstrates exclusion of a legacy NULL-owned transaction or verifies authenticated summary totals.

## 7. PostgreSQL verification

Connected directly to the configured loopback instance, independently of app startup. The server confirmed `transaction_read_only = on`. The local environment supplies `DB_PASSWORD` while the app pool reads `DB_PASS`. The inspection used the existing configured credential. Queries read catalogs and aggregate counts only.

| Object | Observed in the configured database |
|---|---|
| `public.transactions` | 7 rows, all 7 have NULL `user_id`, 0 distinct owners, 0 orphaned non-NULL owner references. The nullable UUID column has a validated foreign key to `users.id`. |
| `public.feedback` | 3 rows. No `user_id` column or owner foreign key. Existing rows cannot be grouped by owner. |
| `public.budgets` | 0 rows. No `user_id` column, owner foreign key or owner index. The only indexes back the primary key and `UNIQUE (year, month, category)`. Application upsert SQL expects owner-inclusive uniqueness. Its import-time owner index also requires the missing column. |
| `public.users` | UUID primary key. `phone` is required and unique. The signup implementation does not supply it. |
| `transaction_feedback` / `refresh_tokens` | Neither relation exists in any user schema in this database. Legacy feedback persistence and refresh-token persistence both require missing tables. |

**Still pending on a disposable PostgreSQL integration database:** real signups with distinct JWT subjects, cross-user transaction listing and summaries (including NULL exclusion), persisted owners for manual and legacy feedback, budget upserts/status/reset with matching keys for two users, per-user insights, refresh-token persistence/rotation and rollback/pool return after a failed legacy feedback write. The read-only inspection could establish schema and counts without exercising those writes. Findings apply to this configured local database.

## 8. Security and ownership issues

- The main transaction, manual feedback, budget and insights code contains authenticated-owner assignments or filters. Runtime isolation remains unverified.
- `has_role()` returns `True` unconditionally. The registered `/retrain-model` handler has no current-user or administrator dependency. This finding comes from source inspection.
- The JWT dependency parses subjects as integers while the model and the token issuer use UUID identities. The refresh route also parses the subject as an integer. The dependency references `pyjwt` in its exception handlers without importing that name. These are additional defects on the authenticated and invalid-token paths.
- The legacy `/feedback` handler keeps the existing body fields and success response, requires `get_current_user`, ignores the optional body `user_id` and binds `current_user.id` in the insert. Its direct SQLAlchemy session parameter is unused. The cursor is closed and the pooled connection returned only on success. The exception path has neither explicit rollback nor guaranteed pool return. No PostgreSQL endpoint write was exercised.

## 9. Phase 2 completion assessment

**Blocked.** The suite produced no endpoint-level evidence. Independent checks identified a broken SQLite setup and confirmed schema differences in the local PostgreSQL database that prevent the current code from persisting ownership as designed.

## 10. Next action

Restore a reproducible isolated test environment first. Declare the auth dependencies, supply a test-only signing key, use a compatible HTTP test client and make both database access paths safe in test mode. Correct fixture injection, routes and ownership assertions before using a green run as evidence. Application and schema corrections identified above need a separate change before PostgreSQL write-path verification.

## Appendix · Executed mapper probe

The same isolation environment as pytest was active. The following Python was piped to `.\.venv\Scripts\python.exe -` from the project root.

```python
import sys
sys.path.insert(0, 'backend')
from sqlalchemy.orm import configure_mappers
from sqlalchemy import inspect
from sqlalchemy.schema import CreateTable
from api.models import User, Transaction, Feedback, RefreshToken
from api.db import engine
configure_mappers()
print('configure_mappers OK, dialect =', engine.dialect.name)
for cls in [User,Transaction,Feedback,RefreshToken]:
    m=inspect(cls)
    print(cls.__name__, [(r.key,r.mapper.class_.__name__,r.back_populates) for r in m.relationships], [fk.target_fullname for fk in m.local_table.foreign_keys])
print('User.refresh_tokens order by:', str(inspect(User).relationships.refresh_tokens.order_by[0]))
try: CreateTable(RefreshToken.__table__).compile(engine)
except Exception as e: print('DDL:', type(e).__name__,str(e))
try:
    with engine.connect() as conn: print(conn.exec_driver_sql('select 1').scalar())
except Exception as e: print('SQLite select 1:',type(e).__name__,str(e))
```

Output, with the per-run temporary filename abbreviated:

```text
[DB] Using SQLite for testing: <temporary SQLite path>
configure_mappers OK, dialect = sqlite
User [('transactions', 'Transaction', 'user'), ('refresh_tokens', 'RefreshToken', 'user'), ('feedback_rows', 'Feedback', 'user')] []
Transaction [('user', 'User', 'transactions')] ['users.id']
Feedback [('user', 'User', 'feedback_rows')] ['users.id']
RefreshToken [('user', 'User', 'refresh_tokens')] ['users.id']
User.refresh_tokens order by: refresh_tokens.created_at
DDL: CompileError (in table 'refresh_tokens', column 'is_active'): Can't generate DDL for NullType(); did you forget to specify a type on this Column?
SQLite select 1: TypeError 'connect_timeout' is an invalid keyword argument for Connection()
```

## Appendix · Current source signatures

Extracted from the Python syntax tree. Formatting is normalized.

```text
main.py
classify(payload: Dict, db: Session=Depends(get_db), current_user=Depends(get_current_user))
manual_category(request: ManualCategoryRequest, db: Session=Depends(get_db), current_user=Depends(get_current_user))
get_transactions(category: Optional[str]=None, receiver: Optional[str]=None, min_amount: Optional[float]=None, max_amount: Optional[float]=None, limit: int=50, offset: int=0, sort: str='desc', db: Session=Depends(get_db), current_user=Depends(get_current_user))
get_summary(db: Session=Depends(get_db), current_user=Depends(get_current_user))
feedback(data: FeedbackModel, db: Session=Depends(get_db), current_user=Depends(get_current_user))
retrain_model(background_tasks: BackgroundTasks, db: Session=Depends(get_db))

dependencies.py
get_current_user(request: Request, credentials: HTTPAuthorizationCredentials=Depends(bearer_scheme), db: Session=Depends(get_db)) -> User
get_current_user_optional(credentials: Optional[HTTPAuthorizationCredentials]=Depends(HTTPBearer(auto_error=False)), db: Session=Depends(get_db)) -> Optional[User]
has_role(user: User, role_name: str) -> bool

budget.py
set_budget(payload: BudgetSetRequest, db: Session=Depends(get_db), current_user=Depends(get_current_user)) -> Dict[str, Any]
budget_status(year: int, month: int, category: Optional[str]=None, db: Session=Depends(get_db), current_user=Depends(get_current_user)) -> Any
reset_budget(year: int, month: int, category: Optional[str]=None, db: Session=Depends(get_db), current_user=Depends(get_current_user))

insights.py
monthly_insights(year: Optional[int]=None, month: Optional[int]=None, db: Session=Depends(get_db), current_user=Depends(get_current_user)) -> Dict[str, Any]
weekly_insights(days: int=Query(7, ge=1, le=30), end_date: Optional[date]=None, db: Session=Depends(get_db), current_user=Depends(get_current_user)) -> Dict[str, Any]
daily_insights(on_date: Optional[date]=None, db: Session=Depends(get_db), limit: int=100, current_user=Depends(get_current_user)) -> Dict[str, Any]
trends_insights(months: int=Query(6, ge=1, le=36), end_month: Optional[str]=None, db: Session=Depends(get_db), current_user=Depends(get_current_user)) -> Dict[str, Any]

routers/auth.py
signup(payload: SignupRequest, db: Session=Depends(get_db))
login(payload: LoginRequest, db: Session=Depends(get_db))
refresh(payload: RefreshRequest, db: Session=Depends(get_db))
logout(payload: LogoutRequest | None=Body(default=None), db: Session=Depends(get_db), current_user: User=Depends(get_current_user))
me(current_user: User=Depends(get_current_user)) -> UserProfile

db.py
get_db()
```
