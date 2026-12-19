# Phase 12 | Installation and recovery rehearsal

This is an unsigned local candidate. Start from a trusted clean revision
on a dedicated test machine. Use a new private directory for each build.
The example uses Windows, Python 3.11.9, Node 24.24.0 and npm 11.6.2.
Prepare a trusted npm cache and wheel directory for the target platform.
The test environment additionally needs HTTP test dependencies. Do not
install those into a service environment.

~~~powershell
$stage = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
New-Item -ItemType Directory $stage
git archive HEAD commercial web/src/components/ui web/themes web/src/assets/fonts -o "$stage/source.tar"
tar -xf "$stage/source.tar" -C $stage
python -m venv "$stage/env"
$py = "$stage/env/Scripts/python.exe"
& $py -m pip download --only-binary=:all: -r commercial/requirements-test.txt -d "$stage/wheels"
& $py -m pip install --no-index --find-links "$stage/wheels" -r commercial/requirements-test.txt
& $py -m pip check
Push-Location "$stage/commercial/web"
npm ci --offline --no-audit --no-fund
npm run build
Pop-Location
& $py commercial/deployment/package.py $stage "$stage/candidate.zip"
& $py commercial/deployment/package.py $stage "$stage/repeat.zip"
Get-FileHash "$stage/*.zip"
& $py -m zipfile -e "$stage/candidate.zip" "$stage/extracted"
$probe = (Resolve-Path commercial/deployment/rehearse.py).Path
Push-Location "$stage/extracted"
Get-Content -Raw $probe | & $py -B -
Pop-Location
~~~

Stop on any error or hash mismatch. Only extract archives built locally
from trusted inputs. The digest detects differences. It gives no publisher
authentication. Never supply an existing build directory with unknown
outputs. The packager checks tracked web inputs and entry assets but
cannot prove how generated JavaScript was compiled. Review dependencies,
licensing, notices and source provenance before signing or distributing.
Keep the wheels and build tools separate. The archive includes commercial
runtime source, migration SQL, the production lock, a sample staff unit
and two web bundles. Keep settings, TLS keys and data outside the archive.

## Evidence and limits

The isolated checkout used commercial and shared UI sources from 66c17ebd3.
Runtime and web inputs remained unchanged through ea92d8b46. A new Python
environment installed from the downloaded wheel directory with the index
disabled. Dependency consistency passed. The 110 existing commercial tests
passed in 516.112 seconds, including migration and restore from earlier
revisions, crash and lock handling, session, authorization, QR, ledger
and low-storage checks. Both new packaging tests passed separately. Ruff
and strict mypy passed for the new Python tools and packaging tests.

The first archive at ea92d8b46 used the existing production bundles.
The extracted application served staff and portal entry pages and assets
in process. Wrong hosts and originless setup requests were denied. The
portal did not serve staff health. A synthetic organization produced an
864256-byte snapshot in 0.375 seconds and restored in 0.454 seconds.
Schema 010, integrity, foreign keys, preserved organization, no sessions,
no synthetic templates, frozen sales and refusal to overwrite passed.

Use [support](support.md) to stop both applications, preserve the original,
restore a matching backup to a fresh private location and reconcile before
resuming. For rollback use the prior matching code, both bundles and its
snapshot. No production migration occurred. A same-host exercise does
not establish off-host recovery, power-loss safety or recovery objectives.
Require independent restore, least-privilege service installation, separate
HTTPS origins, certificate renewal, TLS broker permissions, audit and
retention review, sustained load and an authenticated update procedure.

The production lock installed separately from the same local wheels with
no index. With site initialization disabled and only that target added,
the extracted server, staff API and portal imported successfully. The
archive integrity test passed for 69 entries, including 38 Python files
and 10 SQL migrations. The package excludes lab tools, test fixtures and
benchmarks. The manual now names the current schema instead of 009.

## Clean rebuild

Offline npm ci installed 260 packages in 15 minutes. The initial partial
source export omitted the themes and Inter fonts. Adding both shared
directories fixed the CSS build. The corrected procedure and package
input check cover them. TypeScript and both Vite production builds passed.
Two archives of the fresh outputs at ea92d8b46 had SHA-256
d1591c30252a4e5ee143c518858ea785c363b33c18d41bf0c57367be26fca44b.
The extracted rehearsal passed again with 0.188 seconds for backup and
0.140 seconds for restore. The earlier demo build had different JS hashes
and a different minified binding in the portal. Packaging is deterministic
for fixed inputs. Byte-identical builds across directories are unproven.
Keep the two bundles together and verify each new build independently.
