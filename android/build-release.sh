#!/usr/bin/env bash
# The signed release APK, for a GitHub release: dist/segue-fm-<version>.apk.
# Needs SEGUE_KEYSTORE and SEGUE_KEYSTORE_PASSWORD (in the repo's .env, which git ignores).
set -euo pipefail
cd "$(dirname "$0")"
set -a; source ../.env; set +a
: "${SEGUE_KEYSTORE:?not set: see .env}" "${SEGUE_KEYSTORE_PASSWORD:?not set: see .env}"
JAVA_HOME=${JAVA_HOME_17:-/usr/lib/jvm/java-17-openjdk} ./gradlew -q assembleRelease
version=$(sed -n 's/^version = "\(.*\)"/\1/p' ../pyproject.toml)
mkdir -p ../dist
cp app/build/outputs/apk/release/app-release.apk "../dist/segue-fm-$version.apk"
echo "dist/segue-fm-$version.apk"
