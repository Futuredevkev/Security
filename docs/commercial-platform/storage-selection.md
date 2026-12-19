# Phase 1 storage selection

The target is one local SQLite file per deployment, normally one organization, with explicit organization isolation even when a test file holds several. The phase needs short atomic commands, scoped foreign keys, a bounded writer wait, and an offline recovery tool. It does not need runtime backend switching.

| Candidate | Transaction and migration fit | Packaging and portability |
| --- | --- | --- |
| Peewee | A dedicated database can use atomic blocks. The NVR queue and cleanup lifecycle must stay isolated. Migration scripts still need review and restore tests. | Familiar to Frigate, adds an independent dependency. Backend changes require validation of locking and dialect behavior. |
| SQLAlchemy 2 with Alembic | Explicit units of work and revision tracking. Generated migrations still require review for SQLite table rebuilds and data preservation. | Stronger multi-engine tooling, additional packages and configuration for a single engine. |
| Python sqlite3 with ordered SQL revisions | Direct control of transaction boundaries, foreign keys, application identification, backup, and contention. We own revision ordering and interruption tests. | Standard library and one SQL dialect. PostgreSQL would require a new storage implementation and migration validation. |

Select sqlite3 for this phase. Keep SQL in storage modules, use bound values, and permit identifiers only from static resource definitions. The service owns authorization and command semantics. Reopen the choice before adding another engine or if migration complexity or measured writer waits exceed the operating budget. Preserve the service contracts and run the same isolation, retry, and reconciliation suite against any replacement. This is a dependency and correctness decision, not a performance benchmark.
